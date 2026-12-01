# Copyright 2026 Capstone MCP contributors.
"""Unified offline numerical, spectral, calculus, and saved-file analysis engine."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, ClassVar, Final, Literal, Self

from pydantic import ConfigDict, Field, FiniteFloat, model_validator

from capstone_mcp.analysis import (
    AnalysisError,
    FitInput,
    LinearFit,
    RunComparison,
    RunSamples,
    compare_runs,
    linear_fit,
)
from capstone_mcp.data_sources.adapters.csv_file import read_csv_all_columns
from capstone_mcp.experiment_analysis import (
    CapDatasetProvenance,
    CapRunComparisonResult,
    ExperimentAnalysisError,
    compare_cap_selectors,
    extract_cap_series_for_analysis,
)
from capstone_mcp.models import Model
from capstone_mcp.numerics import (
    compare_sinusoid_phase,
    compute_derivative,
    compute_integral,
    compute_power_spectrum,
    compute_series_summary,
    fit_exponential_decay,
    fit_polynomial_series,
    fit_sinusoid_series,
    fit_weighted_linear_series,
)

MAX_SPECTRUM_PREVIEW: Final = 256


class AnalysisAction(StrEnum):
    """Supported offline numerical and saved-file analysis operations."""

    SUMMARY = "summary"
    LINEAR = "linear"
    WEIGHTED_LINEAR = "weighted_linear"
    POLYNOMIAL = "polynomial"
    EXPONENTIAL = "exponential"
    SINUSOID = "sinusoid"
    PHASE_DIFF = "phase_diff"
    FFT = "fft"
    DERIVATIVE = "derivative"
    INTEGRAL = "integral"
    COMPARE_DATASETS = "compare_datasets"


_PAIRED_XY_ACTIONS: Final = frozenset({
    AnalysisAction.LINEAR,
    AnalysisAction.WEIGHTED_LINEAR,
    AnalysisAction.POLYNOMIAL,
    AnalysisAction.EXPONENTIAL,
    AnalysisAction.SINUSOID,
    AnalysisAction.PHASE_DIFF,
    AnalysisAction.FFT,
    AnalysisAction.DERIVATIVE,
    AnalysisAction.INTEGRAL,
})


class AnalyzeDataRequest(Model):
    """Compound request for offline numerical, spectral, and .cap/.csv analysis."""

    model_config: ClassVar[ConfigDict] = ConfigDict(extra="forbid")

    action: AnalysisAction
    # Inline numeric series
    x: Annotated[list[FiniteFloat] | None, Field(max_length=1_000_000)] = None
    y: Annotated[list[FiniteFloat] | None, Field(max_length=1_000_000)] = None
    y2: Annotated[list[FiniteFloat] | None, Field(max_length=1_000_000)] = None
    weights: Annotated[list[FiniteFloat] | None, Field(max_length=1_000_000)] = None
    runs: list[RunSamples] | None = None

    # File-backed selection (.cap or .csv/.tsv)
    source_path: str | None = None
    x_dataset: int | str | None = None
    y_dataset: int | str | None = None
    y2_dataset: int | str | None = None
    datasets: Annotated[list[int | str] | None, Field(min_length=2)] = None
    run_id: str | None = None

    # Model options
    degree: Annotated[int, Field(ge=1, le=8)] = 2
    with_offset: bool = False
    frequency_hz: Annotated[FiniteFloat | None, Field(gt=0)] = None
    window: Literal["hann", "rectangular"] = "hann"
    remove_dc: bool = True
    top_peaks: Annotated[int, Field(ge=1, le=50)] = 5

    def _validate_file_inputs(self) -> None:
        if self.x is not None or self.y is not None or self.y2 is not None:
            msg = "Provide either inline arrays (x/y/y2) or source_path, not both."
            raise ValueError(msg)
        if self.action == AnalysisAction.COMPARE_DATASETS:
            if not self.datasets:
                msg = "compare_datasets with source_path requires datasets list."
                raise ValueError(msg)
            return
        if self.y_dataset is None:
            msg = "File-backed analysis requires y_dataset."
            raise ValueError(msg)
        if self.action in _PAIRED_XY_ACTIONS and self.x_dataset is None:
            msg = (
                f"{self.action.value} from a file requires both x_dataset "
                "and y_dataset."
            )
            raise ValueError(msg)
        if self.action == AnalysisAction.PHASE_DIFF and self.y2_dataset is None:
            msg = "phase_diff from a file requires y2_dataset."
            raise ValueError(msg)

    def _validate_inline_inputs(self) -> None:
        if self.action == AnalysisAction.COMPARE_DATASETS:
            if not self.runs:
                msg = "compare_datasets without source_path requires runs."
                raise ValueError(msg)
            return
        if self.y is None:
            msg = f"{self.action.value} requires inline y samples or source_path."
            raise ValueError(msg)
        if self.action in _PAIRED_XY_ACTIONS and self.x is None:
            msg = f"{self.action.value} requires inline x and y samples."
            raise ValueError(msg)
        if self.action == AnalysisAction.PHASE_DIFF and self.y2 is None:
            msg = "phase_diff requires inline y2 samples."
            raise ValueError(msg)

    @model_validator(mode="after")
    def validate_action_inputs(self) -> Self:
        """Fail fast when required selectors or arrays for the action are missing."""
        if self.source_path is not None:
            self._validate_file_inputs()
        else:
            self._validate_inline_inputs()
        return self


class AnalyzeDataProvenance(Model):
    """Source file provenance attached when analyzing .cap or .csv data."""

    source_path: str
    source_format: Literal["cap", "csv", "inline"]
    run_id: str | None = None
    x: CapDatasetProvenance | None = None
    y: CapDatasetProvenance | None = None
    y2: CapDatasetProvenance | None = None


class AnalyzeDataResult(Model):
    """Structured result envelope returned by capstone_analyze_data."""

    action: AnalysisAction
    sample_count: int
    provenance: AnalyzeDataProvenance | None = None
    linear_fit: LinearFit | None = None
    run_comparison: list[RunComparison] | None = None
    cap_comparison: CapRunComparisonResult | None = None
    details: dict[str, Any] = Field(default_factory=dict)


def _require_value[T](value: T | None, message: str) -> T:
    if value is None:
        raise AnalysisError(message)
    return value


def _pick_csv_column(
    columns: dict[str, list[float]],
    selector: int | str,
) -> tuple[str, list[float]]:
    if isinstance(selector, int):
        keys = list(columns.keys())
        if not 0 <= selector < len(keys):
            msg = f"CSV column index {selector} out of range 0..{len(keys) - 1}."
            raise ExperimentAnalysisError(msg)
        name = keys[selector]
        return name, columns[name]
    if selector not in columns:
        msg = f"CSV column {selector!r} not found."
        raise ExperimentAnalysisError(msg)
    return selector, columns[selector]


def _load_csv_series(
    request: AnalyzeDataRequest,
) -> tuple[
    list[float] | None,
    list[float],
    list[float] | None,
    AnalyzeDataProvenance,
]:
    path = Path(str(request.source_path)).resolve()
    if not path.is_file():
        msg = f"Data file does not exist: {path}"
        raise FileNotFoundError(msg)
    columns = read_csv_all_columns(path)
    y_selector = _require_value(request.y_dataset, "File analysis requires y_dataset.")
    _, y_vals = _pick_csv_column(columns, y_selector)
    x_vals = (
        _pick_csv_column(columns, request.x_dataset)[1]
        if request.x_dataset is not None
        else None
    )
    y2_vals = (
        _pick_csv_column(columns, request.y2_dataset)[1]
        if request.y2_dataset is not None
        else None
    )
    return (
        x_vals,
        y_vals,
        y2_vals,
        AnalyzeDataProvenance(source_path=str(path), source_format="csv"),
    )


def _resolve_xy_inputs(
    request: AnalyzeDataRequest,
) -> tuple[
    list[float] | None,
    list[float],
    list[float] | None,
    AnalyzeDataProvenance | None,
]:
    if request.source_path is None:
        return (
            None if request.x is None else [float(v) for v in request.x],
            [float(v) for v in request.y or []],
            None if request.y2 is None else [float(v) for v in request.y2],
            None,
        )

    path = Path(request.source_path)
    if path.suffix.lower() == ".cap":
        y_selector = _require_value(
            request.y_dataset, "File analysis requires y_dataset.",
        )
        x_vals, y_vals, y2_vals, x_prov, y_prov, y2_prov = (
            extract_cap_series_for_analysis(
                path,
                y_selector=y_selector,
                x_selector=request.x_dataset,
                y2_selector=request.y2_dataset,
                run_id=request.run_id,
            )
        )
        return (
            x_vals,
            y_vals,
            y2_vals,
            AnalyzeDataProvenance(
                source_path=str(path.resolve()),
                source_format="cap",
                run_id=request.run_id or y_prov.run_name,
                x=x_prov,
                y=y_prov,
                y2=y2_prov,
            ),
        )
    if path.suffix.lower() in {".csv", ".tsv"}:
        return _load_csv_series(request)

    msg = f"Unsupported source file extension: {path.suffix}"
    raise AnalysisError(msg)


def _run_compare_datasets(request: AnalyzeDataRequest) -> AnalyzeDataResult:
    if request.source_path is not None:
        path = Path(request.source_path)
        selectors = _require_value(
            request.datasets, "compare_datasets requires datasets list.",
        )
        if path.suffix.lower() == ".cap":
            comp = compare_cap_selectors(
                path, selectors, run_id=request.run_id,
            )
            return AnalyzeDataResult(
                action=request.action,
                sample_count=sum(item.sample_count for item in comp.datasets),
                provenance=AnalyzeDataProvenance(
                    source_path=str(path.resolve()),
                    source_format="cap",
                    run_id=request.run_id,
                ),
                run_comparison=comp.comparison,
                cap_comparison=comp,
            )
        if path.suffix.lower() in {".csv", ".tsv"}:
            columns = read_csv_all_columns(path)
            runs = [
                RunSamples(name=name, values=vals)
                for name, vals in (
                    _pick_csv_column(columns, sel) for sel in selectors
                )
            ]
            compared = compare_runs(runs)
            return AnalyzeDataResult(
                action=request.action,
                sample_count=sum(r.count for r in compared),
                provenance=AnalyzeDataProvenance(
                    source_path=str(path.resolve()),
                    source_format="csv",
                ),
                run_comparison=compared,
            )
        msg = f"Unsupported source file extension: {path.suffix}"
        raise AnalysisError(msg)

    inline_runs = _require_value(
        request.runs, "compare_datasets requires runs when source_path is omitted.",
    )
    compared = compare_runs(inline_runs)
    return AnalyzeDataResult(
        action=request.action,
        sample_count=sum(r.count for r in compared),
        run_comparison=compared,
    )


def _handle_summary(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del request, y2_vals
    y_sum = compute_series_summary(y_vals)
    details: dict[str, Any] = {
        "y_summary": {
            "count": y_sum.count,
            "mean": y_sum.mean,
            "std_dev": y_sum.std_dev,
            "min": y_sum.min_val,
            "max": y_sum.max_val,
            "peak_abs": y_sum.peak_val,
        },
    }
    if x_vals is not None:
        x_sum = compute_series_summary(x_vals)
        details["x_summary"] = {
            "count": x_sum.count,
            "mean": x_sum.mean,
            "std_dev": x_sum.std_dev,
            "min": x_sum.min_val,
            "max": x_sum.max_val,
            "peak_abs": x_sum.peak_val,
        }
    return AnalyzeDataResult(
        action=AnalysisAction.SUMMARY,
        sample_count=y_sum.count,
        provenance=provenance,
        details=details,
    )


def _handle_linear(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del request, y2_vals
    xs = _require_value(x_vals, "linear fit requires x samples.")
    fit = linear_fit(FitInput(x=xs, y=y_vals))
    return AnalyzeDataResult(
        action=AnalysisAction.LINEAR,
        sample_count=fit.count,
        provenance=provenance,
        linear_fit=fit,
        details={
            "slope": fit.slope,
            "intercept": fit.intercept,
            "r_squared": fit.r_squared,
        },
    )


def _handle_weighted_linear(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del y2_vals
    xs = _require_value(x_vals, "weighted_linear requires x samples.")
    weights = _require_value(
        request.weights, "weighted_linear requires explicit positive weights.",
    )
    w_fit = fit_weighted_linear_series(xs, y_vals, [float(w) for w in weights])
    return AnalyzeDataResult(
        action=AnalysisAction.WEIGHTED_LINEAR,
        sample_count=len(xs),
        provenance=provenance,
        details={
            "slope": w_fit.slope,
            "intercept": w_fit.intercept,
            "r_squared": w_fit.r_squared,
            "std_err_slope": w_fit.std_err_slope,
            "std_err_intercept": w_fit.std_err_intercept,
            "residuals": w_fit.residuals[:MAX_SPECTRUM_PREVIEW],
            "truncated": len(w_fit.residuals) > MAX_SPECTRUM_PREVIEW,
        },
    )


def _handle_polynomial(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del y2_vals
    xs = _require_value(x_vals, "polynomial fit requires x samples.")
    poly = fit_polynomial_series(xs, y_vals, degree=request.degree)
    return AnalyzeDataResult(
        action=AnalysisAction.POLYNOMIAL,
        sample_count=len(xs),
        provenance=provenance,
        details={
            "degree": poly.degree,
            "coefficients": poly.coefficients,
            "r_squared": poly.r_squared,
        },
    )


def _handle_exponential(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del y2_vals
    xs = _require_value(x_vals, "exponential fit requires x samples.")
    exp_fit = fit_exponential_decay(
        xs, y_vals, with_offset=request.with_offset,
    )
    return AnalyzeDataResult(
        action=AnalysisAction.EXPONENTIAL,
        sample_count=exp_fit.count,
        provenance=provenance,
        details={
            "amplitude": exp_fit.amplitude,
            "amplitude_at_start": exp_fit.amplitude_at_start,
            "x_start": exp_fit.x_start,
            "rate": exp_fit.rate,
            "offset": exp_fit.offset,
            "tau": exp_fit.tau,
            "r_squared": exp_fit.r_squared,
            "rmse": exp_fit.rmse,
            "with_offset": exp_fit.with_offset,
        },
    )


def _handle_sinusoid(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del y2_vals
    xs = _require_value(x_vals, "sinusoid fit requires x samples.")
    sin_fit = fit_sinusoid_series(
        xs, y_vals, frequency_hz=request.frequency_hz,
    )
    return AnalyzeDataResult(
        action=AnalysisAction.SINUSOID,
        sample_count=sin_fit.count,
        provenance=provenance,
        details={
            "offset": sin_fit.offset,
            "amplitude": sin_fit.amplitude,
            "frequency_hz": sin_fit.frequency_hz,
            "angular_freq_rad_s": sin_fit.angular_freq_rad_s,
            "period_s": sin_fit.period_s,
            "phase_rad": sin_fit.phase_rad,
            "phase_deg": sin_fit.phase_deg,
            "r_squared": sin_fit.r_squared,
            "rmse": sin_fit.rmse,
        },
    )


def _handle_phase_diff(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    xs = _require_value(x_vals, "phase_diff requires x samples.")
    y2s = _require_value(y2_vals, "phase_diff requires y2 samples.")
    phase = compare_sinusoid_phase(
        xs, y_vals, y2s, frequency_hz=request.frequency_hz,
    )
    return AnalyzeDataResult(
        action=AnalysisAction.PHASE_DIFF,
        sample_count=phase.count,
        provenance=provenance,
        details={
            "frequency_hz": phase.frequency_hz,
            "angular_freq_rad_s": phase.angular_freq_rad_s,
            "phase_diff_rad": phase.phase_diff_rad,
            "phase_diff_deg": phase.phase_diff_deg,
            "amplitude_ratio": phase.amplitude_ratio,
            "reference_amplitude": phase.reference.amplitude,
            "target_amplitude": phase.target.amplitude,
            "reference_r_squared": phase.reference.r_squared,
            "target_r_squared": phase.target.r_squared,
        },
    )


def _handle_fft(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del y2_vals
    xs = _require_value(x_vals, "fft analysis requires x timestamps.")
    spec = compute_power_spectrum(
        xs,
        y_vals,
        window=request.window,
        remove_dc=request.remove_dc,
        top_peaks=request.top_peaks,
    )
    return AnalyzeDataResult(
        action=AnalysisAction.FFT,
        sample_count=spec.sample_count,
        provenance=provenance,
        details={
            "sample_rate_hz": spec.sample_rate_hz,
            "frequency_resolution_hz": spec.frequency_resolution_hz,
            "window": spec.window,
            "peaks": [
                {
                    "frequency_hz": p.frequency_hz,
                    "amplitude": p.amplitude,
                    "power_fraction": p.power_fraction,
                }
                for p in spec.peaks
            ],
            "frequencies_hz": spec.frequencies_hz[:MAX_SPECTRUM_PREVIEW],
            "amplitudes": spec.amplitudes[:MAX_SPECTRUM_PREVIEW],
            "truncated": len(spec.frequencies_hz) > MAX_SPECTRUM_PREVIEW,
        },
    )


def _handle_derivative(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del request, y2_vals
    xs = _require_value(x_vals, "derivative requires x samples.")
    deriv = compute_derivative(xs, y_vals)
    return AnalyzeDataResult(
        action=AnalysisAction.DERIVATIVE,
        sample_count=deriv.count,
        provenance=provenance,
        details={
            "min_value": deriv.min_value,
            "max_value": deriv.max_value,
            "mean_value": deriv.mean_value,
            "peak_abs_value": deriv.peak_abs_value,
            "peak_x": deriv.peak_x,
            "derivatives": deriv.derivatives,
            "truncated": deriv.truncated,
        },
    )


def _handle_integral(
    request: AnalyzeDataRequest,
    x_vals: list[float] | None,
    y_vals: list[float],
    y2_vals: list[float] | None,
    provenance: AnalyzeDataProvenance | None,
) -> AnalyzeDataResult:
    del request, y2_vals
    xs = _require_value(x_vals, "integral requires x samples.")
    integral = compute_integral(xs, y_vals)
    return AnalyzeDataResult(
        action=AnalysisAction.INTEGRAL,
        sample_count=integral.count,
        provenance=provenance,
        details={
            "total_area": integral.total_area,
            "abs_area": integral.abs_area,
            "x_start": integral.x_start,
            "x_end": integral.x_end,
            "cumulative": integral.cumulative,
            "truncated": integral.truncated,
        },
    )


_ACTION_HANDLERS: Final = {
    AnalysisAction.SUMMARY: _handle_summary,
    AnalysisAction.LINEAR: _handle_linear,
    AnalysisAction.WEIGHTED_LINEAR: _handle_weighted_linear,
    AnalysisAction.POLYNOMIAL: _handle_polynomial,
    AnalysisAction.EXPONENTIAL: _handle_exponential,
    AnalysisAction.SINUSOID: _handle_sinusoid,
    AnalysisAction.PHASE_DIFF: _handle_phase_diff,
    AnalysisAction.FFT: _handle_fft,
    AnalysisAction.DERIVATIVE: _handle_derivative,
    AnalysisAction.INTEGRAL: _handle_integral,
}


def execute_offline_analysis(request: AnalyzeDataRequest) -> AnalyzeDataResult:
    """Dispatch compound offline numerical, spectral, calculus, or file analysis."""
    if request.action == AnalysisAction.COMPARE_DATASETS:
        return _run_compare_datasets(request)

    x_vals, y_vals, y2_vals, provenance = _resolve_xy_inputs(request)
    handler = _ACTION_HANDLERS[request.action]
    return handler(request, x_vals, y_vals, y2_vals, provenance)
