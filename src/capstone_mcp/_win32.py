# Copyright 2026 Capstone MCP contributors.
"""Platform-safe wrappers for Windows-only COM, UIA, and Win32 DLL symbols."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import ctypes
    from _ctypes import COMError

    from pywinauto.uia_defines import NoPatternInterfaceError

    WinDLL = ctypes.WinDLL
elif sys.platform == "win32":
    from _ctypes import COMError
    from ctypes import WinDLL

    from pywinauto.uia_defines import NoPatternInterfaceError
else:

    class COMError(OSError):
        """Placeholder COMError outside Windows."""

    class NoPatternInterfaceError(RuntimeError):
        """Placeholder UIA NoPatternInterfaceError outside Windows."""

    class WinDLL:
        """Placeholder ctypes.WinDLL outside Windows."""

        def __init__(self, *_args: object, **_kwargs: object) -> None:
            msg = "Win32 DLL interfaces are only available on Windows."
            raise OSError(msg)


__all__ = ["COMError", "NoPatternInterfaceError", "WinDLL"]
