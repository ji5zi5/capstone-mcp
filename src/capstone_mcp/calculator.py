# Copyright 2026 Capstone MCP contributors.
"""High-level formula and variable creation in Capstone Calculator."""

import ast
import contextlib
import re
import sys
from typing import Final, Literal

from capstone_mcp._win32 import COMError, NoPatternInterfaceError
from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.models import Control, Model, Snapshot

CALCULATOR_TOGGLE_SUFFIX: Final = ".ObjNameCalculator"
CALCULATOR_NAME: Final = "Calculator"
CALC_TABLE_SUFFIX: Final = ".CalcEntryWidget"
CALC_ADD_SUFFIX: Final = ".AddCalc"
CALC_ACCEPT_SUFFIX: Final = ".AcceptCalc"
CALC_FEEDBACK_SUFFIX: Final = ".CalcFeedback"
_ROW_ALIGNMENT_TOLERANCE_PX: Final = 6
_AWAITING_VAR_FEEDBACK: Final = "calculation variable awaiting definition."
_READY_FEEDBACKS: Final = frozenset({
    "",
    "expression empty",
    _AWAITING_VAR_FEEDBACK,
})
_UNRESOLVED_KEYWORDS: Final = (
    "undefined",
    "unknown",
    "unresolved",
    "not defined",
    "unrecognized variable",
    "missing variable",
    "no measurement",
)

type CalculationStatus = Literal[
    "valid", "syntax_error", "unresolved_variable", "failed",
]


class CreateCalculationRequest(Model):
    """Specification for a formula to register in Capstone Calculator."""

    expression: str
    unit: str | None = None
    variables: dict[str, str] | None = None
    handle: int = 0
    allow_foreground: bool = True
    keep_open: bool = False


class CreateCalculationResult(Model):
    """Outcome of calculator formula registration."""

    calculation_name: str
    expression: str
    unit: str | None = None
    status: CalculationStatus = "failed"
    detail: str = ""
    verified: bool = False


def _parse_calculation_name(expression: str) -> str:
    """Extract defined variable name from expression (e.g. 'p = m*v' -> 'p')."""
    match = re.match(r"^\s*([\w\s]+?)\s*=(?!=)", expression)
    if match:
        return match.group(1).strip()
    return expression.strip()


def _validate_delimiters(expression: str) -> None:
    """Reject unbalanced grouping without pretending to parse Capstone's language."""
    tokens = re.findall(
        r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\[[^\]]*\]|[()\[\]"']""",
        expression,
    )
    depth = 0
    for fragment in tokens:
        if len(fragment) > 1:
            continue
        if fragment == "(":
            depth += 1
        elif fragment == ")" and depth:
            depth -= 1
        else:
            msg = "Calculator expression has unbalanced parentheses or brackets."
            raise AutomationError(msg)
    if depth:
        msg = "Calculator expression has unbalanced parentheses, brackets, or quotes."
        raise AutomationError(msg)


def _validate_arithmetic(expression: str) -> None:
    """Check numeric operators while preserving native functions and unit syntax."""
    assignment = re.match(r"^\s*[\w\s]+?\s*=(?!=)", expression)
    body = expression[assignment.end():].strip() if assignment else expression
    if not body:
        msg = "Calculator assignment requires a right-hand expression."
        raise AutomationError(msg)
    numeric = re.sub(r"\[[^\]]+\]", "1", body)
    if not re.fullmatch(r"[0-9eE.\s()+*/^\-]+", numeric):
        return
    # Capstone numeric literals can have leading zeroes that Python integers reject.
    numeric = re.sub(r"(?<![\w.])0+(?=\d)", "", numeric)
    try:
        _ = ast.parse(numeric.replace("^", "**"), mode="eval")
    except (SyntaxError, RecursionError) as exc:
        msg = "Invalid arithmetic expression; check operands and operators."
        raise AutomationError(msg) from exc


def _validate_variable_bindings(
    variables: dict[str, str] | None,
) -> list[tuple[str, str]]:
    """Validate optional variable/constant bindings before sending UI input."""
    if not variables:
        return []
    bindings: list[tuple[str, str]] = []
    forbidden_name = set("=[]()+-*/^\r\n'\"")
    forbidden_val = set("=\r\n")
    for raw_name, raw_val in variables.items():
        clean_name = raw_name.strip()
        clean_val = raw_val.strip()
        if (
            not clean_name
            or not clean_val
            or any(ch in forbidden_name for ch in clean_name)
            or any(ch in forbidden_val for ch in clean_val)
        ):
            msg = (
                "Invalid calculator variable bindings; provide non-empty names "
                "and expressions without assignment operators."
            )
            raise AutomationError(msg)
        stmt = f"{clean_name} = {clean_val}"
        _validate_delimiters(stmt)
        _validate_arithmetic(stmt)
        bindings.append((clean_name, stmt))
    return bindings


def _find_calculator_toggle(snapshot: Snapshot) -> Control:
    """Find the Calculator palette toggle button in the active window."""
    if snapshot.truncated:
        msg = "Calculator window snapshot is incomplete; no toggle can be selected."
        raise AutomationError(msg)
    matches = [
        ctrl for ctrl in snapshot.controls
        if ctrl.visible and ctrl.enabled and ctrl.control_type == "CheckBox"
        and (
            ctrl.automation_id.endswith(CALCULATOR_TOGGLE_SUFFIX)
            or ctrl.name.strip() == CALCULATOR_NAME
        )
    ]
    if len(matches) != 1:
        msg = "Expected exactly one enabled Calculator palette toggle."
        raise AutomationError(msg)
    return matches[0]


def _is_calculator_open(app: Capstone, toggle_ctrl: Control) -> bool:
    """Check if the Calculator drawer is currently open."""
    node = app.control(toggle_ctrl.ref)
    with contextlib.suppress(Exception):
        if hasattr(node, "iface_toggle") and node.iface_toggle:
            toggle = node.iface_toggle
            v = getattr(toggle, "ToggleState", None)
            if isinstance(v, int):
                return bool(v == 1)
            v_curr = getattr(toggle, "CurrentToggleState", None)
            if isinstance(v_curr, int):
                return bool(v_curr == 1)
    return False


def _find_editor_controls(
    snapshot: Snapshot,
    *,
    require_unit: bool,
) -> tuple[Control, Control | None]:
    """Find the formula editor and unit editor controls in the calculator drawer."""
    if snapshot.truncated:
        msg = "Calculator window snapshot is incomplete; no editor can be selected."
        raise AutomationError(msg)
    formulas: list[Control] = []
    units: list[Control] = []

    for ctrl in snapshot.controls:
        if not ctrl.visible or not ctrl.enabled or ctrl.control_type != "Edit":
            continue
        aid_lower = ctrl.automation_id.lower()
        name_lower = ctrl.name.lower()
        if (
            "formula" in aid_lower
            or "formula" in name_lower
            or aid_lower.endswith(".calc")
        ):
            formulas.append(ctrl)
        elif "unit" in aid_lower or "unit" in name_lower:
            units.append(ctrl)

    if len(formulas) != 1:
        msg = "Expected exactly one enabled Calculator formula editor."
        raise AutomationError(msg)
    if require_unit and len(units) != 1:
        msg = "Expected exactly one enabled Calculator unit editor."
        raise AutomationError(msg)
    return formulas[0], units[0] if len(units) == 1 else None


def _set_editor_value(app: Capstone, handle: int, control: Control, value: str) -> None:
    node = app.control(control.ref)
    try:
        node.iface_value.SetValue(value)
    except (AttributeError, RuntimeError, NoPatternInterfaceError, COMError):
        app.click(handle, control.ref, allow_foreground=True)
        app.keys(handle, "^a{BACKSPACE}")
        app.type_text(value)


def _strip_bidi(text: str) -> str:
    return text.replace("\u200e", "").replace("\u200f", "").strip()


def _is_inside_bounds(inner: Control, outer: Control) -> bool:
    cx = (inner.bounds.left + inner.bounds.right) // 2
    cy = (inner.bounds.top + inner.bounds.bottom) // 2
    return (
        outer.bounds.left <= cx <= outer.bounds.right
        and outer.bounds.top <= cy <= outer.bounds.bottom
    )


def _find_calc_entry_controls(
    snapshot: Snapshot,
) -> tuple[Control, Control, Control] | None:
    """Locate Capstone 2.13+ CalcEntryWidget Table, AddCalc, and AcceptCalc."""
    if snapshot.truncated:
        msg = "Calculator window snapshot is incomplete; no editor can be selected."
        raise AutomationError(msg)
    tables = [
        c for c in snapshot.controls
        if c.visible and c.enabled and c.control_type == "Table"
        and c.automation_id.endswith(CALC_TABLE_SUFFIX)
    ]
    adds = [
        c for c in snapshot.controls
        if c.visible and c.enabled and c.control_type == "Button"
        and c.automation_id.endswith(CALC_ADD_SUFFIX)
    ]
    accepts = [
        c for c in snapshot.controls
        if c.visible and c.control_type == "Button"
        and c.automation_id.endswith(CALC_ACCEPT_SUFFIX)
    ]
    if not tables and not adds and not accepts:
        return None
    if len(tables) != 1 or len(adds) != 1 or len(accepts) != 1:
        msg = "Expected unique CalcEntryWidget, AddCalc, and AcceptCalc controls."
        raise AutomationError(msg)
    return tables[0], adds[0], accepts[0]


def _activate_calc_button(app: Capstone, handle: int, ctrl: Control) -> None:
    try:
        node = app.control(ctrl.ref)
        invoke = getattr(node, "iface_invoke", None)
        if invoke is not None:
            invoke.Invoke()
            return
    except (
        AutomationError,
        AttributeError,
        RuntimeError,
        NoPatternInterfaceError,
        COMError,
    ):
        pass
    app.click(handle, ctrl.ref, allow_foreground=True)


def _find_table_formula_edit(snapshot: Snapshot, table_ctrl: Control) -> Control:
    edits = [
        c for c in snapshot.controls
        if c.visible
        and c.enabled
        and c.control_type == "Edit"
        and _is_inside_bounds(c, table_ctrl)
    ]
    if len(edits) != 1:
        msg = "Expected exactly one active CalcEntryWidget formula editor."
        raise AutomationError(msg)
    return edits[0]


def _is_committed_formula_item(item_name: str, calc_name: str) -> bool:
    clean = _strip_bidi(item_name)
    lhs, sep, rhs = clean.partition("=")
    return bool(sep and lhs.strip() == calc_name and rhs.strip())


def _empty_placeholder_names(
    controls: list[Control],
    table_ctrl: Control | None,
) -> list[str]:
    names: list[str] = []
    for ctrl in controls:
        if not ctrl.visible or ctrl.control_type != "DataItem":
            continue
        if table_ctrl is not None and not _is_inside_bounds(ctrl, table_ctrl):
            continue
        clean = _strip_bidi(ctrl.name)
        lhs, sep, rhs = clean.partition("=")
        if sep and not rhs.strip() and lhs.strip():
            names.append(lhs.strip())
    return names


def _classify_feedback(feedback_text: str) -> CalculationStatus | None:
    lower = _strip_bidi(feedback_text).lower()
    if lower in _READY_FEEDBACKS:
        return None
    if any(kw in lower for kw in _UNRESOLVED_KEYWORDS):
        return "unresolved_variable"
    return "syntax_error"


def _find_row_unit_item(
    controls: list[Control],
    table_ctrl: Control,
    formula_item: Control,
) -> Control | None:
    candidates = [
        c for c in controls
        if c.visible
        and c.enabled
        and c.control_type == "DataItem"
        and _is_inside_bounds(c, table_ctrl)
        and abs(c.bounds.top - formula_item.bounds.top) <= _ROW_ALIGNMENT_TOLERANCE_PX
        and c.bounds.left >= formula_item.bounds.right - _ROW_ALIGNMENT_TOLERANCE_PX
    ]
    return candidates[0] if len(candidates) == 1 else None


def _apply_calc_entry_unit(
    app: Capstone,
    request: CreateCalculationRequest,
    post_commit: Snapshot,
    table_ctrl: Control,
    formula_item: Control,
) -> tuple[bool, str]:
    unit_text = (request.unit or "").strip()
    unit_item = _find_row_unit_item(post_commit.controls, table_ctrl, formula_item)
    if unit_item is None:
        return False, "Unit column cell not found in CalcEntryWidget row."
    try:
        _set_editor_value(app, request.handle, unit_item, unit_text)
    except (AutomationError, COMError) as exc:
        return False, f"Failed to write unit cell: {exc}"

    after_unit = app.snapshot(request.handle, depth=24, limit=10_000)
    unit_matches = [
        c for c in after_unit.controls
        if c.visible
        and c.control_type == "DataItem"
        and _is_inside_bounds(c, table_ctrl)
        and abs(c.bounds.top - formula_item.bounds.top) <= _ROW_ALIGNMENT_TOLERANCE_PX
        and c.bounds.left >= formula_item.bounds.right - _ROW_ALIGNMENT_TOLERANCE_PX
        and _strip_bidi(c.name) == unit_text
    ]
    if unit_matches:
        return True, f"Unit '{unit_text}' verified."
    return False, f"Submitted unit '{unit_text}' was not reflected in the unit cell."


def _submit_calc_entry(
    app: Capstone,
    request: CreateCalculationRequest,
    snapshot: Snapshot,
    entry_controls: tuple[Control, Control, Control],
) -> CreateCalculationResult:
    raw_expr = request.expression.strip()
    calc_name = _parse_calculation_name(raw_expr)
    table_ctrl, add_btn, _ = entry_controls
    before_count = sum(
        1 for c in snapshot.controls
        if c.visible
        and c.control_type == "DataItem"
        and _is_inside_bounds(c, table_ctrl)
        and _is_committed_formula_item(c.name, calc_name)
    )
    before_placeholders = set(_empty_placeholder_names(snapshot.controls, table_ctrl))
    _activate_calc_button(app, request.handle, add_btn)

    after_add = app.snapshot(request.handle, depth=24, limit=10_000)
    refreshed = _find_calc_entry_controls(after_add)
    if refreshed is None:
        msg = "CalcEntryWidget disappeared after clicking AddCalc."
        raise AutomationError(msg)
    table_ctrl, _, _ = refreshed
    edit_ctrl = _find_table_formula_edit(after_add, table_ctrl)
    _set_editor_value(app, request.handle, edit_ctrl, raw_expr)

    before_accept = app.snapshot(request.handle, depth=24, limit=10_000)
    refreshed_accept = _find_calc_entry_controls(before_accept)
    if refreshed_accept is None or not refreshed_accept[2].enabled:
        msg = "AcceptCalc button is unavailable after entering formula."
        raise AutomationError(msg)
    _activate_calc_button(app, request.handle, refreshed_accept[2])

    post = app.snapshot(request.handle, depth=24, limit=10_000)
    post_controls = _find_calc_entry_controls(post)
    post_table = post_controls[0] if post_controls else table_ctrl
    feedback = next(
        (
            c.name.strip() for c in post.controls
            if c.visible and c.automation_id.endswith(CALC_FEEDBACK_SUFFIX)
        ),
        "",
    )
    feedback_err = _classify_feedback(feedback)
    if feedback_err is not None:
        return CreateCalculationResult(
            calculation_name=calc_name,
            expression=raw_expr,
            unit=request.unit,
            status=feedback_err,
            detail=f"Capstone reported '{feedback}' for calculation '{calc_name}'.",
            verified=False,
        )

    new_placeholders = [
        name for name in _empty_placeholder_names(post.controls, post_table)
        if name not in before_placeholders and name != calc_name
    ]

    committed_rows = [
        c for c in post.controls
        if c.visible
        and c.control_type == "DataItem"
        and _is_inside_bounds(c, post_table)
        and _is_committed_formula_item(c.name, calc_name)
    ]
    if not committed_rows or len(committed_rows) <= before_count:
        if feedback.strip().lower() == _AWAITING_VAR_FEEDBACK and new_placeholders:
            return CreateCalculationResult(
                calculation_name=calc_name,
                expression=raw_expr,
                unit=request.unit,
                status="unresolved_variable",
                detail=(
                    f"Capstone reported '{feedback}' for calculation '{calc_name}' "
                    f"(undefined variables: {', '.join(new_placeholders)})."
                ),
                verified=False,
            )
        return CreateCalculationResult(
            calculation_name=calc_name,
            expression=raw_expr,
            unit=request.unit,
            status="failed",
            detail=(
                f"Calculation '{calc_name}' was submitted, but no committed row "
                "was observed in CalcEntryWidget."
            ),
            verified=False,
        )

    pending_note = (
        f" (variables awaiting definition: {', '.join(new_placeholders)})"
        if feedback.strip().lower() == _AWAITING_VAR_FEEDBACK and new_placeholders
        else ""
    )

    target_row = committed_rows[-1]
    if request.unit:
        unit_ok, unit_detail = _apply_calc_entry_unit(
            app, request, post, post_table, target_row,
        )
        return CreateCalculationResult(
            calculation_name=calc_name,
            expression=raw_expr,
            unit=request.unit,
            status="valid",
            detail=(
                f"Calculation '{calc_name}' committed in CalcEntryWidget. "
                f"{unit_detail}{pending_note}"
            ),
            verified=unit_ok,
        )

    return CreateCalculationResult(
        calculation_name=calc_name,
        expression=raw_expr,
        unit=None,
        status="valid",
        detail=(
            f"Calculation '{calc_name}' committed and verified in CalcEntryWidget."
            f"{pending_note}"
        ),
        verified=True,
    )


def _restore_calculator(
    app: Capstone,
    handle: int,
    *,
    failing: bool,
    snapshot: Snapshot | None = None,
) -> None:
    try:
        fresh = snapshot or app.snapshot(handle, depth=16, limit=10_000)
        toggle = _find_calculator_toggle(fresh)
        app.click(handle, toggle.ref, allow_foreground=True)
    except Exception:
        if not failing:
            raise


def _submit_calc_entry_with_bindings(
    app: Capstone,
    request: CreateCalculationRequest,
    snapshot: Snapshot,
    entry_controls: tuple[Control, Control, Control],
    bindings: list[tuple[str, str]],
) -> CreateCalculationResult:
    raw_expr = request.expression.strip()
    calc_name = _parse_calculation_name(raw_expr)
    cur_snap = snapshot
    cur_entry: tuple[Control, Control, Control] | None = entry_controls
    for var_name, stmt in bindings:
        if cur_entry is None:
            msg = "CalcEntryWidget became unavailable during variable registration."
            raise AutomationError(msg)
        var_req = CreateCalculationRequest(
            expression=stmt,
            handle=request.handle,
            allow_foreground=True,
            keep_open=True,
        )
        var_res = _submit_calc_entry(app, var_req, cur_snap, cur_entry)
        if var_res.status != "valid" or not var_res.verified:
            return CreateCalculationResult(
                calculation_name=calc_name,
                expression=raw_expr,
                unit=request.unit,
                status=var_res.status,
                detail=f"Variable binding '{var_name}' failed: {var_res.detail}",
                verified=False,
            )
        cur_snap = app.snapshot(request.handle, depth=24, limit=10_000)
        cur_entry = _find_calc_entry_controls(cur_snap)
    if cur_entry is None:
        msg = "CalcEntryWidget became unavailable after variable registration."
        raise AutomationError(msg)
    return _submit_calc_entry(app, request, cur_snap, cur_entry)


def _verify_legacy_submission(
    post: Snapshot,
    raw_expr: str,
    calc_name: str,
    unit: str | None,
) -> CreateCalculationResult:
    """Verify legacy FormulaEditor submission if feedback or committed row exists."""
    feedback = next(
        (
            c.name.strip() for c in post.controls
            if c.visible
            and (
                c.automation_id.endswith(CALC_FEEDBACK_SUFFIX)
                or "calcfeedback" in c.automation_id.lower()
            )
        ),
        "",
    )
    feedback_err = _classify_feedback(feedback)
    if feedback_err is not None:
        return CreateCalculationResult(
            calculation_name=calc_name,
            expression=raw_expr,
            unit=unit,
            status=feedback_err,
            detail=f"Capstone reported '{feedback}' for calculation '{calc_name}'.",
            verified=False,
        )
    committed = [
        c for c in post.controls
        if c.visible
        and c.control_type == "DataItem"
        and _is_committed_formula_item(c.name, calc_name)
    ]
    if committed:
        return CreateCalculationResult(
            calculation_name=calc_name,
            expression=raw_expr,
            unit=unit,
            status="valid",
            detail=f"Calculation '{calc_name}' committed and verified.",
            verified=True,
        )
    return CreateCalculationResult(
        calculation_name=calc_name,
        expression=raw_expr,
        unit=unit,
        status="failed",
        detail=(
            f"Calculation '{calc_name}' was submitted, but registration and "
            "syntax validity could not be verified from Capstone. Inspect the "
            "Calculator before using this expression."
        ),
        verified=False,
    )


def _write_unit(app: Capstone, handle: int, unit: str) -> None:
    snapshot = app.snapshot(handle, depth=16, limit=10_000)
    _, unit_control = _find_editor_controls(snapshot, require_unit=True)
    if unit_control is None:
        msg = "Calculator unit editor disappeared after formula entry."
        raise AutomationError(msg)
    _set_editor_value(app, handle, unit_control, unit.strip())


def create_calculation(
    app: Capstone,
    request: CreateCalculationRequest,
) -> CreateCalculationResult:
    """Register a formula and optional unit in Capstone Calculator with auto-cleanup."""
    raw_expr = request.expression.strip()
    if not raw_expr:
        msg = "expression must not be empty."
        raise AutomationError(msg)

    if not request.allow_foreground:
        msg = "Calculator operation requires allow_foreground=true."
        raise AutomationError(msg)

    _validate_delimiters(raw_expr)
    _validate_arithmetic(raw_expr)
    bindings = _validate_variable_bindings(request.variables)

    calc_name = _parse_calculation_name(raw_expr)

    # 1. Inspect window and locate Calculator toggle
    snapshot = app.snapshot(request.handle, depth=24, limit=10_000)
    toggle_ctrl = _find_calculator_toggle(snapshot)
    was_open = _is_calculator_open(app, toggle_ctrl)

    opened_by_tool = False
    if not was_open:
        # Open Calculator panel
        app.click(request.handle, toggle_ctrl.ref, allow_foreground=True)
        opened_by_tool = True

    post_snap: Snapshot | None = None
    try:
        if opened_by_tool:
            snapshot = app.snapshot(request.handle, depth=24, limit=10_000)
        # 2. Locate legacy formula editor or Capstone 2.13+ CalcEntryWidget
        try:
            formula_ctrl, _ = _find_editor_controls(
                snapshot, require_unit=bool(request.unit),
            )
        except AutomationError:
            calc_entry = _find_calc_entry_controls(snapshot)
            if calc_entry is not None:
                return _submit_calc_entry_with_bindings(
                    app, request, snapshot, calc_entry, bindings,
                )
            raise

        if bindings:
            msg = (
                "Legacy formula editor does not support calculator variable "
                "bindings; no input was sent."
            )
            raise AutomationError(msg)

        # 3. Enter formula
        _set_editor_value(app, request.handle, formula_ctrl, raw_expr)

        # 4. Enter unit if specified
        if request.unit:
            _write_unit(app, request.handle, request.unit)

        # Commit formula
        app.keys(request.handle, "{ENTER}")

        # 5. Status check
        post_snap = app.snapshot(request.handle, depth=24, limit=10_000)
        return _verify_legacy_submission(post_snap, raw_expr, calc_name, request.unit)

    finally:
        # 6. Lifecycle restore: close panel if we opened it and keep_open is False
        if opened_by_tool and not request.keep_open:
            _restore_calculator(
                app,
                request.handle,
                failing=sys.exception() is not None,
                snapshot=post_snap,
            )
