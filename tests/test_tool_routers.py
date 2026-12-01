# Copyright 2026 Capstone MCP contributors.
"""Integration tests verifying domain tool routers and FastMCP registration."""

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, ImageContent

from capstone_mcp.automation_models import NativeRequest
from capstone_mcp.displays import (
    CreateTableRequest,
    CreateTableResult,
    DisplayAction,
    DisplayRequest,
    DisplayResult,
)
from capstone_mcp.graphs import (
    CreateGraphRequest,
    CreateGraphResult,
    GraphAction,
    GraphRequest,
    GraphResult,
)
from capstone_mcp.instruments import (
    InstrumentAction,
    InstrumentRequest,
    InstrumentResult,
    ZeroSensorRequest,
    ZeroSensorResult,
)
from capstone_mcp.runs import register_run_tools
from capstone_mcp.server import MCP, ExportedData
from capstone_mcp.tools import (
    register_display_tools,
    register_file_tools,
    register_instrument_tools,
    register_physics_tools,
)


def test_server_has_all_tool_domains_registered() -> None:
    """Verify that MCP server registers tools from all domain routers."""
    tool_names = {t.name for t in MCP._tool_manager.list_tools()}
    assert len(tool_names) <= 23

    # 1. File tools
    expected_files = {
        "capstone_save_experiment",
        "capstone_open_experiment",
        "capstone_export_data",
        "capstone_inspect_file",
        "capstone_file_datasets",
        "capstone_extract_dataset",
    }
    assert expected_files.issubset(tool_names)

    # 2. Display tools
    expected_displays = {
        "capstone_manage_display",
        "capstone_manage_graph",
    }
    assert expected_displays.issubset(tool_names)

    # 3. Instrument tools
    expected_instruments = {
        "capstone_manage_instrument",
    }
    assert expected_instruments.issubset(tool_names)

    # 4. Physics tools
    expected_physics = {
        "capstone_plot",
        "capstone_linear_fit",
        "capstone_analyze_data",
        "capstone_compare_runs",
        "capstone_create_calculation",
        "capstone_generate_lab_report",
        "capstone_run_experiment_macro",
    }
    assert expected_physics.issubset(tool_names)

    # 5. Run tools
    expected_runs = {
        "capstone_manage_run",
    }
    assert expected_runs.issubset(tool_names)


def test_isolated_router_registration() -> None:
    """Verify each router can independently register tools on a blank FastMCP instance."""

    async def mock_native(*_args: object, **_kwargs: object) -> dict[str, object]:
        return {}

    # File router
    mcp_files = FastMCP("test-files")
    file_tools = register_file_tools(mcp_files, mock_native)
    assert len(file_tools) == 6
    assert len(mcp_files._tool_manager.list_tools()) == 6
    assert "capstone_csv_page" not in file_tools
    assert "capstone_fit_file" not in file_tools
    assert "capstone_compare_file" not in file_tools

    # Display router
    mcp_displays = FastMCP("test-displays")
    display_tools = register_display_tools(
        mcp_displays, mock_native, get_last_failure=lambda: None,
    )
    assert len(display_tools) == 2
    assert len(mcp_displays._tool_manager.list_tools()) == 2
    assert "capstone_manage_graph" in display_tools
    assert "capstone_manage_display" in display_tools
    assert "capstone_create_graph" not in display_tools
    assert "capstone_create_table" not in display_tools

    # Instrument router
    mcp_instruments = FastMCP("test-instruments")
    instrument_tools = register_instrument_tools(mcp_instruments, mock_native)
    assert len(instrument_tools) == 1
    assert len(mcp_instruments._tool_manager.list_tools()) == 1
    assert "capstone_manage_instrument" in instrument_tools
    assert "capstone_zero_sensor" not in instrument_tools

    # Physics router
    mcp_physics = FastMCP("test-physics")
    physics_tools = register_physics_tools(mcp_physics, mock_native)
    assert len(physics_tools) == 8
    assert len(mcp_physics._tool_manager.list_tools()) == 8
    assert "capstone_analyze_data" in physics_tools

    # Run router
    mcp_runs = FastMCP("test-runs")
    run_tools = register_run_tools(mcp_runs, mock_native)
    assert len(run_tools) == 1
    assert len(mcp_runs._tool_manager.list_tools()) == 1
    assert "capstone_manage_run" in run_tools


def test_exported_data_backward_compatible() -> None:
    """Verify ExportedData can be imported from server module."""
    assert ExportedData is not None


@pytest.mark.anyio
async def test_manage_graph_tool_delegation() -> None:
    """Verify capstone_manage_graph invokes native with operation='manage_graph'."""
    captured_requests: list[NativeRequest] = []

    async def mock_native(
        req: NativeRequest,
        *_args: object,
        **_kwargs: object,
    ) -> dict[str, object]:
        captured_requests.append(req)
        return GraphResult(
            action=GraphAction.CREATE,
            create=CreateGraphResult(detail="Graph created", verified=True),
        ).model_dump()

    mcp = FastMCP("test-manage-graph")
    tools = register_display_tools(mcp, mock_native)
    manage_fn = tools["capstone_manage_graph"]

    res = await manage_fn(
        GraphRequest(
            action=GraphAction.CREATE,
            create=CreateGraphRequest(handle=42),
        ),
    )
    assert isinstance(res, GraphResult)
    assert len(captured_requests) == 1
    assert captured_requests[0].operation == "manage_graph"
    assert captured_requests[0].graph_request["action"] == "create"


@pytest.mark.anyio
async def test_manage_graph_observe_returns_image_and_frame_receipt() -> None:
    captured_requests: list[tuple[NativeRequest, bool]] = []

    async def mock_native(req: NativeRequest, *, mutates: bool) -> dict[str, object]:
        captured_requests.append((req, mutates))
        return {
            "frame": {
                "frame_id": "fresh", "handle": 42, "width": 100, "height": 80,
                "bounds": {"left": 0, "top": 0, "right": 100, "bottom": 80},
            },
            "png_base64": "cG5n",
        }

    mcp = FastMCP("test-observe-graph")
    register_display_tools(mcp, mock_native)

    result = await mcp.call_tool("capstone_manage_graph", {
        "request": {"action": "observe", "observe": {"handle": 42, "allow_foreground": True}},
    })

    assert isinstance(result, CallToolResult)
    graph = GraphResult.model_validate(result.structuredContent)
    assert graph.observe is not None
    assert graph.observe.frame_id == "fresh"
    assert any(isinstance(part, ImageContent) for part in result.content)
    assert captured_requests == [(NativeRequest(operation="observe_graph", handle=42), True)]


@pytest.mark.anyio
async def test_manage_instrument_tool_delegation() -> None:
    """Verify capstone_manage_instrument invokes native with 'manage_instrument'."""
    captured_requests: list[NativeRequest] = []

    async def mock_native(
        req: NativeRequest,
        *_args: object,
        **_kwargs: object,
    ) -> dict[str, object]:
        captured_requests.append(req)
        return InstrumentResult(
            action=InstrumentAction.ZERO_SENSOR,
            zero_sensor=ZeroSensorResult(
                zeroed_sensors=["Force Sensor"],
                verified=True,
                detail="Zeroed",
            ),
        ).model_dump()

    mcp = FastMCP("test-manage-instrument")
    tools = register_instrument_tools(mcp, mock_native)
    manage_fn = tools["capstone_manage_instrument"]

    res = await manage_fn(
        InstrumentRequest(
            action=InstrumentAction.ZERO_SENSOR,
            zero_sensor=ZeroSensorRequest(handle=42, sensor_name="Force Sensor"),
        ),
    )
    assert isinstance(res, InstrumentResult)
    assert len(captured_requests) == 1
    assert captured_requests[0].operation == "manage_instrument"
    assert captured_requests[0].instrument_request["action"] == "zero_sensor"


@pytest.mark.anyio
async def test_manage_display_tool_delegation() -> None:
    """Verify capstone_manage_display invokes native with 'manage_display'."""
    captured_requests: list[NativeRequest] = []

    async def mock_native(
        req: NativeRequest,
        *_args: object,
        **_kwargs: object,
    ) -> dict[str, object]:
        captured_requests.append(req)
        return DisplayResult(
            action=DisplayAction.CREATE_TABLE,
            create_table=CreateTableResult(
                table_id="Table_1",
                name="Table 1",
                verified=True,
                detail="Table created",
            ),
        ).model_dump()

    mcp = FastMCP("test-manage-display")
    tools = register_display_tools(mcp, mock_native)
    manage_fn = tools["capstone_manage_display"]

    res = await manage_fn(
        DisplayRequest(
            action=DisplayAction.CREATE_TABLE,
            create_table=CreateTableRequest(handle=42, table_name="Table 1"),
        ),
    )
    assert isinstance(res, DisplayResult)
    assert len(captured_requests) == 1
    assert captured_requests[0].operation == "manage_display"
    assert captured_requests[0].display_request["action"] == "create_table"


def test_legacy_adapters_purged_from_routers() -> None:
    """Verify legacy pass-through tools are completely excised from all routers."""

    async def mock_native(*_args: object, **_kwargs: object) -> dict[str, object]:
        return {}

    mcp_disp = FastMCP("test-disp-purged")
    disp_tools = register_display_tools(mcp_disp, mock_native)
    assert len(disp_tools) == 2
    assert "capstone_create_graph" not in disp_tools
    assert "capstone_create_table" not in disp_tools
    assert "capstone_read_graph" not in disp_tools
    assert "capstone_observe_graph" not in disp_tools

    mcp_inst = FastMCP("test-inst-purged")
    inst_tools = register_instrument_tools(mcp_inst, mock_native)
    assert len(inst_tools) == 1
    assert "capstone_zero_sensor" not in inst_tools
    assert "capstone_set_signal_generator" not in inst_tools
    assert "capstone_scan_wireless_sensors" not in inst_tools
    assert "capstone_calibrate_sensor" not in inst_tools

    mcp_files = FastMCP("test-files-purged")
    file_tools = register_file_tools(mcp_files, mock_native)
    assert len(file_tools) == 6
    assert "capstone_csv_page" not in file_tools
    assert "capstone_fit_file" not in file_tools
    assert "capstone_compare_file" not in file_tools
