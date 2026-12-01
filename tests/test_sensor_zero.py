# Copyright 2026 Capstone MCP contributors.
"""Tests for dedicated sensor zero/tare tool."""

from unittest.mock import MagicMock

import pytest

from capstone_mcp import ui_strings
from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.instruments import (
    InstrumentAction,
    InstrumentRequest,
    InstrumentResult,
    ZeroSensorRequest,
    ZeroSensorResult,
    manage_instrument,
)
from capstone_mcp.instruments.sensors import _is_zero_button
from capstone_mcp.models import Action, Bounds, Control, Snapshot, Window


@pytest.mark.parametrize(
    ("name", "aid", "kind", "expected"),
    [
        ("Mettre à zéro le capteur", "", "Button", True),
        ("Force", "ForceSensor.ZeroButton", "Button", True),
        ("Remove Sensor Zero Offset", "Sensor.UnzeroButton", "Button", False),
        ("Zero Sensor Measurements at Start", "", "CheckBox", False),
        ("Zero Offset", "Scope.ZeroOffset", "Button", False),
        ("0", "", "Button", False),
    ],
)
def test_zero_action_identifies_only_sensor_commands(
    name: str, aid: str, kind: str, *, expected: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ui_strings, "_labels", lambda: {
        "STR_PROPERTY_SENSOR_ZERO_SENSOR": {"mettre à zéro le capteur"},
    })
    control = Control(
        name=name, automation_id=aid, control_type=kind, enabled=True, visible=True,
        ref="1", parent=None, bounds=Bounds(left=0, top=0, right=1, bottom=1),
    )
    assert _is_zero_button(control) is expected


def test_zero_sensor_raises_when_no_zero_button_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "capstone_mcp.instruments.sensors.observe_recording",
        MagicMock(return_value=(MagicMock(recording=False), "record")),
    )
    app = Capstone()
    mock_window = Window(
        handle=100,
        title="Capstone",
        process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])
    app.snapshot = MagicMock(
        return_value=Snapshot(
            window=mock_window,
            controls=[
                Control(
                    ref="ref:btn",
                    parent=None,
                    name="Record",
                    control_type="Button",
                    automation_id="record_btn",
                    enabled=True,
                    visible=True,
                    bounds=Bounds(left=0, top=0, right=50, bottom=50),
                ),
            ],
            truncated=False,
        ),
    )

    req = InstrumentRequest(
        action=InstrumentAction.ZERO_SENSOR,
        zero_sensor=ZeroSensorRequest(handle=100),
    )
    with pytest.raises(AutomationError, match="No zeroable sensors"):
        _ = manage_instrument(app, req)


def test_zero_sensor_all_sensors_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "capstone_mcp.instruments.sensors.observe_recording",
        MagicMock(return_value=(MagicMock(recording=False), "record")),
    )
    app = Capstone()
    mock_window = Window(
        handle=100,
        title="Capstone",
        process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])

    zero_btn1 = Control(
        ref="ref:zero1",
        parent=None,
        name="Zero Force Sensor",
        control_type="Button",
        automation_id="ForceSensor.ZeroButton",
        enabled=True,
        visible=True,
        bounds=Bounds(left=100, top=700, right=150, bottom=730),
    )
    zero_btn2 = Control(
        ref="ref:zero2",
        parent=None,
        name="Zero Pressure Sensor",
        control_type="Button",
        automation_id="PressureSensor.ZeroButton",
        enabled=True,
        visible=True,
        bounds=Bounds(left=200, top=700, right=250, bottom=730),
    )

    app.snapshot = MagicMock(
        return_value=Snapshot(
            window=mock_window,
            controls=[zero_btn1, zero_btn2],
            truncated=False,
        ),
    )
    app.act = MagicMock()

    req = InstrumentRequest(
        action=InstrumentAction.ZERO_SENSOR,
        zero_sensor=ZeroSensorRequest(handle=100, sensor_name=None),
    )
    inst_res = manage_instrument(app, req)

    assert isinstance(inst_res, InstrumentResult)
    assert isinstance(inst_res.zero_sensor, ZeroSensorResult)
    res = inst_res.zero_sensor
    assert len(res.zeroed_sensors) == 2
    assert res.verified is False
    assert app.act.call_count == 2


def test_zero_sensor_specific_sensor_success(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "capstone_mcp.instruments.sensors.observe_recording",
        MagicMock(return_value=(MagicMock(recording=False), "record")),
    )
    app = Capstone()
    mock_window = Window(
        handle=100,
        title="Capstone",
        process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])

    zero_btn1 = Control(
        ref="ref:zero1",
        parent=None,
        name="Zero Force Sensor",
        control_type="Button",
        automation_id="ForceSensor.ZeroButton",
        enabled=True,
        visible=True,
        bounds=Bounds(left=100, top=700, right=150, bottom=730),
    )
    zero_btn2 = Control(
        ref="ref:zero2",
        parent=None,
        name="Zero Pressure Sensor",
        control_type="Button",
        automation_id="PressureSensor.ZeroButton",
        enabled=True,
        visible=True,
        bounds=Bounds(left=200, top=700, right=250, bottom=730),
    )

    app.snapshot = MagicMock(
        return_value=Snapshot(
            window=mock_window,
            controls=[zero_btn1, zero_btn2],
            truncated=False,
        ),
    )
    app.act = MagicMock()

    req = InstrumentRequest(
        action=InstrumentAction.ZERO_SENSOR,
        zero_sensor=ZeroSensorRequest(handle=100, sensor_name="Force Sensor"),
    )
    inst_res = manage_instrument(app, req)

    assert isinstance(inst_res, InstrumentResult)
    assert isinstance(inst_res.zero_sensor, ZeroSensorResult)
    res = inst_res.zero_sensor
    assert res.zeroed_sensors == ["Zero Force Sensor"]
    assert res.verified is False
    assert app.act.call_count == 1
    app.act.assert_called_once_with("ref:zero1", Action.INVOKE, allow_foreground=True)


def test_zero_sensor_verifies_when_unzero_button_enables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "capstone_mcp.instruments.sensors.observe_recording",
        MagicMock(return_value=(MagicMock(recording=False), "record")),
    )
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    zero_btn = Control(
        ref="ref:zero1", parent=None, name="Zero Force Sensor", control_type="Button",
        automation_id="ForceSensor.ZeroButton", enabled=True, visible=True,
        bounds=Bounds(left=100, top=700, right=150, bottom=730),
    )
    invoked = False

    def _act(*_args: object, **_kwargs: object) -> None:
        nonlocal invoked
        invoked = True

    def _snap(*_args: object, **_kwargs: object) -> Snapshot:
        controls = [
            zero_btn,
            Control(
                ref="ref:unzero1", parent=None, name="Remove Sensor Zero Offset",
                control_type="Button", automation_id="ForceSensor.UnzeroButton",
                enabled=invoked, visible=True,
                bounds=Bounds(left=160, top=700, right=220, bottom=730),
            ),
        ]
        return Snapshot(window=mock_window, controls=controls, truncated=False)

    app.windows = MagicMock(return_value=[mock_window])
    app.snapshot = _snap
    app.act = MagicMock(side_effect=_act)

    inst_res = manage_instrument(
        app,
        InstrumentRequest(
            action=InstrumentAction.ZERO_SENSOR,
            zero_sensor=ZeroSensorRequest(handle=100, sensor_name="Force Sensor"),
        ),
    )
    assert isinstance(inst_res.zero_sensor, ZeroSensorResult)
    assert inst_res.zero_sensor.verified is True
    assert "confirmed in UI" in inst_res.zero_sensor.detail
