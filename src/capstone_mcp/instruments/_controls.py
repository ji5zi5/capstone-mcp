# Copyright 2026 Capstone MCP contributors.
"""Observed selection contracts for native instrument controls."""

from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.models import Control


def _observed_option_labels(node: object) -> list[str]:
    """Read option strings from pywinauto Win32 (item_texts) or UIA (texts)."""
    for method_name in ("item_texts", "texts"):
        getter = getattr(node, method_name, None)
        if not callable(getter):
            continue
        try:
            raw = getter()
        except (AttributeError, RuntimeError):
            continue
        if isinstance(raw, list):
            return [label for label in raw if isinstance(label, str) and label.strip()]
    msg = "Control does not expose selectable options; selection is unsupported."
    raise AutomationError(msg)


def _match_option_label(labels: list[str], requested: str) -> str:
    key = requested.replace("_", " ").strip().casefold()
    exact = [
        label
        for label in labels
        if label.replace("_", " ").strip().casefold() == key
    ]
    if len(exact) == 1:
        return exact[0]
    token_matches = [
        label
        for label in labels
        if key and key in label.replace("_", " ").strip().casefold().split()
    ]
    if len(token_matches) == 1:
        return token_matches[0]
    msg = f"No unique observed option matches {requested!r}; no text was injected."
    raise AutomationError(msg)


def _select_child_listitem(node: object, matched: str) -> bool:
    children_fn = getattr(node, "children", None)
    if not callable(children_fn):
        return False
    try:
        children = children_fn()
    except (AttributeError, RuntimeError):
        return False
    if not isinstance(children, list):
        return False
    for child in children:
        win_text = getattr(child, "window_text", lambda: "")()
        if win_text == matched:
            sel = getattr(child, "iface_selection_item", None)
            if sel is not None:
                sel.Select()
                return True
    return False


def select_observed_option(app: Capstone, ctrl: Control, requested: str) -> None:
    """Select an existing displayed option instead of typing protocol enum names."""
    node = app.control(ctrl.ref)
    labels = _observed_option_labels(node)
    matched = _match_option_label(labels, requested)
    try:
        getattr(node, "select")(matched)  # noqa: B009
    except (AttributeError, IndexError, RuntimeError) as exc:
        if _select_child_listitem(node, matched):
            return
        msg = f"Failed to select option {matched!r} on control: {exc}"
        raise AutomationError(msg) from exc


def selected_text(app: Capstone, ctrl: Control) -> str:
    """Read an actual selected option, never the selector's accessible label."""
    node = app.control(ctrl.ref)
    try:
        value = getattr(node, "selected_text")()  # noqa: B009
    except (AttributeError, RuntimeError) as exc:
        msg = "Selected option is not observable."
        raise AutomationError(msg) from exc
    if not isinstance(value, str):
        msg = "Selected option is not observable."
        raise AutomationError(msg)
    return value.strip()
