# Copyright 2026 Capstone MCP contributors.
"""Tests for high-level calculator formula creation tool."""

from unittest.mock import MagicMock

import pytest

from capstone_mcp.calculator import (
    CreateCalculationRequest,
    CreateCalculationResult,
    _find_editor_controls,
    _parse_calculation_name,
    create_calculation,
)
from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.models import Bounds, Control, Snapshot, Window


def _editor(ref: str, name: str, *, enabled: bool = True) -> Control:
    return Control(ref=ref, parent=None, name=name, control_type="Edit",
                   automation_id="", enabled=enabled, visible=True,
                   bounds=Bounds(left=0, top=0, right=100, bottom=30))


@pytest.mark.parametrize(("name", "enabled"), [("Search", True), ("Formula", False)])
def test_unrelated_or_disabled_edit_is_never_used(name: str, *, enabled: bool) -> None:
    bounds = Bounds(left=0, top=0, right=800, bottom=600)
    snapshot = Snapshot(
        window=Window(handle=1, title="Capstone", process_id=1, bounds=bounds),
        controls=[_editor("a", name, enabled=enabled)], truncated=False,
    )
    with pytest.raises(AutomationError, match="formula editor"):
        _find_editor_controls(snapshot, require_unit=False)


def test_create_calculation_rejects_empty_expression() -> None:
    app = Capstone()
    req = CreateCalculationRequest(handle=100, expression="")
    with pytest.raises(AutomationError, match="expression"):
        _ = create_calculation(app, req)


@pytest.mark.parametrize("name", ["θ", "λ", "ω", "v₀", "速度"])
def test_calculation_name_preserves_unicode_identifiers(name: str) -> None:
    assert _parse_calculation_name(f"{name} = 2 * [Time]") == name


@pytest.mark.parametrize("expression", ["a = (1 + 2", "a = 1 + 2)", "a = [Force", 'a = "open'])
def test_unbalanced_formula_is_rejected_before_ui_input(expression: str) -> None:
    app = MagicMock(spec=Capstone)
    with pytest.raises(AutomationError, match="unbalanced"):
        _ = create_calculation(app, CreateCalculationRequest(expression=expression))
    app.snapshot.assert_not_called()


@pytest.mark.parametrize("expression", ["a = ", "a = 1 +", "a = [Force] * / 2"])
def test_incomplete_arithmetic_never_opens_the_calculator(expression: str) -> None:
    app = MagicMock(spec=Capstone)
    with pytest.raises(AutomationError, match="expression"):
        _ = create_calculation(app, CreateCalculationRequest(expression=expression))
    app.snapshot.assert_not_called()


@pytest.mark.parametrize(
    "bad_vars",
    [
        {"": "2"},
        {"m=1": "2"},
        {"m": "2=3"},
        {"m": "(1 + 2"},
        {"m": ""},
    ],
)
def test_invalid_variable_bindings_are_rejected_before_ui_input(
    bad_vars: dict[str, str],
) -> None:
    app = MagicMock(spec=Capstone)
    with pytest.raises(AutomationError):
        _ = create_calculation(
            app, CreateCalculationRequest(expression="p = m*v", variables=bad_vars),
        )
    app.snapshot.assert_not_called()


def test_create_calculation_raises_when_calculator_toggle_not_found() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_window,
        controls=[
            Control(
                ref="ref:other", parent=None, name="Hardware Setup",
                control_type="CheckBox",
                automation_id="Palette.ObjNameHardware",
                enabled=True, visible=True,
                bounds=Bounds(left=0, top=0, right=50, bottom=50),
            ),
        ],
        truncated=False,
    ))

    req = CreateCalculationRequest(handle=100, expression="p = [m] * [v]")
    with pytest.raises(AutomationError, match="Calculator"):
        _ = create_calculation(app, req)


@pytest.mark.parametrize(("problem", "error"), [
    ("formula", "formula editor"),
    ("unit", "unit editor"),
    ("toggle", "palette toggle"),
    ("truncated", "snapshot is incomplete"),
])
def test_calculator_refuses_ambiguous_or_incomplete_controls(
    problem: str, error: str,
) -> None:
    bounds = Bounds(left=0, top=0, right=100, bottom=100)
    window = Window(handle=100, title="Capstone", process_id=1, bounds=bounds)
    controls = {
        "toggle": Control(
            ref="toggle", parent=None, name="Calculator", control_type="CheckBox",
            automation_id="Palette.ObjNameCalculator", bounds=bounds,
            enabled=True, visible=True,
        ),
        "formula": Control(
            ref="formula", parent=None, name="Formula", control_type="Edit",
            automation_id="Calculator.FormulaEditor", bounds=bounds,
            enabled=True, visible=True,
        ),
        "unit": Control(
            ref="unit", parent=None, name="Units", control_type="Edit",
            automation_id="Calculator.UnitEditor", bounds=bounds,
            enabled=True, visible=True,
        ),
    }
    candidates = list(controls.values())
    if problem in controls:
        candidates.append(controls[problem].model_copy(update={"ref": "duplicate"}))
    app = MagicMock(spec=Capstone)
    app.control.return_value.iface_toggle.CurrentToggleState = 1
    app.snapshot.return_value = Snapshot(
        window=window, controls=candidates, truncated=problem == "truncated",
    )

    with pytest.raises(AutomationError, match=error):
        _ = create_calculation(app, CreateCalculationRequest(expression="x = 1", unit="V"))

    app.control.return_value.iface_value.SetValue.assert_not_called()
    app.click.assert_not_called()
    app.keys.assert_not_called()


def test_create_calculation_submission_is_not_verified_success() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])

    calc_toggle = Control(
        ref="ref:calc_btn", parent=None, name="Calculator",
        control_type="CheckBox", automation_id="Palette.ObjNameCalculator",
        enabled=True, visible=True,
        bounds=Bounds(left=10, top=100, right=50, bottom=140),
    )
    formula_edit = Control(
        ref="ref:edit_formula", parent=None, name="Calculation Formula",
        control_type="Edit", automation_id="Calculator.FormulaEditor",
        enabled=True, visible=True,
        bounds=Bounds(left=100, top=100, right=300, bottom=130),
    )
    unit_edit = Control(
        ref="ref:edit_unit", parent=None, name="Units",
        control_type="Edit", automation_id="Calculator.UnitEditor",
        enabled=True, visible=True,
        bounds=Bounds(left=310, top=100, right=360, bottom=130),
    )

    step = 0

    def mock_snapshot(*_args: object, **_kwargs: object) -> Snapshot:
        nonlocal step
        step += 1
        controls = [calc_toggle.model_copy(update={"ref": f"ref:calc_btn:{step}"})]
        if step > 1:
            controls.extend([formula_edit, unit_edit])
        return Snapshot(window=mock_window, controls=controls, truncated=False)

    app.snapshot = mock_snapshot
    app.focus_window = MagicMock()
    app.click = MagicMock()
    app.keys = MagicMock()

    mock_toggle_node = MagicMock()
    mock_toggle_node.iface_toggle.ToggleState = 0

    mock_formula_node = MagicMock()
    mock_formula_node.iface_value.SetValue = MagicMock()

    mock_unit_node = MagicMock()
    mock_unit_node.iface_value.SetValue = MagicMock()

    def mock_control(ref: str) -> MagicMock:
        if ref.startswith("ref:calc_btn:"):
            return mock_toggle_node
        if ref == "ref:edit_formula":
            return mock_formula_node
        if ref == "ref:edit_unit":
            return mock_unit_node
        return MagicMock()

    app.control = mock_control

    req = CreateCalculationRequest(
        handle=100,
        expression="KE = 0.5 * [m] * [v]^2",
        unit="J",
    )
    result = create_calculation(app, req)

    assert isinstance(result, CreateCalculationResult)
    assert result.calculation_name == "KE"
    assert result.expression == "KE = 0.5 * [m] * [v]^2"
    assert result.unit == "J"
    assert result.status == "failed"
    assert result.verified is False
    assert "could not be verified" in result.detail

    # Check that calculator toggle was clicked to open and close/restore
    assert app.click.call_count == 2
    app.click.assert_called_with(100, "ref:calc_btn:4", allow_foreground=True)
    mock_formula_node.iface_value.SetValue.assert_called_once_with(
        "KE = 0.5 * [m] * [v]^2",
    )
    mock_unit_node.iface_value.SetValue.assert_called_once_with("J")


def _calc_entry_controls(
    *,
    edit_open: bool = False,
    feedback: str = "Expression empty",
    rows: list[tuple[str, str]] | None = None,
) -> list[Control]:
    base = [
        Control(
            ref="ref:calc_btn", parent=None, name="Calculator", control_type="CheckBox",
            automation_id="Workbook.PageToolPalette.ObjNameCalculator",
            enabled=True, visible=True, bounds=Bounds(left=10, top=600, right=130, bottom=700),
        ),
        Control(
            ref="ref:add_calc", parent=None, name="New", control_type="Button",
            automation_id="Workbook.CalculatorTool.CalcMainToolsFrame.AddCalc",
            enabled=True, visible=True, bounds=Bounds(left=150, top=346, right=302, bottom=388),
        ),
        Control(
            ref="ref:accept_calc", parent=None, name="Accept", control_type="Button",
            automation_id="Workbook.CalculatorTool.CalcMainToolsFrame.AcceptCalc",
            enabled=True, visible=True, bounds=Bounds(left=476, top=346, right=640, bottom=388),
        ),
        Control(
            ref="ref:calc_table", parent=None, name="", control_type="Table",
            automation_id="Workbook.CalculatorTool.CalcContainerFrame.CalcEntryWidget",
            enabled=True, visible=True, bounds=Bounds(left=150, top=394, right=1028, bottom=674),
        ),
        Control(
            ref="ref:calc_fb", parent=None, name=feedback, control_type="Text",
            automation_id="Workbook.CalculatorTool.CalcExpressionFrame.CalcFeedback",
            enabled=True, visible=True, bounds=Bounds(left=152, top=676, right=1026, bottom=702),
        ),
    ]
    if edit_open:
        base.append(
            Control(
                ref="ref:row_edit", parent="ref:calc_table", name="", control_type="Edit",
                automation_id="", enabled=True, visible=True,
                bounds=Bounds(left=184, top=440, right=896, bottom=482),
            ),
        )
    for idx, (formula_text, unit_text) in enumerate(rows or []):
        top = 440 + idx * 44
        base.append(
            Control(
                ref=f"ref:row_f:{idx}", parent="ref:calc_table", name=formula_text,
                control_type="DataItem", automation_id="", enabled=True, visible=True,
                bounds=Bounds(left=180, top=top, right=892, bottom=top + 42),
            ),
        )
        base.append(
            Control(
                ref=f"ref:row_u:{idx}", parent="ref:calc_table", name=unit_text,
                control_type="DataItem", automation_id="", enabled=True, visible=True,
                bounds=Bounds(left=894, top=top, right=1026, bottom=top + 42),
            ),
        )
    return base


def test_create_calculation_calc_entry_widget_valid_and_unit() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1200, bottom=900),
    )
    app.windows = MagicMock(return_value=[mock_window])
    step = 0

    def mock_snapshot(*_args: object, **_kwargs: object) -> Snapshot:
        nonlocal step
        step += 1
        if step == 1:
            ctrls = _calc_entry_controls(edit_open=False, rows=[])
        elif step in (2, 3):
            ctrls = _calc_entry_controls(
                edit_open=True, feedback="Calculation variable awaiting definition.",
            )
        elif step == 4:
            ctrls = _calc_entry_controls(
                edit_open=False, feedback="Expression empty",
                rows=[("\u200ee2e_u\u200e= 2 * 3", "units")],
            )
        else:
            ctrls = _calc_entry_controls(
                edit_open=False, feedback="Expression empty",
                rows=[("\u200ee2e_u\u200e= 2 * 3", "m/s")],
            )
        return Snapshot(window=mock_window, controls=ctrls, truncated=False)

    app.snapshot = mock_snapshot
    app.click = MagicMock()
    toggle_node = MagicMock()
    toggle_node.iface_toggle.ToggleState = 1
    add_node = MagicMock()
    accept_node = MagicMock()
    edit_node = MagicMock()
    unit_node = MagicMock()
    mapping = {
        "ref:calc_btn": toggle_node,
        "ref:add_calc": add_node,
        "ref:accept_calc": accept_node,
        "ref:row_edit": edit_node,
        "ref:row_u:0": unit_node,
    }
    app.control = MagicMock(side_effect=mapping.__getitem__)

    result = create_calculation(
        app, CreateCalculationRequest(handle=100, expression="e2e_u = 2 * 3", unit="m/s"),
    )
    assert result.calculation_name == "e2e_u"
    assert result.status == "valid"
    assert result.verified is True
    assert result.unit == "m/s"
    add_node.iface_invoke.Invoke.assert_called_once()
    edit_node.iface_value.SetValue.assert_called_once_with("e2e_u = 2 * 3")
    accept_node.iface_invoke.Invoke.assert_called_once()
    unit_node.iface_value.SetValue.assert_called_once_with("m/s")


@pytest.mark.parametrize(
    ("feedback", "expected_status"),
    [
        ("Operator missing right argument", "syntax_error"),
        ("Unknown variable 'missing_x'", "unresolved_variable"),
    ],
)
def test_create_calculation_calc_entry_widget_classifies_feedback(
    feedback: str, expected_status: str,
) -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1200, bottom=900),
    )
    app.windows = MagicMock(return_value=[mock_window])
    step = 0

    def mock_snapshot(*_args: object, **_kwargs: object) -> Snapshot:
        nonlocal step
        step += 1
        if step == 1:
            ctrls = _calc_entry_controls()
        elif step in (2, 3):
            ctrls = _calc_entry_controls(edit_open=True)
        else:
            ctrls = _calc_entry_controls(feedback=feedback, rows=[("\u200ebad\u200e= 1 + * 2", "units")])
        return Snapshot(window=mock_window, controls=ctrls, truncated=False)

    app.snapshot = mock_snapshot
    app.click = MagicMock()
    toggle_node = MagicMock()
    toggle_node.iface_toggle.ToggleState = 1
    nodes = {"ref:calc_btn": toggle_node}
    app.control = MagicMock(side_effect=lambda ref: nodes.get(ref, MagicMock()))

    result = create_calculation(
        app, CreateCalculationRequest(handle=100, expression="bad = x + y"),
    )
    assert result.status == expected_status
    assert result.verified is False
    assert feedback in result.detail


def test_create_calculation_registers_variables_before_formula_on_calc_entry_widget() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1200, bottom=900),
    )
    app.windows = MagicMock(return_value=[mock_window])
    committed_rows: list[tuple[str, str]] = []
    submitted: list[str] = []

    toggle_node = MagicMock()
    toggle_node.iface_toggle.ToggleState = 1
    add_node = MagicMock()
    accept_node = MagicMock()
    edit_node = MagicMock()
    edit_open = False

    def on_add() -> None:
        nonlocal edit_open
        edit_open = True

    def on_set_val(value: str) -> None:
        submitted.append(value)

    def on_accept() -> None:
        nonlocal edit_open
        edit_open = False
        lhs, _, rhs = submitted[-1].partition("=")
        committed_rows.append((f"\u200e{lhs.strip()}\u200e= {rhs.strip()}", "units"))

    add_node.iface_invoke.Invoke.side_effect = on_add
    edit_node.iface_value.SetValue.side_effect = on_set_val
    accept_node.iface_invoke.Invoke.side_effect = on_accept

    mapping = {
        "ref:calc_btn": toggle_node,
        "ref:add_calc": add_node,
        "ref:accept_calc": accept_node,
        "ref:row_edit": edit_node,
    }
    app.control = MagicMock(side_effect=mapping.__getitem__)
    app.snapshot = lambda *_args, **_kwargs: Snapshot(
        window=mock_window,
        controls=_calc_entry_controls(
            edit_open=edit_open,
            feedback=(
                "Calculation variable awaiting definition."
                if edit_open
                else "Expression empty"
            ),
            rows=committed_rows,
        ),
        truncated=False,
    )

    result = create_calculation(
        app,
        CreateCalculationRequest(
            handle=100,
            expression="p = m * v",
            variables={"m": "2", "v": "3"},
        ),
    )
    assert submitted == ["m = 2", "v = 3", "p = m * v"]
    assert result.calculation_name == "p"
    assert result.status == "valid"
    assert result.verified is True


def test_create_calculation_detects_awaiting_definition_placeholder_after_accept() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1200, bottom=900),
    )
    app.windows = MagicMock(return_value=[mock_window])
    step = 0

    def mock_snapshot(*_args: object, **_kwargs: object) -> Snapshot:
        nonlocal step
        step += 1
        if step == 1:
            ctrls = _calc_entry_controls(edit_open=False, rows=[])
        elif step in (2, 3):
            ctrls = _calc_entry_controls(
                edit_open=True,
                feedback="Calculation variable awaiting definition.",
            )
        else:
            ctrls = _calc_entry_controls(
                edit_open=False,
                feedback="Calculation variable awaiting definition.",
                rows=[("\u200ep\u200e= m * x", "units"), ("\u200ex\u200e=", "")],
            )
        return Snapshot(window=mock_window, controls=ctrls, truncated=False)

    app.snapshot = mock_snapshot
    toggle_node = MagicMock()
    toggle_node.iface_toggle.ToggleState = 1
    nodes = {"ref:calc_btn": toggle_node}
    app.control = MagicMock(side_effect=lambda ref: nodes.get(ref, MagicMock()))

    result = create_calculation(
        app, CreateCalculationRequest(handle=100, expression="p = m * x"),
    )
    assert result.status == "valid"
    assert result.verified is True
    assert "awaiting definition: x" in result.detail


def test_legacy_editor_rejects_variable_bindings() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    calc_toggle = Control(
        ref="ref:calc_btn", parent=None, name="Calculator",
        control_type="CheckBox", automation_id="Palette.ObjNameCalculator",
        enabled=True, visible=True,
        bounds=Bounds(left=10, top=100, right=50, bottom=140),
    )
    formula_edit = _editor("ref:edit_formula", "Formula")
    app.snapshot = MagicMock(
        return_value=Snapshot(
            window=mock_window,
            controls=[calc_toggle, formula_edit],
            truncated=False,
        ),
    )
    toggle_node = MagicMock()
    toggle_node.iface_toggle.ToggleState = 1
    app.control = MagicMock(return_value=toggle_node)

    with pytest.raises(AutomationError, match="variable bindings"):
        _ = create_calculation(
            app,
            CreateCalculationRequest(
                handle=100,
                expression="p = m * v",
                variables={"m": "2"},
            ),
        )


def test_legacy_editor_verifies_when_committed_row_appears() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    calc_toggle = Control(
        ref="ref:calc_btn", parent=None, name="Calculator",
        control_type="CheckBox", automation_id="Palette.ObjNameCalculator",
        enabled=True, visible=True,
        bounds=Bounds(left=10, top=100, right=50, bottom=140),
    )
    formula_edit = _editor("ref:edit_formula", "Calculation Formula")
    committed_row = Control(
        ref="ref:row0", parent=None, name="\u200ev\u200e= 2 * 3",
        control_type="DataItem", automation_id="",
        enabled=True, visible=True,
        bounds=Bounds(left=100, top=150, right=280, bottom=180),
    )
    step = 0

    def mock_snapshot(*_args: object, **_kwargs: object) -> Snapshot:
        nonlocal step
        step += 1
        controls = [calc_toggle, formula_edit]
        if step >= 2:
            controls.append(committed_row)
        return Snapshot(window=mock_window, controls=controls, truncated=False)

    app.snapshot = mock_snapshot
    app.keys = MagicMock()
    toggle_node = MagicMock()
    toggle_node.iface_toggle.ToggleState = 1
    nodes = {"ref:calc_btn": toggle_node}
    app.control = MagicMock(side_effect=lambda ref: nodes.get(ref, MagicMock()))

    result = create_calculation(app, CreateCalculationRequest(handle=100, expression="v = 2 * 3"))
    assert result.status == "valid"
    assert result.verified is True
