# Copyright 2026 Capstone MCP contributors.
"""Tests for workbook page creation and layout template tools."""

from unittest.mock import MagicMock

import pytest

from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.displays import (
    AddPageRequest,
    AddPageResult,
    DisplayAction,
    DisplayRequest,
    DisplayResult,
    SetPageLayoutRequest,
    SetPageLayoutResult,
    manage_display,
)
from capstone_mcp.models import Bounds, Control, Snapshot, Window


def _make_window() -> Window:
    return Window(
        handle=100,
        title="Capstone",
        process_id=1,
        bounds=Bounds(left=0, top=0, right=1200, bottom=900),
    )


# --- Tests for add_page ---


def test_add_page_rejects_empty_title() -> None:
    app = Capstone()
    req = AddPageRequest(handle=100, title="")
    with pytest.raises(AutomationError, match="title must not be empty"):
        _ = manage_display(
            app,
            DisplayRequest(action=DisplayAction.ADD_PAGE, add_page=req),
        )


def test_add_page_requires_foreground() -> None:
    app = Capstone()
    req = AddPageRequest(handle=100, title="Page 2", allow_foreground=False)
    with pytest.raises(AutomationError, match="allow_foreground"):
        _ = manage_display(
            app,
            DisplayRequest(action=DisplayAction.ADD_PAGE, add_page=req),
        )


def test_add_page_raises_when_add_button_not_found() -> None:
    app = Capstone()
    mock_win = _make_window()
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_win,
        controls=[],
        truncated=False,
    ))

    req = AddPageRequest(handle=100, title="Page 2")
    with pytest.raises(AutomationError, match="Add Page button not found"):
        _ = manage_display(
            app,
            DisplayRequest(action=DisplayAction.ADD_PAGE, add_page=req),
        )


def test_add_page_success() -> None:
    app = Capstone()
    mock_win = _make_window()

    tab1 = Control(
        ref="ref:tab1", parent=None, name="Page 1",
        control_type="TabItem", automation_id="page_tab_1",
        enabled=True, visible=True,
        bounds=Bounds(left=10, top=10, right=80, bottom=35),
    )
    add_btn = Control(
        ref="ref:add_btn", parent=None, name="Add Page",
        control_type="Button", automation_id="Workbook.AddPageButton",
        enabled=True, visible=True,
        bounds=Bounds(left=85, top=10, right=110, bottom=35),
    )
    tab2 = Control(
        ref="ref:tab2", parent=None, name="New Page",
        control_type="TabItem", automation_id="page_tab_2",
        enabled=True, visible=True,
        bounds=Bounds(left=85, top=10, right=155, bottom=35),
    )

    step = 0

    def mock_snapshot(*_args: object, **_kwargs: object) -> Snapshot:
        nonlocal step
        step += 1
        if step == 1:
            return Snapshot(
                window=mock_win,
                controls=[tab1, add_btn],
                truncated=False,
            )
        return Snapshot(
            window=mock_win,
            controls=[tab1, tab2.model_copy(update={"name": "Experiment Results"})
                      if step > 2 else tab2, add_btn],
            truncated=False,
        )

    app.snapshot = mock_snapshot
    app.click = MagicMock()
    app.keys = MagicMock()

    tab2_node = MagicMock()
    app.control = MagicMock(return_value=tab2_node)

    req = AddPageRequest(handle=100, title="Experiment Results")
    display_res = manage_display(
        app,
        DisplayRequest(action=DisplayAction.ADD_PAGE, add_page=req),
    )

    assert isinstance(display_res, DisplayResult)
    assert isinstance(display_res.add_page, AddPageResult)
    result = display_res.add_page
    assert result.page_index == 1
    assert result.title == "Experiment Results"
    assert result.verified is True
    app.click.assert_called_once_with(100, "ref:add_btn", allow_foreground=True)
    tab2_node.iface_value.SetValue.assert_called_once_with("Experiment Results")


def test_add_page_falls_back_when_qt_tab_ignores_set_value() -> None:
    app = Capstone()
    mock_win = _make_window()

    tab1 = Control(
        ref="ref:tab1", parent=None, name="Page #1",
        control_type="TabItem", automation_id="",
        enabled=True, visible=True,
        bounds=Bounds(left=10, top=10, right=80, bottom=35),
    )
    add_btn = Control(
        ref="ref:add_btn", parent=None, name="Add Page",
        control_type="Button", automation_id="",
        enabled=True, visible=True,
        bounds=Bounds(left=85, top=10, right=110, bottom=35),
    )
    tab2 = Control(
        ref="ref:tab2", parent=None, name="Page #2",
        control_type="TabItem", automation_id="",
        enabled=True, visible=True,
        bounds=Bounds(left=85, top=10, right=155, bottom=35),
    )
    inline_edit = Control(
        ref="ref:tab_edit", parent=None, name="",
        control_type="Edit", automation_id="",
        enabled=True, visible=True,
        bounds=Bounds(left=86, top=12, right=154, bottom=34),
    )

    step = 0

    def mock_snapshot(*_args: object, **_kwargs: object) -> Snapshot:
        nonlocal step
        step += 1
        if step == 1:
            return Snapshot(window=mock_win, controls=[tab1, add_btn], truncated=False)
        if step in (2, 3):
            return Snapshot(window=mock_win, controls=[tab1, tab2, add_btn], truncated=False)
        if step == 4:
            return Snapshot(
                window=mock_win,
                controls=[tab1, tab2, inline_edit, add_btn],
                truncated=False,
            )
        return Snapshot(
            window=mock_win,
            controls=[tab1, tab2.model_copy(update={"name": "Custom Page"}), add_btn],
            truncated=False,
        )

    app.snapshot = mock_snapshot
    app.click = MagicMock()
    app.keys = MagicMock()
    tab_node = MagicMock()
    edit_node = MagicMock()
    app.control = MagicMock(
        side_effect=lambda ref: edit_node if ref == "ref:tab_edit" else tab_node,
    )

    display_res = manage_display(
        app,
        DisplayRequest(
            action=DisplayAction.ADD_PAGE,
            add_page=AddPageRequest(handle=100, title="Custom Page"),
        ),
    )
    assert isinstance(display_res.add_page, AddPageResult)
    assert display_res.add_page.verified is True
    assert app.click.call_count == 2
    app.click.assert_called_with(100, "ref:tab2", double=True, allow_foreground=True)
    edit_node.iface_value.SetValue.assert_called_once_with("Custom Page")
    app.keys.assert_called_once_with(100, "{ENTER}", allow_foreground=True)


# --- Tests for set_page_layout ---


def test_set_page_layout_requires_foreground() -> None:
    app = Capstone()
    req = SetPageLayoutRequest(
        handle=100,
        layout="two_vertical",
        allow_foreground=False,
    )
    with pytest.raises(AutomationError, match="allow_foreground"):
        _ = manage_display(
            app,
            DisplayRequest(
                action=DisplayAction.SET_PAGE_LAYOUT,
                set_page_layout=req,
            ),
        )


def test_set_page_layout_raises_when_page_not_found() -> None:
    app = Capstone()
    mock_win = _make_window()
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_win,
        controls=[
            Control(
                ref="ref:tab1", parent=None, name="Page 1",
                control_type="TabItem", automation_id="tab_1",
                enabled=True, visible=True,
                bounds=Bounds(left=0, top=0, right=50, bottom=30),
            ),
        ],
        truncated=False,
    ))

    req = SetPageLayoutRequest(
        handle=100,
        layout="two_vertical",
        page_name="Nonexistent Page",
    )
    with pytest.raises(AutomationError, match="Workbook page 'Nonexistent Page'"):
        _ = manage_display(
            app,
            DisplayRequest(
                action=DisplayAction.SET_PAGE_LAYOUT,
                set_page_layout=req,
            ),
        )


def test_set_page_layout_raises_when_template_not_found() -> None:
    app = Capstone()
    mock_win = _make_window()
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_win,
        controls=[],
        truncated=False,
    ))

    req = SetPageLayoutRequest(handle=100, layout="four_grid")
    with pytest.raises(AutomationError, match="Layout template control"):
        _ = manage_display(
            app,
            DisplayRequest(
                action=DisplayAction.SET_PAGE_LAYOUT,
                set_page_layout=req,
            ),
        )


def test_set_page_layout_two_vertical_success() -> None:
    app = Capstone()
    mock_win = _make_window()

    template_btn = Control(
        ref="ref:tpl_2v", parent=None, name="Two Vertical Displays",
        control_type="Button", automation_id="TemplateTwoVertical",
        enabled=True, visible=True,
        bounds=Bounds(left=100, top=100, right=200, bottom=180),
    )
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_win,
        controls=[template_btn],
        truncated=False,
    ))
    app.click = MagicMock()

    req = SetPageLayoutRequest(handle=100, layout="two_vertical")
    display_res = manage_display(
        app,
        DisplayRequest(
            action=DisplayAction.SET_PAGE_LAYOUT,
            set_page_layout=req,
        ),
    )

    assert isinstance(display_res, DisplayResult)
    assert isinstance(display_res.set_page_layout, SetPageLayoutResult)
    result = display_res.set_page_layout
    assert result.layout == "two_vertical"
    assert result.areas_created == 2
    assert result.verified is False
    app.click.assert_called_once_with(100, "ref:tpl_2v", allow_foreground=True)


def test_set_page_layout_four_grid_with_page_selection_success() -> None:
    app = Capstone()
    mock_win = _make_window()

    page2_tab = Control(
        ref="ref:page2", parent=None, name="Analysis",
        control_type="TabItem", automation_id="page_analysis",
        enabled=True, visible=True,
        bounds=Bounds(left=100, top=10, right=180, bottom=35),
    )
    grid4_btn = Control(
        ref="ref:grid4", parent=None, name="4 Displays Grid",
        control_type="Button", automation_id="TemplateFourDisplays",
        enabled=True, visible=True,
        bounds=Bounds(left=200, top=100, right=300, bottom=180),
    )

    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_win,
        controls=[page2_tab, grid4_btn],
        truncated=False,
    ))
    app.click = MagicMock()

    page2_node = MagicMock()
    app.control = MagicMock(return_value=page2_node)

    req = SetPageLayoutRequest(
        handle=100,
        layout="four_grid",
        page_name="Analysis",
    )
    display_res = manage_display(
        app,
        DisplayRequest(
            action=DisplayAction.SET_PAGE_LAYOUT,
            set_page_layout=req,
        ),
    )

    assert isinstance(display_res, DisplayResult)
    assert isinstance(display_res.set_page_layout, SetPageLayoutResult)
    result = display_res.set_page_layout
    assert result.layout == "four_grid"
    assert result.areas_created == 4
    assert result.page_name == "Analysis"
    assert result.verified is False
    page2_node.iface_selection_item.Select.assert_called_once()
    app.click.assert_called_once_with(100, "ref:grid4", allow_foreground=True)


def test_set_page_layout_verifies_when_template_becomes_checked() -> None:
    app = Capstone()
    mock_win = _make_window()

    template_btn = Control(
        ref="ref:tpl_2v", parent=None, name="Two Vertical Displays",
        control_type="Button", automation_id="TemplateTwoVertical",
        enabled=True, visible=True,
        bounds=Bounds(left=100, top=100, right=200, bottom=180),
    )
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_win,
        controls=[template_btn],
        truncated=False,
    ))
    toggle_node = MagicMock()
    toggle_node.iface_toggle.ToggleState = 0
    app.control = MagicMock(return_value=toggle_node)

    def _on_click(*_args: object, **_kwargs: object) -> None:
        toggle_node.iface_toggle.ToggleState = 1

    app.click = MagicMock(side_effect=_on_click)

    display_res = manage_display(
        app,
        DisplayRequest(
            action=DisplayAction.SET_PAGE_LAYOUT,
            set_page_layout=SetPageLayoutRequest(handle=100, layout="two_vertical"),
        ),
    )
    assert isinstance(display_res.set_page_layout, SetPageLayoutResult)
    assert display_res.set_page_layout.verified is True
    assert "verified" in display_res.set_page_layout.detail
