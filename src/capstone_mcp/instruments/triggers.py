# Copyright 2026 Capstone MCP contributors.
"""Intelligent recording conditions and manual sampling (Keep Sample) in Capstone."""

from __future__ import annotations

import contextlib
import re
from typing import TYPE_CHECKING, Final

from capstone_mcp.acquisition import observe_recording
from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.displays import click_control
from capstone_mcp.instruments._controls import select_observed_option, selected_text
from capstone_mcp.instruments.models import (
    KEEP_SAMPLE_SUFFIX,
    RECORDING_CONDITIONS_NAME,
    RECORDING_CONDITIONS_SUFFIX,
    SAMPLING_MODE_SUFFIX,
    ConditionSpec,
    KeepSampleRequest,
    KeepSampleResult,
    SamplingMode,
    SetRecordingConditionRequest,
    SetRecordingConditionResult,
    SetSamplingModeRequest,
    SetSamplingModeResult,
)

if TYPE_CHECKING:
    from capstone_mcp.models import Control, Snapshot

_FLOAT_RE = re.compile(r"[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
_FLOAT_TOL: Final = 1e-6
_OPTIONS_BUTTON_SUFFIX: Final = ".OptionsContainer.OptionsButton"
_SAMPLING_MODE_ALIASES: Final[dict[SamplingMode, tuple[str, ...]]] = {
    "continuous": ("continuous", "continuous mode"),
    "keep_sample": ("keep sample", "keep mode", "keep"),
    "fast_monitor": ("fast monitor", "fast monitor mode", "monitor"),
}

# ---------------------------------------------------------------------------
# 1. Internal Helpers
# ---------------------------------------------------------------------------


def _as_strict_int(val: object) -> int | None:
    if isinstance(val, bool):
        return 1 if val else 0
    if type(val) is int:
        return val
    return None


def _find_recording_conditions_toggle(controls: list[Control]) -> Control:
    """Find the Recording Conditions palette toggle button."""
    for ctrl in controls:
        if not ctrl.visible:
            continue
        cname = " ".join(ctrl.name.split())
        aid = ctrl.automation_id
        if ctrl.control_type in ("CheckBox", "Button") and (
            aid.endswith((RECORDING_CONDITIONS_SUFFIX, _OPTIONS_BUTTON_SUFFIX))
            or cname == RECORDING_CONDITIONS_NAME
            or RECORDING_CONDITIONS_NAME.lower() in cname.lower()
        ):
            return ctrl
    msg = "Recording Conditions toggle button not found in window snapshot."
    raise AutomationError(msg)


def _is_panel_open(app: Capstone, toggle_ctrl: Control) -> bool:
    """Check if the Recording Conditions drawer is currently open."""
    node = app.control(toggle_ctrl.ref)
    with contextlib.suppress(AttributeError, RuntimeError):
        if hasattr(node, "iface_toggle") and node.iface_toggle:
            toggle = node.iface_toggle
            for attr in ("ToggleState", "CurrentToggleState"):
                parsed = _as_strict_int(getattr(toggle, attr, None))
                if parsed in (0, 1):
                    return parsed == 1
        exp = getattr(node, "iface_expand_collapse", None)
        if exp is not None:
            for attr in ("ExpandCollapseState", "CurrentExpandCollapseState"):
                parsed = _as_strict_int(getattr(exp, attr, None))
                if parsed in (0, 1, 2, 3):
                    return parsed in (1, 2)
    msg = "Instrument drawer state is unobservable; no toggle was sent."
    raise AutomationError(msg)


def _set_input_text(app: Capstone, handle: int, ctrl: Control, text: str) -> None:
    """Set text on an edit control using ValuePattern or key typing."""
    if ctrl.control_type == "ComboBox":
        select_observed_option(app, ctrl, text)
        return
    node = app.control(ctrl.ref)
    try:
        node.iface_value.SetValue(text)
    except (AttributeError, RuntimeError):
        click_control(app, handle, ctrl, allow_foreground=True)
        if hasattr(app, "keys"):
            _ = app.keys(handle, "^a{BACKSPACE}")
        if hasattr(app, "type_text"):
            app.type_text(text)


def _find_condition_controls(
    controls: list[Control],
    prefix: str,
) -> tuple[Control | None, Control | None, Control | None]:
    """Find type selector, operator selector, and threshold edit for a condition."""
    p_lower = prefix.lower()
    type_ctrl: Control | None = None
    operator_ctrl: Control | None = None
    threshold_ctrl: Control | None = None

    for ctrl in controls:
        if not ctrl.visible:
            continue
        cname = ctrl.name.lower()
        aid = ctrl.automation_id.lower()
        if p_lower not in cname and p_lower not in aid:
            continue

        if ctrl.control_type in ("ComboBox", "RadioButton", "MenuItem"):
            if "operator" in cname or "operator" in aid:
                operator_ctrl = ctrl
            else:
                type_ctrl = ctrl
        elif ctrl.control_type == "Edit":
            threshold_ctrl = ctrl

    return type_ctrl, operator_ctrl, threshold_ctrl


def _apply_condition(
    app: Capstone,
    handle: int,
    prefix: str,
    cond: ConditionSpec,
    controls: list[Control],
) -> None:
    """Apply condition specification onto controls."""
    if cond.measurement is not None or cond.condition_type == "sensor_threshold":
        msg = "Sensor-trigger selection is unsupported; no trigger was changed."
        raise AutomationError(msg)
    del controls
    for index, value in (
        (0, cond.condition_type),
        (1, cond.operator),
        (2, cond.threshold),
    ):
        if value is None:
            continue
        snapshot = app.snapshot(handle, depth=16, limit=10_000)
        ctrl = _find_condition_controls(snapshot.controls, prefix)[index]
        if ctrl is None:
            msg = f"Required {prefix} condition control is unavailable."
            raise AutomationError(msg)
        _set_input_text(app, handle, ctrl, str(value))


def _read_value_text(app: Capstone, ctrl: Control) -> str | None:
    node = app.control(ctrl.ref)
    with contextlib.suppress(AttributeError, RuntimeError):
        val_iface = getattr(node, "iface_value", None)
        if val_iface is not None:
            for attr in ("Value", "CurrentValue"):
                val = getattr(val_iface, attr, None)
                if isinstance(val, str):
                    return val.strip()
    return None


def _is_selected_strict(app: Capstone, ctrl: Control) -> bool:
    node = app.control(ctrl.ref)
    with contextlib.suppress(AttributeError, RuntimeError):
        sel = getattr(node, "iface_selection_item", None)
        if sel is not None:
            for attr in ("IsSelected", "CurrentIsSelected"):
                if _as_strict_int(getattr(sel, attr, None)) == 1:
                    return True
        tog = getattr(node, "iface_toggle", None)
        if tog is not None:
            for attr in ("ToggleState", "CurrentToggleState"):
                if _as_strict_int(getattr(tog, attr, None)) == 1:
                    return True
    return False


def _control_matches_condition_value(
    app: Capstone,
    ctrl: Control | None,
    expected: str | float,
) -> bool:
    if ctrl is None:
        return False
    if ctrl.control_type == "ComboBox":
        with contextlib.suppress(AutomationError):
            norm_obs = selected_text(app, ctrl).replace("_", " ").strip().casefold()
            norm_exp = str(expected).replace("_", " ").strip().casefold()
            return norm_obs == norm_exp
        return False
    if ctrl.control_type in ("RadioButton", "MenuItem", "CheckBox"):
        return _is_selected_strict(app, ctrl)
    raw = _read_value_text(app, ctrl)
    if raw is None:
        return False
    matched = raw.strip().casefold() == str(expected).strip().casefold()
    if isinstance(expected, float):
        with contextlib.suppress(ValueError):
            matched = abs(float(raw) - expected) <= _FLOAT_TOL
    return matched


def _verify_recording_conditions(
    app: Capstone,
    post: Snapshot,
    request: SetRecordingConditionRequest,
) -> bool:
    if post.truncated:
        return False
    checks: list[tuple[str, ConditionSpec]] = []
    if request.start_condition is not None:
        checks.append(("start", request.start_condition))
    if request.stop_condition is not None:
        checks.append(("stop", request.stop_condition))
    for prefix, cond in checks:
        type_ctrl, op_ctrl, thr_ctrl = _find_condition_controls(post.controls, prefix)
        if not _control_matches_condition_value(app, type_ctrl, cond.condition_type):
            return False
        if cond.operator is not None and not _control_matches_condition_value(
            app, op_ctrl, cond.operator,
        ):
            return False
        if cond.threshold is not None and not _control_matches_condition_value(
            app, thr_ctrl, cond.threshold,
        ):
            return False
    return bool(checks)


def set_recording_condition(
    app: Capstone,
    request: SetRecordingConditionRequest,
) -> SetRecordingConditionResult:
    """Configure intelligent sensor threshold or duration-based recording conditions."""
    if not request.allow_foreground:
        msg = "Recording condition configuration requires allow_foreground=true."
        raise AutomationError(msg)

    if request.start_condition is None and request.stop_condition is None:
        msg = "At least one of start_condition or stop_condition must be provided."
        raise AutomationError(msg)

    for cond in (request.start_condition, request.stop_condition):
        if cond is not None and (
            cond.measurement is not None or cond.condition_type == "sensor_threshold"
        ):
            msg = "Sensor-trigger selection is unsupported; no trigger was changed."
            raise AutomationError(msg)
    snapshot = app.snapshot(request.handle, depth=16, limit=10_000)
    toggle_ctrl = _find_recording_conditions_toggle(snapshot.controls)
    was_open = _is_panel_open(app, toggle_ctrl)

    opened_by_tool = False
    if not was_open:
        click_control(app, request.handle, toggle_ctrl, allow_foreground=True)
        opened_by_tool = True
        snapshot = app.snapshot(request.handle, depth=16, limit=10_000)

    try:
        if request.start_condition is not None:
            _apply_condition(
                app,
                request.handle,
                "start",
                request.start_condition,
                snapshot.controls,
            )

        if request.stop_condition is not None:
            _apply_condition(
                app,
                request.handle,
                "stop",
                request.stop_condition,
                snapshot.controls,
            )

        post_snap = app.snapshot(request.handle, depth=16, limit=10_000)
        verified = _verify_recording_conditions(app, post_snap, request)
        detail = (
            "Recording conditions applied and verified."
            if verified
            else (
                "Recording-condition inputs delivered; "
                "native acceptance is unverified."
            )
        )
        return SetRecordingConditionResult(
            start_condition=request.start_condition,
            stop_condition=request.stop_condition,
            verified=verified,
            detail=detail,
        )
    finally:
        if opened_by_tool and not request.keep_open:
            fresh = app.snapshot(request.handle, depth=16, limit=10_000)
            current_toggle = _find_recording_conditions_toggle(fresh.controls)
            click_control(app, request.handle, current_toggle, allow_foreground=True)


def _matches_sampling_mode_label(text: str, mode: SamplingMode) -> bool:
    clean = " ".join(text.replace("_", " ").split()).casefold()
    if not clean:
        return False
    aliases = _SAMPLING_MODE_ALIASES.get(mode, ())
    return clean in aliases or any(alias in clean for alias in aliases)


def _infer_sampling_mode(app: Capstone, ctrl: Control) -> SamplingMode | None:
    if ctrl.control_type == "ComboBox":
        with contextlib.suppress(AutomationError):
            label = selected_text(app, ctrl)
            for candidate in ("continuous", "keep_sample", "fast_monitor"):
                if _matches_sampling_mode_label(label, candidate):
                    return candidate
        return None
    if ctrl.automation_id.endswith(".SamplingModesButton"):
        for candidate in ("continuous", "keep_sample", "fast_monitor"):
            if _matches_sampling_mode_label(ctrl.name, candidate):
                return candidate
    return None


def _find_sampling_mode_control(controls: list[Control], mode: SamplingMode) -> Control:
    """Find sampling mode selector combobox, popup button, or mode radio/button."""
    selector_suffixes = (SAMPLING_MODE_SUFFIX, ".ModeComboBox", ".SamplingModesButton")
    for ctrl in controls:
        if not ctrl.visible:
            continue
        cname = " ".join(ctrl.name.split()).casefold()
        if ctrl.automation_id.endswith(selector_suffixes) or "sampling mode" in cname:
            return ctrl
        if (
            ctrl.control_type in ("RadioButton", "Button")
            and _matches_sampling_mode_label(cname, mode)
        ):
            return ctrl

    msg = f"Sampling mode control for '{mode}' not found in active window."
    raise AutomationError(msg)


def _select_sampling_popup_item(
    app: Capstone,
    handle: int,
    mode: SamplingMode,
) -> bool:
    item_types = ("MenuItem", "Button", "ListItem", "RadioButton")
    snapshots = [app.snapshot(handle, depth=16, limit=10_000)]
    for win in app.windows():
        if win.handle == handle:
            continue
        with contextlib.suppress(AutomationError):
            snapshots.append(app.snapshot(win.handle, depth=10, limit=1000))
    for snap in snapshots:
        for ctrl in snap.controls:
            if (
                ctrl.visible
                and ctrl.enabled
                and ctrl.control_type in item_types
                and _matches_sampling_mode_label(ctrl.name, mode)
                and not ctrl.automation_id.endswith(".SamplingModesButton")
            ):
                click_control(app, snap.window.handle, ctrl, allow_foreground=True)
                return True
    return False


def _verify_sampling_mode_applied(
    app: Capstone,
    post: Snapshot,
    mode: SamplingMode,
) -> bool:
    if post.truncated:
        return False
    with contextlib.suppress(AutomationError):
        post_ctrl = _find_sampling_mode_control(post.controls, mode)
        if (
            post_ctrl.control_type == "ComboBox"
            or post_ctrl.automation_id.endswith(".SamplingModesButton")
        ):
            return _infer_sampling_mode(app, post_ctrl) == mode
        return _is_selected_strict(app, post_ctrl)
    return False


def set_sampling_mode(
    app: Capstone,
    request: SetSamplingModeRequest,
) -> SetSamplingModeResult:
    """Switch Capstone sampling mode between modes (continuous, keep_sample)."""
    if not request.allow_foreground:
        msg = "Sampling mode operation requires allow_foreground=true."
        raise AutomationError(msg)

    snapshot = app.snapshot(request.handle, depth=16, limit=10_000)
    mode_ctrl = _find_sampling_mode_control(snapshot.controls, request.mode)
    previous_mode = _infer_sampling_mode(app, mode_ctrl)

    if (
        mode_ctrl.automation_id.endswith(".SamplingModesButton")
        and previous_mode == request.mode
    ):
        return SetSamplingModeResult(
            mode=request.mode,
            previous_mode=previous_mode,
            verified=True,
            detail=f"Sampling mode '{request.mode}' is already active and verified.",
        )

    node = app.control(mode_ctrl.ref)
    if mode_ctrl.control_type == "ComboBox":
        _set_input_text(app, request.handle, mode_ctrl, request.mode)
    elif mode_ctrl.automation_id.endswith(".SamplingModesButton"):
        click_control(app, request.handle, mode_ctrl, allow_foreground=True)
        if not _select_sampling_popup_item(app, request.handle, request.mode):
            if hasattr(app, "keys"):
                _ = app.keys(request.handle, "{ESC}", allow_foreground=True)
            msg = (
                f"Sampling mode option '{request.mode}' was not observed in "
                "SamplingModesButton popup."
            )
            raise AutomationError(msg)
    elif hasattr(node, "iface_selection_item") and node.iface_selection_item:
        with contextlib.suppress(AttributeError, RuntimeError):
            node.iface_selection_item.Select()
    else:
        click_control(app, request.handle, mode_ctrl, allow_foreground=True)

    post = app.snapshot(request.handle, depth=16, limit=10_000)
    verified = _verify_sampling_mode_applied(app, post, request.mode)
    detail = (
        f"Sampling mode '{request.mode}' applied and verified."
        if verified
        else f"Sampling mode '{request.mode}' requested; acceptance is unverified."
    )
    return SetSamplingModeResult(
        mode=request.mode,
        previous_mode=previous_mode,
        verified=verified,
        detail=detail,
    )


def _find_keep_sample_button(controls: list[Control]) -> Control:
    """Find the Keep Sample button in the active window."""
    for ctrl in controls:
        if not ctrl.visible:
            continue
        cname = ctrl.name.strip().lower()
        aid = ctrl.automation_id
        if (
            aid.endswith((KEEP_SAMPLE_SUFFIX, ".KeepSample"))
            or cname == "keep sample"
            or "keep sample" in cname
        ):
            return ctrl
    msg = "Keep Sample button not found. Ensure Capstone is in Keep Sample mode."
    raise AutomationError(msg)


def _find_manual_value_input(
    controls: list[Control],
    variable_name: str | None,
) -> Control | None:
    """Find input edit box for manual independent variable entry."""
    for ctrl in controls:
        if not ctrl.visible or ctrl.control_type != "Edit":
            continue
        cname = ctrl.name.strip().lower()
        aid = ctrl.automation_id.lower()
        if variable_name and variable_name.lower() in cname:
            return ctrl
        if "value" in cname or "value" in aid or "sample" in aid:
            return ctrl

    # Fallback to any visible Edit control
    edits = [c for c in controls if c.visible and c.control_type == "Edit"]
    return edits[0] if edits else None


def _did_sample_retain(
    before: Snapshot,
    after: Snapshot,
    requested_value: float | None,
) -> bool:
    if after.truncated:
        return False
    before_items = [
        c.name.strip() for c in before.controls
        if c.visible and c.control_type in ("DataItem", "Text") and c.name.strip()
    ]
    after_items = [
        c.name.strip() for c in after.controls
        if c.visible and c.control_type in ("DataItem", "Text") and c.name.strip()
    ]
    if requested_value is not None:
        new_items = [item for item in after_items if item not in before_items]
        for text in new_items:
            for match in _FLOAT_RE.findall(text):
                with contextlib.suppress(ValueError):
                    if abs(float(match) - requested_value) <= _FLOAT_TOL:
                        return True
    before_keep = {
        c.name.strip() for c in before.controls
        if c.visible and ("sample" in c.name.lower() or "kept" in c.name.lower())
    }
    for ctrl in after.controls:
        if not ctrl.visible:
            continue
        name = ctrl.name.strip()
        if (
            name
            and name not in before_keep
            and ("kept" in name.lower() or "sample" in name.lower())
            and any(ch.isdigit() for ch in name)
        ):
            return True
    return False


def keep_sample(
    app: Capstone,
    request: KeepSampleRequest,
) -> KeepSampleResult:
    """Record a discrete data point in manual sampling (Keep Sample) mode."""
    if not request.allow_foreground:
        msg = "Keep sample operation requires allow_foreground=true."
        raise AutomationError(msg)

    state, _ = observe_recording(app, request.handle)
    if not state.recording:
        msg = "Start recording in Keep Sample mode before keeping a sample."
        raise AutomationError(msg)
    snapshot = app.snapshot(request.handle, depth=16, limit=10_000)
    keep_btn = _find_keep_sample_button(snapshot.controls)

    if not keep_btn.enabled:
        msg = "Keep Sample control is disabled."
        raise AutomationError(msg)
    click_control(app, request.handle, keep_btn, allow_foreground=True)

    if request.value is not None:
        post_snap = app.snapshot(request.handle, depth=16, limit=10_000)
        input_ctrl = _find_manual_value_input(post_snap.controls, request.variable_name)
        if input_ctrl is None:
            msg = "Manual value input missing; sample retention is unverified."
            raise AutomationError(msg)
        if input_ctrl is not None:
            _set_input_text(app, request.handle, input_ctrl, str(request.value))
            if hasattr(app, "keys"):
                _ = app.keys(request.handle, "{ENTER}", allow_foreground=True)

    verify_snap = app.snapshot(request.handle, depth=16, limit=10_000)
    retained = _did_sample_retain(snapshot, verify_snap, request.value)
    if retained:
        detail = (
            f"Keep Sample recorded and verified with value {request.value}."
            if request.value is not None
            else "Keep Sample recorded and verified."
        )
    else:
        detail = (
            f"Keep Sample input delivered with value {request.value}; "
            "retention unverified."
            if request.value is not None
            else "Keep Sample input delivered; sample retention is unverified."
        )

    return KeepSampleResult(
        recorded_value=request.value,
        variable_name=request.variable_name,
        sample_retained=retained,
        verified=retained,
        detail=detail,
    )
