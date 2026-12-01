# Copyright 2026 Capstone MCP contributors.
"""Adapter for reading live telemetry series via CDP WebSocket fast-path."""

from __future__ import annotations

import math
import unicodedata
from typing import TYPE_CHECKING, Final

import httpx2

from capstone_mcp.bridge import DEFAULT_PORT
from capstone_mcp.data_sources.models import (
    DataSeries,
    DatasetMetadata,
    ExperimentSeries,
)
from capstone_mcp.session import UnifiedSessionManager

if TYPE_CHECKING:
    from collections.abc import Iterator

    from capstone_mcp.bridge import NativeInventory

MIN_SERIES_SAMPLES: Final = 2


class LiveMeasurementAdapter:
    """Adapter for querying live telemetry and inventory over CDP WebSocket."""

    def __init__(
        self,
        session: UnifiedSessionManager | None = None,
        debug_port: int | None = None,
    ) -> None:
        """Initialize adapter with optional session manager and port."""
        if session is not None and debug_port not in (None, session.debug_port):
            msg = "Use the supplied session's debug port for its telemetry history."
            raise ValueError(msg)
        self.session = session or UnifiedSessionManager(
            debug_port=DEFAULT_PORT if debug_port is None else debug_port,
        )
        self.debug_port = self.session.debug_port

    def _inventory(self) -> NativeInventory:
        try:
            return self.session.read_live_inventory(port=self.debug_port)
        except (httpx2.HTTPError, RuntimeError, OSError, ValueError) as exc:
            msg = (
                "Capstone is not running for live source: "
                f"live://measurements ({exc})"
            )
            raise ValueError(msg) from exc

    def list_datasets(self) -> list[DatasetMetadata]:
        """Return inventory metadata and counts of retained samples."""
        return [
            DatasetMetadata(
                name=name,
                units=units,
                run_id=None,
                sample_count=self.session.telemetry.sample_count(euid),
            )
            for euid, name, units in _measurements(self._inventory())
        ]

    def _resolve_measurement(
        self,
        inventory: NativeInventory,
        selector: str,
    ) -> tuple[str, str]:
        target = _normalized(selector)
        matches = [
            (euid, units)
            for euid, name, units in _measurements(inventory)
            if target and target in {_normalized(name), _normalized(euid)}
        ]
        if len(matches) != 1:
            msg = f"Expected one live measurement matching '{selector}'; use its EUID."
            raise ValueError(msg)
        return matches[0]

    def _paired_channel_series(
        self,
        inventory: NativeInventory,
        x_name: str,
        y_name: str,
    ) -> ExperimentSeries:
        x_euid, x_units = self._resolve_measurement(inventory, x_name)
        y_euid, y_units = self._resolve_measurement(inventory, y_name)
        x_snap = self.session.telemetry.get_snapshot(x_euid)
        y_snap = self.session.telemetry.get_snapshot(y_euid)
        if (
            len(x_snap.samples) < MIN_SERIES_SAMPLES
            or len(y_snap.samples) < MIN_SERIES_SAMPLES
        ):
            msg = "Collect at least two samples in the same Capstone session first."
            raise ValueError(msg)
        if x_snap.clock is None or y_snap.clock is None:
            msg = "Telemetry history has no timestamp provenance."
            raise ValueError(msg)
        x_times = [ts for ts, _ in x_snap.samples]
        y_times = [ts for ts, _ in y_snap.samples]
        if x_snap.clock.clock_id != y_snap.clock.clock_id or x_times != y_times:
            msg = "Use recorded data for paired measurements or a specific run."
            raise ValueError(msg)
        return ExperimentSeries(
            x=DataSeries(
                name=x_name,
                units=x_units,
                values=[val for _, val in x_snap.samples],
            ),
            y=DataSeries(
                name=y_name,
                units=y_units,
                values=[val for _, val in y_snap.samples],
            ),
            run_id=None,
            metadata={
                "source": "live_telemetry",
                "uri": "live://measurements",
                "x_basis": "matched_channel_timestamps",
                "clock_id": x_snap.clock.clock_id,
                "x_euid": x_euid,
                "y_euid": y_euid,
            },
        )

    def get_series(
        self,
        x_name: str,
        y_name: str,
        run_id: str | None = None,
    ) -> ExperimentSeries:
        """Read one measurement against time/index or a synchronously sampled pair."""
        axis = _normalized(x_name)
        by_time = axis in {"time", "t", "시간"}
        by_index = axis in {"index", "sample", "인덱스"}
        if run_id is not None:
            msg = "Use recorded data for paired measurements or a specific run."
            raise ValueError(msg)
        inventory = self._inventory()
        if not (by_time or by_index):
            return self._paired_channel_series(inventory, x_name, y_name)
        y_euid, y_units = self._resolve_measurement(inventory, y_name)
        snapshot = self.session.telemetry.get_snapshot(y_euid)
        samples = snapshot.samples
        if len(samples) < MIN_SERIES_SAMPLES:
            msg = "Collect at least two samples in the same Capstone session first."
            raise ValueError(msg)

        clock = snapshot.clock
        start = snapshot.first_timestamp
        if clock is None or start is None:
            msg = "Telemetry history has no timestamp provenance."
            raise ValueError(msg)
        elapsed = [timestamp - start for timestamp, _ in samples]
        if by_time and not all(math.isfinite(value) for value in elapsed):
            msg = "Telemetry elapsed time exceeds finite numeric range."
            raise ValueError(msg)
        units = {"seconds": "s", "milliseconds": "ms", "microseconds": "us",
                 "nanoseconds": "ns", "ticks": "ticks"}
        return ExperimentSeries(
            x=DataSeries(
                name=x_name,
                units=units[clock.unit] if by_time else "",
                values=(
                    list[float | None](elapsed)
                    if by_time else [
                        float(snapshot.first_sample_index + i)
                        for i in range(len(samples))
                    ]
                ),
            ),
            y=DataSeries(name=y_name, units=y_units, values=[v for _, v in samples]),
            run_id=None,
            metadata={
                "source": "live_telemetry",
                "uri": "live://measurements",
                "x_basis": (
                    "host_monotonic_elapsed"
                    if by_time and clock.clock_id.startswith("host-monotonic:")
                    else "declared_clock_elapsed" if by_time else "sample_index"
                ),
                "clock_id": clock.clock_id, "clock_unit": clock.unit,
                "clock_origin": clock.origin, "elapsed_origin": str(start),
                "y_euid": y_euid,
            },
        )


def _normalized(value: str) -> str:
    return unicodedata.normalize("NFC", value.strip()).casefold()


def _measurements(inventory: NativeInventory) -> Iterator[tuple[str, str, str]]:
    for item in inventory.measurements:
        if not isinstance(item, dict):
            continue
        euid = str(
            item.get("MeasurementEUID") or item.get("euid") or item.get("EUID") or "",
        )
        if euid:
            name = str(
                item.get("MeasurementName")
                or item.get("name")
                or item.get("Name")
                or euid,
            )
            units = str(
                item.get("Unit") or item.get("units") or item.get("Units") or "",
            )
            yield euid, name, units
