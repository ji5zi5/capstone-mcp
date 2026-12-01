# Copyright 2026 Capstone MCP contributors.
"""Workbook page creation and multi-display layout templates in Capstone."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Final

from capstone_mcp._win32 import NoPatternInterfaceError
from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.displays.harness import click_control, set_control_value
from capstone_mcp.displays.models import (
    ADD_PAGE_SUFFIX,
    LAYOUT_AREAS,
    LAYOUT_KEYWORDS,
    AddPageRequest,
    AddPageResult,
    PageLayoutTemplate,
    SetPageLayoutRequest,
    SetPageLayoutResult,
)

if TYPE_CHECKING:
    from capstone_mcp.models import Control, Snapshot

TAB_INLINE_EDIT_TOLERANCE_PX: Final = 30


def _find_add_page_button(controls: list[Control]) -> Control:
    """Find the Add Page / New Page button in the active window."""
    for ctrl in controls:
        if not ctrl.visible:
            continue
        cname = ctrl.name.strip()
        aid = ctrl.automation_id
        if aid.endswith((ADD_PAGE_SUFFIX, ".NewPageButton")):
            return ctrl
        if ctrl.control_type in ("Button", "TabItem") and (
            cname.casefold() in ("add page", "new page")
        ):
            return ctrl
    msg = "Add Page button not found in workbook."
    raise AutomationError(msg)


def _find_tab_by_index_or_id(
    controls: list[Control],
    original: Control,
    page_index: int | None,
) -> Control | None:
    tabs = [c for c in controls if c.visible and c.control_type == "TabItem"]
    if original.automation_id:
        match = next(
            (c for c in tabs if c.automation_id == original.automation_id),
            None,
        )
        if match is not None:
            return match
    if page_index is not None and 0 <= page_index < len(tabs):
        return tabs[page_index]
    return next((c for c in tabs if c.name == original.name), None)


def _rename_page_tab(
    app: Capstone,
    handle: int,
    tab_ctrl: Control,
    title: str,
    *,
    page_index: int | None = None,
) -> Snapshot | None:
    """Rename a page tab via ValuePattern, verifying change before skipping fallback."""
    node = app.control(tab_ctrl.ref)
    value_tried = False
    with contextlib.suppress(AttributeError, RuntimeError, NoPatternInterfaceError):
        node.iface_value.SetValue(title)
        value_tried = True

    if value_tried:
        check = app.snapshot(handle, depth=16, limit=10_000)
        if not check.truncated and any(
            c.visible and c.control_type == "TabItem" and c.name == title
            for c in check.controls
        ):
            return check
        refreshed = _find_tab_by_index_or_id(check.controls, tab_ctrl, page_index)
        if refreshed is None:
            return check
        tab_ctrl = refreshed

    # Fallback inline rename: double-click tab, prefer inline Edit if one appears.
    click_control(app, handle, tab_ctrl, double=True, allow_foreground=True)
    after_dbl = app.snapshot(handle, depth=16, limit=10_000)
    inline_edit = next(
        (
            c for c in after_dbl.controls
            if c.visible
            and c.enabled
            and c.control_type == "Edit"
            and abs(c.bounds.top - tab_ctrl.bounds.top) <= TAB_INLINE_EDIT_TOLERANCE_PX
        ),
        None,
    )
    if inline_edit is not None:
        set_control_value(app, handle, inline_edit, title)
        if hasattr(app, "keys"):
            _ = app.keys(handle, "{ENTER}", allow_foreground=True)
        return None

    if hasattr(app, "keys"):
        _ = app.keys(handle, "{F2}", allow_foreground=True)
        _ = app.keys(handle, "^a", allow_foreground=True)
        _ = app.type_text(title)
        _ = app.keys(handle, "{ENTER}", allow_foreground=True)
    return None


def add_page(
    app: Capstone,
    request: AddPageRequest | None = None,
) -> AddPageResult:
    """Create a new workbook page tab and set its title."""
    if request is None:
        request = AddPageRequest()

    clean_title = request.title.strip()
    if not clean_title or any(c in clean_title for c in "\r\n"):
        msg = "title must not be empty."
        raise AutomationError(msg)

    if not request.allow_foreground:
        msg = "Adding a workbook page requires allow_foreground=true."
        raise AutomationError(msg)

    snapshot = app.snapshot(request.handle, depth=16, limit=10_000)
    existing_tabs = [
        c for c in snapshot.controls if c.visible and c.control_type == "TabItem"
    ]
    page_index = len(existing_tabs)

    add_btn = _find_add_page_button(snapshot.controls)
    click_control(app, request.handle, add_btn, allow_foreground=True)

    # Rename new tab if specific title was requested
    post_snap = app.snapshot(request.handle, depth=16, limit=10_000)
    new_tabs = [
        c for c in post_snap.controls if c.visible and c.control_type == "TabItem"
    ]
    old_names = {c.name for c in existing_tabs}
    candidates = [c for c in new_tabs if c.name not in old_names]
    if len(new_tabs) != len(existing_tabs) + 1 or len(candidates) != 1:
        msg = (
            "New workbook page was not uniquely observed; no existing tab was renamed."
        )
        raise AutomationError(msg)
    verification = _rename_page_tab(
        app, request.handle, candidates[0], clean_title, page_index=page_index,
    )
    if verification is None:
        verification = app.snapshot(request.handle, depth=16, limit=10_000)
    verified = not verification.truncated and any(
        c.visible and c.control_type == "TabItem" and c.name == clean_title
        for c in verification.controls
    )

    detail = f"Workbook page '{clean_title}' added at index {page_index}."
    return AddPageResult(
        page_index=page_index,
        title=clean_title,
        verified=verified,
        detail=detail,
    )


def _switch_to_page(
    app: Capstone,
    handle: int,
    controls: list[Control],
    page_name: str,
) -> None:
    """Switch active page tab to page_name."""
    target_tab: Control | None = None
    p_lower = page_name.strip().lower()
    for ctrl in controls:
        if (
            ctrl.visible
            and ctrl.control_type == "TabItem"
            and ctrl.name.strip().lower() == p_lower
        ):
            target_tab = ctrl
            break

    if target_tab is None:
        msg = f"Workbook page '{page_name}' not found."
        raise AutomationError(msg)

    node = app.control(target_tab.ref)
    if hasattr(node, "iface_selection_item") and node.iface_selection_item:
        with contextlib.suppress(AttributeError, RuntimeError):
            node.iface_selection_item.Select()
            return
    click_control(app, handle, target_tab, allow_foreground=True)


def _find_layout_template_control(
    controls: list[Control],
    layout: PageLayoutTemplate,
) -> Control:
    """Find layout template button corresponding to requested template."""
    keywords = LAYOUT_KEYWORDS.get(layout, ())
    for ctrl in controls:
        if not ctrl.visible:
            continue
        cname = ctrl.name.strip().lower()
        aid = ctrl.automation_id.lower()
        for kw in keywords:
            if kw in ("grid", "template3"):
                continue
            if cname == kw or aid.rsplit(".", 1)[-1] == kw:
                return ctrl

    msg = f"Layout template control for '{layout}' not found on active page."
    raise AutomationError(msg)


def _as_strict_int(val: object) -> int | None:
    if isinstance(val, bool):
        return 1 if val else 0
    if type(val) is int:
        return val
    return None


def _is_layout_control_active(app: Capstone, ctrl: Control) -> bool:
    """Return True only when UIA reports checked/selected state for ctrl."""
    with contextlib.suppress(
        AutomationError, AttributeError, RuntimeError, NoPatternInterfaceError,
    ):
        node = app.control(ctrl.ref)
        toggle = getattr(node, "iface_toggle", None)
        if toggle is not None:
            for attr in ("ToggleState", "CurrentToggleState"):
                if _as_strict_int(getattr(toggle, attr, None)) == 1:
                    return True
        sel = getattr(node, "iface_selection_item", None)
        if sel is not None:
            for attr in ("IsSelected", "CurrentIsSelected"):
                if _as_strict_int(getattr(sel, attr, None)) == 1:
                    return True
    return False


def _has_new_layout_indicator(
    before_controls: list[Control],
    after_controls: list[Control],
    layout: PageLayoutTemplate,
) -> bool:
    """Check whether post-click controls show newly added layout status text."""
    keywords = tuple(
        kw for kw in LAYOUT_KEYWORDS.get(layout, ())
        if kw not in ("grid", "template3")
    )
    status_types = ("Text", "Custom", "Group")
    before_texts = {
        " ".join(c.name.split()).casefold()
        for c in before_controls
        if c.visible and c.control_type in status_types and c.name.strip()
    }
    for ctrl in after_controls:
        if not ctrl.visible or ctrl.control_type not in status_types:
            continue
        norm = " ".join(ctrl.name.split()).casefold()
        if norm and norm not in before_texts and any(kw in norm for kw in keywords):
            return True
    return False


def set_page_layout(
    app: Capstone,
    request: SetPageLayoutRequest,
) -> SetPageLayoutResult:
    """Apply a 1 to 4 split grid layout template to active or named workbook page."""
    if not request.allow_foreground:
        msg = "Setting page layout requires allow_foreground=true."
        raise AutomationError(msg)

    if request.layout not in LAYOUT_AREAS:
        supported = list(LAYOUT_AREAS.keys())
        msg = f"Unsupported layout '{request.layout}'. Supported layouts: {supported}"
        raise AutomationError(msg)

    snapshot = app.snapshot(request.handle, depth=16, limit=10_000)

    if request.page_name is not None:
        _switch_to_page(app, request.handle, snapshot.controls, request.page_name)
        snapshot = app.snapshot(request.handle, depth=16, limit=10_000)

    template_ctrl = _find_layout_template_control(snapshot.controls, request.layout)
    click_control(app, request.handle, template_ctrl, allow_foreground=True)

    post_snap = app.snapshot(request.handle, depth=16, limit=10_000)
    verified = False
    if not post_snap.truncated:
        with contextlib.suppress(AutomationError):
            post_ctrl = _find_layout_template_control(
                post_snap.controls, request.layout,
            )
            verified = _is_layout_control_active(app, post_ctrl)
        if not verified:
            verified = _has_new_layout_indicator(
                snapshot.controls, post_snap.controls, request.layout,
            )

    areas_count = LAYOUT_AREAS[request.layout]
    detail = (
        f"Page layout '{request.layout}' applied and verified ({areas_count} areas)."
        if verified
        else (
            f"Page layout '{request.layout}' requested ({areas_count} areas); "
            "resulting layout is unverified."
        )
    )

    return SetPageLayoutResult(
        layout=request.layout,
        page_name=request.page_name,
        areas_created=areas_count,
        verified=verified,
        detail=detail,
    )
