# Copyright 2026 Capstone MCP contributors.
"""Tests for IDA-informed graph axis scale to fit tool."""

from unittest.mock import MagicMock, patch

import pytest

from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.graphs import (
    CreateGraphRequest,
    FitGraphRequest,
    GraphAxisScale,
    GraphState,
    create_graph,
    fit_graph,
)
from capstone_mcp.models import Bounds, Control, Point, Snapshot, Window


def test_fit_graph_rejects_unsupported_mode() -> None:
    app = Capstone()
    req = FitGraphRequest(handle=100, mode="invalid_mode")
    with pytest.raises(AutomationError, match="Unsupported mode"):
        _ = fit_graph(app, req)


def test_fit_graph_raises_when_graph_not_found() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=800, bottom=600),
    )
    app.windows = MagicMock(return_value=[mock_window])
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_window,
        controls=[
            Control(
                ref="ref:btn", parent=None, name="Record",
                control_type="Button", automation_id="record_btn", enabled=True,
                visible=True, bounds=Bounds(left=10, top=10, right=50, bottom=30),
            ),
        ],
        truncated=False,
    ))

    req = FitGraphRequest(
        handle=100, mode="scale_to_fit", graph_name="Missing Graph",
        offset=Point(x=20, y=20),
    )
    with pytest.raises(AutomationError, match="No Graph display found"):
        _ = fit_graph(app, req)


def test_fit_graph_scale_to_fit_success() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])

    graph_control = Control(
        ref="ref:graph1", parent=None, name="Graph 1",
        control_type="Custom", automation_id="graph_display_0", enabled=True,
        visible=True, bounds=Bounds(left=100, top=100, right=800, bottom=600),
    )

    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_window,
        controls=[graph_control],
        truncated=False,
    ))

    clicked_coords: list[tuple[int, int]] = []

    def mock_click_point(_handle: int, x: int, y: int, **_kwargs: object) -> None:
        clicked_coords.append((x, y))

    app.click_point = mock_click_point

    req = FitGraphRequest(handle=100, mode="scale_to_fit", graph_name="Graph 1", offset=Point(x=20, y=20))
    res = fit_graph(app, req)

    assert res.mode == "scale_to_fit"
    assert res.target_ref == "ref:graph1"
    assert res.clicked_point == (120, 120)
    assert clicked_coords == [(120, 120)]
    assert res.verified is False


def test_missing_observed_offset_never_clicks_default_coordinates() -> None:
    app = MagicMock()
    with pytest.raises(AutomationError, match="observed toolbar offset"):
        fit_graph(app, FitGraphRequest(handle=100))
    app.snapshot.assert_not_called()
    app.click_point.assert_not_called()


def test_fit_graph_with_custom_offsets() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])

    graph_control = Control(
        ref="ref:graph1", parent=None, name="Graph Display",
        control_type="Pane", automation_id="graph_pane", enabled=True,
        visible=True, bounds=Bounds(left=200, top=150, right=700, bottom=550),
    )

    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_window,
        controls=[graph_control],
        truncated=False,
    ))

    clicked_coords: list[tuple[int, int]] = []

    def mock_click_point(_handle: int, x: int, y: int, **_kwargs: object) -> None:
        clicked_coords.append((x, y))

    app.click_point = mock_click_point

    req = FitGraphRequest(
        handle=100,
        mode="scale_to_fit",
        graph_name="Graph Display",
        offset=Point(x=28, y=24),
    )
    res = fit_graph(app, req)

    assert res.clicked_point == (228, 174)
    assert clicked_coords == [(228, 174)]
    assert res.verified is False


def test_fit_graph_auto_locate_scale_button_with_readback_verification() -> None:
    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])
    graph_ctrl = Control(
        ref="ref:graph1", parent=None, name="Graph 1",
        control_type="Pane", automation_id="graph1", enabled=True,
        visible=True, bounds=Bounds(left=100, top=100, right=700, bottom=500),
    )
    scale_btn = Control(
        ref="ref:scale_btn", parent="ref:graph1", name="Scale to Fit",
        control_type="Button", automation_id="PropAutoScale", enabled=True,
        visible=True, bounds=Bounds(left=110, top=105, right=130, bottom=125),
    )
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_window, controls=[graph_ctrl, scale_btn], truncated=False,
    ))
    app.click = MagicMock()
    axis_x = GraphAxisScale(axis_role="x", min_value=0.0, max_value=10.0)
    axis_y = GraphAxisScale(axis_role="y", min_value=-2.0, max_value=8.0)

    with patch(
        "capstone_mcp.graphs.manager.read_graph",
        return_value=GraphState(
            fit_enabled=False, selected_types=[], series=[], axes=[axis_x, axis_y],
        ),
    ):
        res = fit_graph(
            app,
            FitGraphRequest(
                handle=100,
                mode="scale_to_fit",
                toolbar_label="Scale to Fit",
                verify_axes=True,
            ),
        )

    assert res.verified is True
    assert res.clicked_point == (120, 115)
    assert len(res.axes) == 2
    app.click.assert_called_once_with(100, "ref:scale_btn", allow_foreground=True)


def test_fit_graph_manual_bounds_validation_and_uia_verification() -> None:
    with pytest.raises(ValueError, match="both x_min and x_max"):
        _ = FitGraphRequest(handle=100, mode="manual_bounds", x_min=0.0)
    with pytest.raises(ValueError, match="strictly less than"):
        _ = FitGraphRequest(handle=100, mode="manual_bounds", x_min=5.0, x_max=5.0)

    app = Capstone()
    mock_window = Window(
        handle=100, title="Capstone", process_id=1,
        bounds=Bounds(left=0, top=0, right=1000, bottom=800),
    )
    app.windows = MagicMock(return_value=[mock_window])
    graph_ctrl = Control(
        ref="ref:graph1", parent=None, name="Graph 1",
        control_type="Pane", automation_id="graph1", enabled=True,
        visible=True, bounds=Bounds(left=100, top=100, right=700, bottom=500),
    )
    xmin_edit = Control(
        ref="ref:xmin", parent="ref:graph1", name="X Axis Minimum",
        control_type="Edit", automation_id="xMinEdit", enabled=True,
        visible=True, bounds=Bounds(left=120, top=200, right=180, bottom=220),
    )
    xmax_edit = Control(
        ref="ref:xmax", parent="ref:graph1", name="X Axis Maximum",
        control_type="Edit", automation_id="xMaxEdit", enabled=True,
        visible=True, bounds=Bounds(left=200, top=200, right=260, bottom=220),
    )
    app.snapshot = MagicMock(return_value=Snapshot(
        window=mock_window, controls=[graph_ctrl, xmin_edit, xmax_edit], truncated=False,
    ))
    app.set_value = MagicMock()
    app.keys = MagicMock()

    with patch(
        "capstone_mcp.graphs.manager.read_graph",
        return_value=GraphState(
            fit_enabled=False,
            selected_types=[],
            series=[],
            axes=[GraphAxisScale(axis_role="x", min_value=1.0, max_value=9.0)],
        ),
    ):
        res = fit_graph(
            app,
            FitGraphRequest(
                handle=100,
                mode="manual_bounds",
                x_min=1.0,
                x_max=9.0,
                verify_axes=True,
            ),
        )

    assert res.verified is True
    assert res.requested_bounds == {"x_min": 1.0, "x_max": 9.0}
    app.set_value.assert_any_call("ref:xmin", "1.0")
    app.set_value.assert_any_call("ref:xmax", "9.0")


def test_create_graph_verifies_newly_inserted_graph_container() -> None:
    app = Capstone()
    bounds = Bounds(left=0, top=0, right=800, bottom=600)
    win = Window(handle=1, title="Capstone", process_id=1, bounds=bounds)
    palette = Control(
        ref="ref:pal", parent=None, name="Graph", control_type="Text",
        automation_id="pal", enabled=True, visible=True, bounds=bounds,
    )
    new_graph = Control(
        ref="ref:g2", parent=None, name="Graph 2", control_type="Pane",
        automation_id="graph2", enabled=True, visible=True, bounds=bounds,
    )
    app.snapshot = MagicMock(side_effect=[
        Snapshot(window=win, controls=[palette], truncated=False),
        Snapshot(window=win, controls=[palette, new_graph], truncated=False),
    ])
    app.click = MagicMock()

    res = create_graph(app, CreateGraphRequest(handle=1))
    assert res.verified is True
    assert res.graph_name == "Graph 2"
    assert res.target_ref == "ref:g2"
