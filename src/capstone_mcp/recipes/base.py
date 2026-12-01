# Copyright 2026 Capstone MCP contributors.
"""Base architecture and registry for experiment automation macro recipes."""

import math
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, ClassVar, Final, Literal

from pydantic import ConfigDict, Field

from capstone_mcp.acquisition import observe_recording
from capstone_mcp.capfiles import CapFileError, list_cap_datasets
from capstone_mcp.csv_data import CsvDataError
from capstone_mcp.data_sources.adapters.capfile import (
    read_capfile_series,
    read_saved_run_data,
)
from capstone_mcp.data_sources.adapters.csv_file import read_csv_all_columns
from capstone_mcp.data_sources.adapters.live_telemetry import LiveMeasurementAdapter
from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.displays import ReadTableRequest, read_table
from capstone_mcp.models import Model

PASCO_RADIAN_UNIT_ID: Final[str] = "2560"
_PAIR_LEN: Final[int] = 2
_LIVE_TABLE_PAGE_SIZE: Final[int] = 5_000

RecipePhase = Literal["setup", "acquire", "analyze"]
RecipeAction = Literal["setup", "acquire", "analyze", "run"]


class RecipePhaseResult(Model):
    """Result of an individual experiment phase (setup, acquire, or analyze)."""

    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    phase: str
    status: Literal["completed", "pending", "failed"] = "completed"
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ExperimentMacroResult(Model):
    """Structured outcome returned by capstone_run_experiment_macro."""

    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True)

    success: bool
    experiment_id: str
    action: str
    phase_results: dict[str, RecipePhaseResult] = Field(default_factory=dict)
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class ExperimentRecipe(ABC):
    """Abstract base class defining the three-phase experiment recipe lifecycle."""

    experiment_id: str
    title: str
    description: str

    @abstractmethod
    def setup(
        self,
        parameters: dict[str, Any] | None = None,
        app: Capstone | None = None,
    ) -> RecipePhaseResult:
        """Configure hardware, sensors, displays, and sampling conditions."""

    @abstractmethod
    def acquire(
        self,
        parameters: dict[str, Any] | None = None,
        app: Capstone | None = None,
    ) -> RecipePhaseResult:
        """Drive excitation or guidance and collect experimental data samples."""

    @abstractmethod
    def analyze(
        self,
        parameters: dict[str, Any] | None = None,
    ) -> RecipePhaseResult:
        """Perform numerical fitting, peak detection, and error calculations."""

    def run(
        self,
        parameters: dict[str, Any] | None = None,
        app: Capstone | None = None,
    ) -> ExperimentMacroResult:
        """Execute setup, acquire, and analyze phases sequentially."""
        params = dict(parameters or {})
        phase_results: dict[str, RecipePhaseResult] = {}

        # 1. Setup Phase
        setup_res = self.setup(params, app=app)
        phase_results["setup"] = setup_res
        if setup_res.status != "completed":
            return ExperimentMacroResult(
                success=False,
                experiment_id=self.experiment_id,
                action="run",
                phase_results=phase_results,
                summary=f"Setup phase failed: {setup_res.message}",
                error=setup_res.message,
            )

        # 2. Acquire Phase
        acquire_res = self.acquire(params, app=app)
        phase_results["acquire"] = acquire_res
        if acquire_res.status != "completed":
            return ExperimentMacroResult(
                success=False,
                experiment_id=self.experiment_id,
                action="run",
                phase_results=phase_results,
                summary=f"Acquisition phase failed: {acquire_res.message}",
                error=acquire_res.message,
            )

        # Merge acquired dataset into params if not already provided
        acquired_data = acquire_res.details.get("data")
        if acquired_data and isinstance(acquired_data, dict):
            for k, v in acquired_data.items():
                if k not in params:
                    params[k] = v

        # 3. Analyze Phase
        analyze_res = self.analyze(params)
        phase_results["analyze"] = analyze_res
        if analyze_res.status != "completed":
            return ExperimentMacroResult(
                success=False,
                experiment_id=self.experiment_id,
                action="run",
                phase_results=phase_results,
                summary=f"Analysis phase failed: {analyze_res.message}",
                error=analyze_res.message,
            )

        summary = (
            f"Successfully executed macro recipe for '{self.title}'. "
            f"Analysis: {analyze_res.message}"
        )
        combined_data: dict[str, Any] = {
            "setup": setup_res.details,
            "acquisition": acquire_res.details,
            "analysis": analyze_res.details,
        }
        return ExperimentMacroResult(
            success=True,
            experiment_id=self.experiment_id,
            action="run",
            phase_results=phase_results,
            summary=summary,
            data=combined_data,
        )


def _source_path_arg(parameters: dict[str, Any] | None) -> str | None:
    if not parameters:
        return None
    raw = parameters.get("file_path") or parameters.get("source_path")
    return str(raw).strip() if isinstance(raw, str) and raw.strip() else None


def _setup_from_source(source: str, params: dict[str, Any]) -> RecipePhaseResult:
    if source.startswith("live://"):
        return RecipePhaseResult(
            phase="setup",
            status="completed",
            message=f"Configured live source '{source}' for acquisition.",
            details={"mode": "live_uri", "source": source},
        )
    path = Path(source)
    if not path.is_file():
        return RecipePhaseResult(
            phase="setup",
            status="failed",
            message=f"Dataset file does not exist: {source}",
        )
    try:
        count = (
            len(list_cap_datasets(path))
            if path.suffix.lower() == ".cap"
            else len(read_csv_all_columns(path))
        )
    except (CapFileError, CsvDataError, ValueError, OSError) as exc:
        return RecipePhaseResult(
            phase="setup",
            status="failed",
            message=f"Unable to read dataset source '{path.name}': {exc}",
        )
    return RecipePhaseResult(
        phase="setup",
        status="completed",
        message=f"Validated dataset '{path.name}' ({count} series).",
        details={
            "mode": "saved_file",
            "file_path": str(path),
            "series_count": count,
            "run_id": params.get("run_id"),
        },
    )


def _setup_from_live_app(app: Capstone, params: dict[str, Any]) -> RecipePhaseResult:
    handle = int(params.get("handle", 0))
    try:
        recording, _window = observe_recording(app, handle)
    except AutomationError as exc:
        return RecipePhaseResult(
            phase="setup",
            status="failed",
            message=f"Live Capstone session preflight failed: {exc}",
        )
    if recording.recording:
        return RecipePhaseResult(
            phase="setup",
            status="failed",
            message="Stop active Capstone recording before starting recipe setup.",
        )
    return RecipePhaseResult(
        phase="setup",
        status="completed",
        message="Verified attached Capstone session preflight state.",
        details={
            "mode": "live_preflight",
            "handle": handle,
            "sampling_rate": recording.sampling_rate_display,
        },
    )


def default_recipe_setup(
    parameters: dict[str, Any] | None,
    app: Capstone | None,
    *,
    manual_message: str,
) -> RecipePhaseResult:
    """Validate offline file source, live session preflight, or explicit skip-setup."""
    params = parameters or {}
    source = _source_path_arg(params)
    if source is not None:
        return _setup_from_source(source, params)
    if app is not None:
        return _setup_from_live_app(app, params)
    if params.get("skip_setup") is True or params.get("use_recorded_data") is True:
        return RecipePhaseResult(
            phase="setup",
            status="completed",
            message="Using caller-supplied recorded measurements (manual setup).",
            details={"mode": "recorded_arrays"},
        )
    return RecipePhaseResult(
        phase="setup",
        status="failed",
        message=manual_message,
    )


def _match_column(
    available: list[str],
    hints: tuple[str, ...],
    explicit: str | None = None,
) -> str | None:
    if explicit is not None:
        for col in available:
            if col == explicit or col.strip().casefold() == explicit.strip().casefold():
                return col
        return None
    for hint in hints:
        h_low = hint.casefold()
        for col in available:
            if col.strip().casefold() == h_low:
                return col
    for hint in hints:
        h_low = hint.casefold()
        for col in available:
            if h_low in col.strip().casefold():
                return col
    return None


def _pair_finite_lists(
    x_raw: list[float | None],
    y_raw: list[float | None],
) -> tuple[list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    for x_val, y_val in zip(x_raw, y_raw, strict=True):
        if (
            x_val is not None
            and y_val is not None
            and math.isfinite(x_val)
            and math.isfinite(y_val)
        ):
            xs.append(float(x_val))
            ys.append(float(y_val))
    return xs, ys


def _resolve_axes_arg(params: dict[str, Any]) -> tuple[str | None, str | None]:
    axes = params.get("axes")
    if isinstance(axes, (list, tuple)) and len(axes) == _PAIR_LEN:
        return str(axes[0]), str(axes[1])
    x_col = params.get("x_column")
    y_col = params.get("y_column")
    return (
        str(x_col) if isinstance(x_col, str) else None,
        str(y_col) if isinstance(y_col, str) else None,
    )


def _read_from_cap(
    path: Path,
    params: dict[str, Any],
    axis_hints: tuple[tuple[str, ...], tuple[str, ...]],
) -> tuple[list[float], list[float], str]:
    x_req, y_req = _resolve_axes_arg(params)
    run_id = params.get("run_id")
    run_str = str(run_id) if isinstance(run_id, str) and run_id.strip() else None
    saved = read_saved_run_data(path, run_id=run_str, axes=None)
    available = list(saved.series.keys())
    y_col = _match_column(available, axis_hints[1], y_req)
    x_col = _match_column(available, axis_hints[0], x_req)
    if y_col is None or x_col is None:
        if x_req is not None or y_req is not None:
            msg = f"Axes ({x_req}, {y_req}) not found in '{path.name}' ({available})."
            raise ValueError(msg)
        msg = f"Could not match experiment axes in '{path.name}' ({available})."
        raise ValueError(msg)
    series = read_capfile_series(path, x_col, y_col, run_id=run_str)
    xs, ys = _pair_finite_lists(series.x.values, series.y.values)
    return xs, ys, series.x.units


def _read_from_csv(
    path: Path,
    params: dict[str, Any],
    axis_hints: tuple[tuple[str, ...], tuple[str, ...]],
) -> tuple[list[float], list[float], str]:
    cols = read_csv_all_columns(path)
    available = list(cols.keys())
    x_req, y_req = _resolve_axes_arg(params)
    x_col = _match_column(available, axis_hints[0], x_req)
    y_col = _match_column(available, axis_hints[1], y_req)
    if x_col is None or y_col is None:
        if len(available) == _PAIR_LEN and x_req is None and y_req is None:
            x_col, y_col = available[0], available[1]
        else:
            msg = f"Could not match experiment columns in '{path.name}' ({available})."
            raise ValueError(msg)
    xs, ys = _pair_finite_lists(
        [float(v) for v in cols[x_col]],
        [float(v) for v in cols[y_col]],
    )
    return xs, ys, ""


def _read_from_telemetry(
    params: dict[str, Any],
) -> tuple[list[float], list[float], str]:
    x_req, y_req = _resolve_axes_arg(params)
    if not x_req or not y_req:
        msg = "live://measurements requires axes=(x_name, y_name)."
        raise ValueError(msg)
    debug_port = params.get("debug_port")
    adapter = LiveMeasurementAdapter(
        debug_port=int(debug_port) if isinstance(debug_port, int) else None,
    )
    series = adapter.get_series(x_req, y_req)
    xs, ys = _pair_finite_lists(series.x.values, series.y.values)
    return xs, ys, series.x.units


def _read_from_live_table(
    app: Capstone,
    params: dict[str, Any],
    axis_hints: tuple[tuple[str, ...], tuple[str, ...]],
) -> tuple[list[float], list[float], str]:
    handle = int(params.get("handle", 0))
    table_name = params.get("table_name")
    table = read_table(
        app,
        ReadTableRequest(
            handle=handle,
            table_name=str(table_name) if table_name else None,
            page=1,
            page_size=_LIVE_TABLE_PAGE_SIZE,
        ),
    )
    x_req, y_req = _resolve_axes_arg(params)
    x_col = _match_column(table.columns, axis_hints[0], x_req)
    y_col = _match_column(table.columns, axis_hints[1], y_req)
    if x_col is None or y_col is None:
        msg = f"Matching columns not found in Table ({table.columns})."
        raise ValueError(msg)
    xs_raw = [
        float(val) if isinstance(val, (int, float)) else None
        for row in table.rows
        for val in (row.get(x_col),)
    ]
    ys_raw = [
        float(val) if isinstance(val, (int, float)) else None
        for row in table.rows
        for val in (row.get(y_col),)
    ]
    xs, ys = _pair_finite_lists(xs_raw, ys_raw)
    return xs, ys, ""


def _read_from_file(
    source: str,
    params: dict[str, Any],
    axis_hints: tuple[tuple[str, ...], tuple[str, ...]],
) -> tuple[list[float], list[float], str, str]:
    path = Path(source)
    if not path.is_file():
        msg = f"Dataset file does not exist: {source}"
        raise ValueError(msg)
    xs, ys, x_unit = (
        _read_from_cap(path, params, axis_hints)
        if path.suffix.lower() == ".cap"
        else _read_from_csv(path, params, axis_hints)
    )
    return xs, ys, x_unit, path.name


def acquire_paired_from_source(
    parameters: dict[str, Any] | None,
    app: Capstone | None,
    *,
    axis_hints: tuple[tuple[str, ...], tuple[str, ...]],
    target_keys: tuple[str, str],
    convert_rad_to_deg: bool = False,
) -> RecipePhaseResult | None:
    """Try loading paired (x, y) data from file_path, live URI, or live table."""
    params = parameters or {}
    source = _source_path_arg(params)
    if source is None and app is None:
        return None

    source_desc = source or "live://table"
    try:
        if source == "live://measurements":
            xs, ys, x_unit = _read_from_telemetry(params)
        elif source is not None:
            xs, ys, x_unit, source_desc = _read_from_file(source, params, axis_hints)
        elif app is not None:
            xs, ys, x_unit = _read_from_live_table(app, params, axis_hints)
        else:
            return None
    except (AutomationError, CapFileError, CsvDataError, ValueError, OSError) as exc:
        return RecipePhaseResult(
            phase="acquire",
            status="failed",
            message=f"Acquisition from '{source_desc}' failed: {exc}",
        )

    if not xs:
        return RecipePhaseResult(
            phase="acquire",
            status="failed",
            message=f"No finite paired samples found in '{source_desc}'.",
        )
    if convert_rad_to_deg and x_unit == PASCO_RADIAN_UNIT_ID:
        xs = [math.degrees(val) for val in xs]

    return RecipePhaseResult(
        phase="acquire",
        status="completed",
        message=f"Acquired {len(xs)} sample pairs from '{source_desc}'.",
        details={
            "data": {target_keys[0]: xs, target_keys[1]: ys},
            "points_count": len(xs),
            "source": source_desc,
        },
    )


class RecipeRegistry:
    """Registry maintaining active experiment automation recipes."""

    def __init__(self) -> None:
        """Initialize empty registry mappings."""
        self._recipes: dict[str, ExperimentRecipe] = {}
        self._aliases: dict[str, str] = {}

    def register(
        self,
        recipe: ExperimentRecipe,
        aliases: list[str] | None = None,
    ) -> None:
        """Register a recipe instance with optional name aliases."""
        self._recipes[recipe.experiment_id] = recipe
        if aliases:
            for alias in aliases:
                self._aliases[alias] = recipe.experiment_id

    def get(self, experiment_id: str) -> ExperimentRecipe:
        """Retrieve a registered recipe by ID or alias."""
        target_id = self._aliases.get(experiment_id, experiment_id)
        if target_id not in self._recipes:
            all_ids = list(self._recipes.keys()) + list(self._aliases.keys())
            available = sorted(set(all_ids))
            msg = (
                f"Unknown experiment recipe: '{experiment_id}'. "
                f"Available recipes: {available}"
            )
            raise KeyError(msg)
        return self._recipes[target_id]

    def list_all(self) -> list[dict[str, str]]:
        """Return metadata list of all registered experiment recipes."""
        return [
            {
                "experiment_id": r.experiment_id,
                "title": r.title,
                "description": r.description,
            }
            for r in self._recipes.values()
        ]


REGISTRY = RecipeRegistry()


def register_recipe(
    recipe: ExperimentRecipe,
    aliases: list[str] | None = None,
) -> None:
    """Register an experiment recipe in the global registry."""
    REGISTRY.register(recipe, aliases=aliases)


def get_recipe(experiment_id: str) -> ExperimentRecipe:
    """Get an experiment recipe from the global registry."""
    return REGISTRY.get(experiment_id)


def list_recipes() -> list[dict[str, str]]:
    """List all registered experiment recipes."""
    return REGISTRY.list_all()


def run_experiment_macro(
    experiment_id: str,
    action: str = "run",
    parameters: dict[str, Any] | None = None,
    app: Capstone | None = None,
) -> ExperimentMacroResult:
    """Execute a single phase or full macro workflow for an experiment."""
    recipe = get_recipe(experiment_id)
    normalized_action = action.strip().lower()
    params = dict(parameters or {})

    if normalized_action == "run":
        return recipe.run(params, app=app)

    if normalized_action == "setup":
        res = recipe.setup(params, app=app)
        return ExperimentMacroResult(
            success=res.status == "completed",
            experiment_id=recipe.experiment_id,
            action="setup",
            phase_results={"setup": res},
            summary=res.message,
            data=res.details,
            error=res.message if res.status != "completed" else None,
        )

    if normalized_action == "acquire":
        res = recipe.acquire(params, app=app)
        return ExperimentMacroResult(
            success=res.status == "completed",
            experiment_id=recipe.experiment_id,
            action="acquire",
            phase_results={"acquire": res},
            summary=res.message,
            data=res.details,
            error=res.message if res.status != "completed" else None,
        )

    if normalized_action == "analyze":
        res = recipe.analyze(params)
        return ExperimentMacroResult(
            success=res.status == "completed",
            experiment_id=recipe.experiment_id,
            action="analyze",
            phase_results={"analyze": res},
            summary=res.message,
            data=res.details,
            error=res.message if res.status != "completed" else None,
        )

    msg = (
        f"Unsupported action '{action}'. "
        "Allowed actions are 'setup', 'acquire', 'analyze', or 'run'."
    )
    raise ValueError(msg)
