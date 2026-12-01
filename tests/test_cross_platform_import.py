# Copyright 2026 Capstone MCP contributors.
"""Verify capstone_mcp server starts cleanly when Windows-only packages are absent."""

from __future__ import annotations

import json
import subprocess
import sys

_LINUX_PROBE = """
import asyncio
import builtins
import ctypes
import json
import sys

# Preload third-party cross-platform packages on host OS before faking sys.platform.
import anyio  # noqa: F401
import httpx2  # noqa: F401
import mcp  # noqa: F401
import PIL  # noqa: F401
import psutil  # noqa: F401
import pydantic  # noqa: F401
import websockets  # noqa: F401

BLOCKED = (
    "pywinauto",
    "win32api",
    "win32clipboard",
    "win32con",
    "win32event",
    "win32file",
    "win32gui",
    "win32job",
    "win32process",
    "pywintypes",
)

orig_import = builtins.__import__
def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if root in BLOCKED:
        raise ModuleNotFoundError(f"Blocked on non-Windows: {name}")
    mod = orig_import(name, globals, locals, fromlist, level)
    if root == "_ctypes" and fromlist and "COMError" in fromlist:
        raise ImportError("cannot import name 'COMError' from '_ctypes'")
    return mod

builtins.__import__ = guarded_import
sys.platform = "linux"
if hasattr(ctypes, "WinDLL"):
    delattr(ctypes, "WinDLL")

from capstone_mcp.desktop import AutomationError, Capstone
from capstone_mcp.server import MCP

async def check():
    tools = await MCP.list_tools()
    resources = await MCP.list_resources()
    _, guide_out = await MCP.call_tool("capstone_guide", {})
    _, fit_out = await MCP.call_tool(
        "capstone_linear_fit",
        {"samples": {"x": [0.0, 1.0, 2.0], "y": [1.0, 3.0, 5.0]}},
    )
    _, fft_out = await MCP.call_tool(
        "capstone_analyze_data",
        {
            "request": {
                "action": "fft",
                "x": [0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75],
                "y": [0.0, 1.0, 0.0, -1.0, 0.0, 1.0, 0.0, -1.0],
                "window": "rectangular",
            },
        },
    )
    err_msg = ""
    try:
        Capstone().attach()
    except AutomationError as exc:
        err_msg = str(exc)
    return {
        "tools": len(tools),
        "resources": len(resources),
        "has_guide": bool(guide_out),
        "slope": fit_out["slope"],
        "fft_peak": fft_out["details"]["peaks"][0]["frequency_hz"],
        "attach_err": err_msg,
    }

print(json.dumps(asyncio.run(check())))
"""


def test_server_imports_and_serves_offline_tools_without_windows_modules() -> None:
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-c", _LINUX_PROBE],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert data["tools"] == 23
    assert data["resources"] >= 1
    assert data["has_guide"] is True
    assert data["slope"] == 2.0
    assert data["fft_peak"] == 1.0
    assert "requires Windows" in data["attach_err"]
