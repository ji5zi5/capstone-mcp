# Copyright 2026 Capstone MCP contributors.
"""Sensor selection, sampling-rate traversal, and zero/tare automation."""

from __future__ import annotations

import time
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Literal

from capstone_mcp.acquisition import observe_recording
from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.instruments.models import (
    SamplingRateRequest,
    SamplingRateSelection,
    SensorSelection,
    SensorSelectionRequest,
    ZeroSensorRequest,
    ZeroSensorResult,
    _RateControls,
    _Settings,
)
from capstone_mcp.models import Action, Control, Snapshot
from capstone_mcp.ui_strings import label_matches

if TYPE_CHECKING:
    from collections.abc import Callable

# ---------------------------------------------------------------------------
# 1. Internal Helpers for Sampling Rate Controls
# ---------------------------------------------------------------------------


def _unique_suffix(snapshot: Snapshot, suffix: str) -> Control:
    controls = [
        control
        for control in snapshot.controls
        if control.visible and control.automation_id.endswith(suffix)
    ]
    if len(controls) != 1:
        msg = f"No unique visible control ending in {suffix}."
        raise AutomationError(msg)
    return controls[0]


def _settings(app: Capstone, handle: int) -> _Settings:
    recording, _ = observe_recording(app, handle)
    if recording.recording:
        msg = "Stop recording before changing sensor settings."
        raise AutomationError(msg)
    snapshot = app.snapshot(handle, 16, 10_000)
    selector = _unique_suffix(snapshot, ".SamplingRateTargetSelector")
    if recording.sampling_rate_display is None:
        msg = "The current sampling rate is not visible."
        raise AutomationError(msg)
    return _Settings(
        sensor=selector.name,
        sampling_rate=recording.sampling_rate_display,
    )


def _rate_controls(
    app: Capstone,
    handle: int,
    expected_sensor: str,
) -> _RateControls:
    recording, _ = observe_recording(app, handle)
    if recording.recording:
        msg = "Stop recording before changing sensor settings."
        raise AutomationError(msg)
    snapshot = app.snapshot(handle, 16, 10_000)
    selector = _unique_suffix(snapshot, ".SamplingRateTargetSelector")
    if selector.name != expected_sensor:
        msg = "Selected sampling sensor does not match the requested sensor."
        raise AutomationError(msg)
    increase = _unique_suffix(snapshot, ".IncreaseSampleRateButton")
    decrease = _unique_suffix(snapshot, ".DecreaseSampleRateButton")
    label = _unique_suffix(snapshot, ".SamplingRateLabel")
    return _RateControls(
        display=label.name,
        increase_ref=increase.ref,
        increase_enabled=increase.enabled,
        decrease_ref=decrease.ref,
        decrease_enabled=decrease.enabled,
    )


def _close_menu(
    app: Capstone,
    handle: int,
    popup_handles: set[int],
    *,
    allow_foreground: bool,
) -> None:
    _ = app.keys(handle, "{ESC}", allow_foreground=allow_foreground)
    visible_handles = {window.handle for window in app.windows()}
    if popup_handles & visible_handles:
        msg = "Sensor menu remained open after Escape; inspect Capstone."
        raise AutomationError(msg)


def _sensor_result(
    requested: str,
    before: _Settings,
    after: _Settings,
) -> SensorSelection:
    return SensorSelection(
        requested_sensor=requested,
        before_sensor=before.sensor,
        after_sensor=after.sensor,
        before_sampling_rate=before.sampling_rate,
        after_sampling_rate=after.sampling_rate,
        changed=before.sensor != after.sensor,
    )


# ---------------------------------------------------------------------------
# 2. Public Sensor Selection & Sampling Rate Operations
# ---------------------------------------------------------------------------


def select_sensor(
    app: Capstone,
    handle: int,
    request: SensorSelectionRequest,
) -> SensorSelection:
    """Select one unique menu item by exact observed name and verify the result."""
    before = _settings(app, handle)
    if before.sensor == request.sensor:
        return _sensor_result(request.sensor, before, before)

    before_handles = {window.handle for window in app.windows()}
    snapshot = app.snapshot(handle, 16, 10_000)
    selector = _unique_suffix(snapshot, ".SamplingRateTargetSelector")
    if not selector.enabled:
        msg = "The sampling sensor selector is unavailable."
        raise AutomationError(msg)
    _ = app.act(
        selector.ref,
        Action.INVOKE,
        allow_foreground=request.allow_foreground,
    )

    popup_handles = {
        window.handle for window in app.windows() if window.handle not in before_handles
    }
    menu_handles: list[int] = []
    for popup_handle in popup_handles:
        popup = app.snapshot(popup_handle, 4, 256)
        if any(
            control.visible and control.control_type == "MenuItem"
            for control in popup.controls
        ):
            menu_handles.append(popup_handle)
    if len(menu_handles) != 1:
        _close_menu(
            app,
            handle,
            popup_handles,
            allow_foreground=request.allow_foreground,
        )
        msg = "No unique Capstone sensor menu appeared."
        raise AutomationError(msg)

    menu = app.snapshot(menu_handles[0], 4, 256)
    matches = [
        control
        for control in menu.controls
        if control.visible
        and control.control_type == "MenuItem"
        and control.name == request.sensor
    ]
    if len(matches) != 1 or not matches[0].enabled:
        _close_menu(
            app,
            handle,
            popup_handles,
            allow_foreground=request.allow_foreground,
        )
        msg = "Requested sensor name is unavailable or not unique."
        raise AutomationError(msg)
    _ = app.act(
        matches[0].ref,
        Action.INVOKE,
        allow_foreground=request.allow_foreground,
    )
    after = _settings(app, handle)
    if after.sensor != request.sensor:
        msg = "Requested sensor was not selected after input delivery."
        raise AutomationError(msg)
    return _sensor_result(request.sensor, before, after)


def _step_rate(
    app: Capstone,
    handle: int,
    request: SamplingRateRequest,
    direction: Literal["increase", "decrease"],
    before: _RateControls,
) -> _RateControls:
    """Click one step from the controls just observed and return the new ones."""
    match direction:
        case "increase":
            ref, enabled = before.increase_ref, before.increase_enabled
        case "decrease":
            ref, enabled = before.decrease_ref, before.decrease_enabled
    if not enabled:
        msg = f"The {direction} sampling-rate step is unavailable."
        raise AutomationError(msg)
    _ = app.act(ref, Action.INVOKE, allow_foreground=request.allow_foreground)
    deadline = time.monotonic() + 2.0
    while True:
        after = _rate_controls(app, handle, request.sensor)
        if after.display != before.display:
            return after
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            msg = "Sampling-rate input was delivered but the display did not change."
            raise AutomationError(msg)
        time.sleep(min(0.05, remaining))


def _restore_rate(
    step: Callable[[_RateControls], _RateControls],
    expected: list[str],
    controls: _RateControls,
) -> None:
    for display in reversed(expected):
        controls = step(controls)
        if controls.display != display:
            msg = "Sampling rate could not be restored after bounded traversal."
            raise AutomationError(msg)


def _rate_parts(display: str) -> tuple[Decimal, str]:
    try:
        numeric, unit = display.strip().split(maxsplit=1)
        value = Decimal(numeric)
    except (InvalidOperation, ValueError) as error:
        msg = "Provide a decimal sampling rate and its displayed unit, such as 100 Hz."
        raise AutomationError(msg) from error
    if not value.is_finite() or value <= 0:
        msg = "Sampling rate must be finite and positive."
        raise AutomationError(msg)
    frequency_units = {"Hz": Decimal(1), "kHz": Decimal(1000), "MHz": Decimal(1000000)}
    period_units = {
        "s": Decimal(1),
        "ms": Decimal("0.001"),
        "us": Decimal("0.000001"),
        "µs": Decimal("0.000001"),
        "μs": Decimal("0.000001"),
    }
    if unit in frequency_units:
        return value * frequency_units[unit], "Hz"
    if unit in period_units:
        return Decimal(1) / (value * period_units[unit]), "Hz"
    # Unknown native units may be compared only to the same observed unit.
    return value, unit


def _rate_result(
    request: SamplingRateRequest,
    before: str,
    after: str,
    inputs: int,
) -> SamplingRateSelection:
    return SamplingRateSelection(
        sensor=request.sensor,
        requested_rate=request.target,
        before=before,
        after=after,
        changed=before != after,
        inputs_delivered=inputs,
    )


def target_sampling_rate(
    app: Capstone,
    handle: int,
    request: SamplingRateRequest,
) -> SamplingRateSelection:
    """Reach a supported rate without requiring identical decimal formatting."""
    controls = _rate_controls(app, handle, request.sensor)
    initial = controls.display
    current, unit = _rate_parts(initial)
    target, target_unit = _rate_parts(request.target)
    if unit != target_unit:
        msg = "Target rate must use the current display unit; no conversion is implied."
        raise AutomationError(msg)
    if current == target:
        return _rate_result(request, initial, initial, 0)
    increasing = current < target
    direction = "increase" if increasing else "decrease"
    reverse = "decrease" if increasing else "increase"
    previous: list[str] = []
    try:
        for _ in range(request.step_limit):
            enabled = (
                controls.increase_enabled if increasing else controls.decrease_enabled
            )
            if not enabled:
                break
            before = controls.display
            controls = _step_rate(app, handle, request, direction, controls)
            previous.append(before)
            value, after_unit = _rate_parts(controls.display)
            if after_unit != unit:
                break
            if value == target:
                return _rate_result(
                    request,
                    initial,
                    controls.display,
                    len(previous),
                )
            if (increasing and (value <= current or value > target)) or (
                not increasing and (value >= current or value < target)
            ):
                break
            current = value
    except Exception as error:
        msg = (
            f"Sampling-rate traversal failed; the rate may have changed from "
            f"{initial!r}. Restoration was not verified. Inspect Capstone before "
            "retrying; no automatic reverse inputs were sent."
        )
        raise AutomationError(msg) from error
    try:
        _restore_rate(
            lambda before: _step_rate(app, handle, request, reverse, before),
            previous,
            controls,
        )
    except Exception as error:
        msg = (
            f"Sampling-rate restoration to {initial!r} failed or is unverified. "
            "The rate may have changed; inspect Capstone before retrying."
        )
        raise AutomationError(msg) from error
    msg = (
        f"Sampling rate {request.target!r} is unsupported or exceeds the step limit "
        f"for sensor {request.sensor!r}; the original rate was restored."
    )
    raise AutomationError(msg)


# ---------------------------------------------------------------------------
# 3. Sensor Zero / Tare Operations
# ---------------------------------------------------------------------------


def _is_zero_button(ctrl: Control) -> bool:
    """Check if a control represents a Zero or Tare action."""
    if not ctrl.visible or not ctrl.enabled or ctrl.control_type != "Button":
        return False
    return (
        ctrl.automation_id.rsplit(".", 1)[-1].casefold() in {"zerobutton", "tarebutton"}
        or label_matches(ctrl.name, "STR_PROPERTY_SENSOR_ZERO_SENSOR")
        or ctrl.name.strip().casefold() in {"zero sensor", "tare sensor"}
    )


def _zero_buttons(app: Capstone, handle: int) -> list[Control]:
    snapshot = app.snapshot(handle, depth=16, limit=10_000)
    if snapshot.truncated:
        msg = "Sensor zeroing requires a complete snapshot."
        raise AutomationError(msg)
    return [ctrl for ctrl in snapshot.controls if _is_zero_button(ctrl)]


def _is_unzero_enabled(ctrl: Control) -> bool:
    if not ctrl.visible or not ctrl.enabled or ctrl.control_type != "Button":
        return False
    tail = ctrl.automation_id.rsplit(".", 1)[-1].casefold()
    name = ctrl.name.strip().casefold()
    return tail == "unzerobutton" or "remove sensor zero offset" in name


def _verify_zero_outcome(
    before_unzero: set[tuple[str, str]],
    before_texts: set[str],
    post_snap: Snapshot,
) -> bool:
    if post_snap.truncated:
        return False
    for ctrl in post_snap.controls:
        if not ctrl.visible:
            continue
        if (
            _is_unzero_enabled(ctrl)
            and (ctrl.automation_id, ctrl.name) not in before_unzero
        ):
            return True
        cname = ctrl.name.strip().casefold()
        if cname and cname not in before_texts and any(
            kw in cname for kw in ("zeroed", "tared", "offset cleared", "zero complete")
        ):
            return True
    return False


def zero_sensor(app: Capstone, request: ZeroSensorRequest) -> ZeroSensorResult:
    """Execute zero/tare for a specified sensor or all zeroable sensors."""
    if not request.allow_foreground:
        msg = "Sensor zeroing requires allow_foreground=true."
        raise AutomationError(msg)

    recording, _ = observe_recording(app, request.handle)
    if recording.recording:
        msg = "Stop recording before zeroing sensors."
        raise AutomationError(msg)
    initial_snap = app.snapshot(request.handle, depth=16, limit=10_000)
    if initial_snap.truncated:
        msg = "Sensor zeroing requires a complete snapshot."
        raise AutomationError(msg)
    zero_buttons = [ctrl for ctrl in initial_snap.controls if _is_zero_button(ctrl)]
    before_unzero = {
        (c.automation_id, c.name)
        for c in initial_snap.controls
        if _is_unzero_enabled(c)
    }
    before_texts = {
        c.name.strip().casefold()
        for c in initial_snap.controls
        if c.visible and c.name.strip()
    }

    if not zero_buttons:
        msg = "No zeroable sensors or Zero buttons found in the active window."
        raise AutomationError(msg)

    target_buttons: list[Control] = []
    if request.sensor_name:
        s_lower = request.sensor_name.strip().lower()
        target_buttons.extend(
            [
                btn
                for btn in zero_buttons
                if s_lower in btn.name.lower() or s_lower in btn.automation_id.lower()
            ],
        )
        if len(target_buttons) != 1:
            msg = f"Zero button for sensor '{request.sensor_name}' not uniquely found."
            raise AutomationError(msg)
    else:
        target_buttons = zero_buttons

    zeroed_names: list[str] = []
    for btn in target_buttons:
        recording, _ = observe_recording(app, request.handle)
        if recording.recording:
            msg = "Stop recording before zeroing sensors."
            raise AutomationError(msg)
        matches = [
            c
            for c in _zero_buttons(app, request.handle)
            if c.automation_id == btn.automation_id and c.name == btn.name
        ]
        if len(matches) != 1:
            msg = "Zero button became unavailable; no further zero inputs were sent."
            raise AutomationError(msg)
        _ = app.act(matches[0].ref, Action.INVOKE, allow_foreground=True)
        zeroed_names.append(btn.name.strip() or btn.automation_id)

    post_snap = app.snapshot(request.handle, depth=16, limit=10_000)
    verified = _verify_zero_outcome(before_unzero, before_texts, post_snap)
    detail = (
        f"Zero/Tare input delivered for {len(zeroed_names)} sensor(s): "
        f"{', '.join(zeroed_names)}."
    )

    return ZeroSensorResult(
        zeroed_sensors=zeroed_names,
        verified=verified,
        detail=(
            detail + " Zero offset confirmed in UI."
            if verified
            else detail
            + " Hardware completion is unverified; confirm before recording."
        ),
    )
