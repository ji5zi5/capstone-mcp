# Copyright 2026 Capstone MCP contributors.
"""Capstone-scoped Windows UI Automation adapter."""

import contextlib
import ctypes
import os
import sys
from collections.abc import Collection
from io import BytesIO
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Final, assert_never
from uuid import uuid4

import psutil
from PIL import Image, ImageGrab

from capstone_mcp._win32 import COMError, NoPatternInterfaceError, WinDLL
from capstone_mcp.models import Action, Bounds, Control, Result, Snapshot, Window

if TYPE_CHECKING or sys.platform == "win32":
    import pywintypes
    import win32gui
    import win32process
    from pywinauto import Application, Desktop
    from pywinauto.application import ProcessNotFoundError, process_module
    from pywinauto.controls.hwndwrapper import HwndWrapper
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.findwindows import find_windows
    from pywinauto.keyboard import send_keys as keyboard_send_keys
    from pywinauto.mouse import click as mouse_click
else:
    class _MissingWin32:
        error = OSError

        def __getattr__(self, name: str) -> object:
            msg = f"Windows desktop automation requires Windows ({name})."
            raise AutomationError(msg)

    class UIAWrapper:  # type: ignore[no-redef]
        """Placeholder UIAWrapper outside Windows."""

    pywintypes = _MissingWin32()
    win32gui = _MissingWin32()
    win32process = _MissingWin32()
    Application = _MissingWin32()
    Desktop = _MissingWin32()
    ProcessNotFoundError = RuntimeError
    process_module = _MissingWin32()
    HwndWrapper = _MissingWin32()
    find_windows = _MissingWin32()
    keyboard_send_keys = _MissingWin32()
    mouse_click = _MissingWin32()

if TYPE_CHECKING:
    from collections.abc import Callable


def find_capstone_executable() -> Path:
    """Resolve Capstone executable from environment, standard paths, or fallback."""
    if env_path := os.environ.get("CAPSTONE_EXECUTABLE"):
        p = Path(env_path)
        if not p.is_absolute() or p.suffix.casefold() != ".exe" or not p.is_file():
            msg = "CAPSTONE_EXECUTABLE must name an existing absolute .exe file."
            raise ValueError(msg)
        return p.resolve()
    candidates = [
        Path("C:/Program Files/PASCO scientific/Capstone/Capstone.exe"),
        Path("C:/Program Files (x86)/PASCO scientific/Capstone/Capstone.exe"),
        Path("D:/Program Files/PASCO scientific/Capstone/Capstone.exe"),
    ]
    for c in candidates:
        if c.is_file():
            return c
    return candidates[0]


EXECUTABLE: Final = find_capstone_executable()
DEFAULT_DEBUG_PORT: Final = 9222
CHROMIUM_DEBUG_FLAGS: Final = (
    f"--remote-debugging-port={DEFAULT_DEBUG_PORT}",
)
CROP_COORDINATE_COUNT: Final = 4
SHADOW_CLASS: Final = "SysShadow"
GA_ROOT: Final = 2
GWL_STYLE: Final = -16
WS_CAPTION: Final = 0x00C00000
UPDATE_WINDOW_TITLE_FRAGMENT: Final = "software update"
UPDATE_SAFE_BUTTON_WORDS: Final = (
    "remind me later",
    "remind",
    "later",
    "닫기",
    "close",
)
UPDATE_UNSAFE_BUTTON_WORDS: Final = ("download", "install", "update", "yes", "ok")


class AutomationError(RuntimeError):
    """An unmet precondition prevents input delivery."""


def capstone_processes() -> tuple[list[int], list[str]]:
    """Separate installed-edition processes from other running Capstone builds."""
    installed: list[int] = []
    other: list[str] = []
    for process in psutil.process_iter():
        try:
            if process.name().lower() != EXECUTABLE.name.lower():
                continue
            executable = Path(process.exe())
        except psutil.Error:
            continue
        if executable == EXECUTABLE:
            installed.append(process.pid)
        else:
            other.append(f"{process.pid}: {executable}")
    return installed, other


def bounds(control: UIAWrapper) -> Bounds:
    """Read physical screen coordinates from UIA."""
    rect = control.rectangle()
    return Bounds(left=rect.left, top=rect.top, right=rect.right, bottom=rect.bottom)


def describe(window: UIAWrapper) -> Window:
    """Serialize a top-level window."""
    return Window(
        handle=window.handle,
        title=window.window_text(),
        process_id=window.process_id(),
        bounds=bounds(window),
    )


def tokenize_keys(keys_str: str) -> list[str]:
    """Tokenize pywinauto key string into characters and braced tokens."""
    tokens: list[str] = []
    i = 0
    while i < len(keys_str):
        if keys_str[i] == "{" and "}" in keys_str[i:]:
            end = keys_str.index("}", i) + 1
            tokens.append(keys_str[i:end])
            i = end
        else:
            tokens.append(keys_str[i])
            i += 1
    return tokens


def _focus_hwnd(handle: int) -> None:
    """Activate native HWND, translating inactive-desktop pywinauto errors."""
    try:
        _ = HwndWrapper(handle).set_focus()
    except (RuntimeError, pywintypes.error) as exc:
        msg = (
            "Capstone window cannot be focused because the interactive Windows "
            "desktop is locked or unavailable. Unlock the desktop and retry."
        )
        raise AutomationError(msg) from exc


class Capstone:
    """Keep references for the latest snapshot; all calls run on one MCP thread."""

    def __init__(self) -> None:
        """Start detached; never launch a program merely by importing the server."""
        self.pid: int | None = None
        self.session_id: str = uuid4().hex
        self.generation: int = 0
        self.refs: dict[str, UIAWrapper] = {}

    def attach(
        self, *, launch: bool = False, process_id: int | None = None,
    ) -> list[Window]:
        """Attach by exact executable path, optionally starting Capstone."""
        if sys.platform != "win32":
            msg = "PASCO Capstone desktop automation requires Windows."
            raise AutomationError(msg)
        app = Application(backend="uia")
        if process_id is not None:
            if launch or Path(process_module(process_id)) != EXECUTABLE:
                msg = (
                    "Explicit process must be installed Capstone; launch must be false."
                )
                raise AutomationError(msg)
            _ = app.connect(process=process_id)
        else:
            installed, other = capstone_processes()
            if len(installed) > 1:
                msg = (
                    "Several installed Capstone instances are running. Pass the "
                    "intended process_id: "
                ) + ", ".join(map(str, installed))
                raise AutomationError(msg)
            try:
                _ = app.connect(path=str(EXECUTABLE))
            except ProcessNotFoundError as error:
                if not launch:
                    msg = (
                        f"Installed Capstone is not running ({EXECUTABLE}). Start "
                        "it, or call capstone_attach with launch=true."
                    )
                    if other:
                        msg += (
                            " Another Capstone build is running but cannot be "
                            "controlled by this server (for example the Microsoft "
                            "Store edition): "
                        ) + "; ".join(other)
                    raise AutomationError(msg) from error
                cmd = f'"{EXECUTABLE}" ' + " ".join(CHROMIUM_DEBUG_FLAGS)
                _ = app.start(
                    cmd, work_dir=str(EXECUTABLE.parent), timeout=30,
                )
        self.pid = app.process
        self.refs.clear()
        if launch:
            _ = self.dismiss_update_dialogs()
        return self.windows()

    def windows(self) -> list[Window]:
        """List visible windows of the attached process, without menu shadows."""
        if self.pid is None:
            msg = "Call capstone_attach first."
            raise AutomationError(msg)
        if not psutil.pid_exists(self.pid):
            msg = (
                "The attached Capstone process has exited. Start Capstone and "
                "call capstone_attach again."
            )
            raise AutomationError(msg)
        handles = find_windows(process=self.pid, backend="win32", visible_only=True)
        result: list[Window] = []
        for handle in handles:
            if win32gui.GetClassName(handle) == SHADOW_CLASS:
                continue
            left, top, right, bottom = win32gui.GetWindowRect(handle)
            result.append(Window(
                handle=handle, title=win32gui.GetWindowText(handle),
                process_id=self.pid,
                bounds=Bounds(left=left, top=top, right=right, bottom=bottom),
            ))
        return result

    def window(self, handle: int) -> UIAWrapper:
        """Reject handles outside the attached application."""
        if not any(w.handle == handle for w in self.windows()):
            msg = "Window is not a visible window of the attached Capstone process."
            raise AutomationError(msg)
        # HWNDs can be recycled; a wrapper from an earlier call may refer to a
        # destroyed Qt window even when the numeric handle still belongs here.
        return Desktop(backend="uia").window(handle=handle).wrapper_object()

    def snapshot(self, handle: int, depth: int, limit: int) -> Snapshot:
        """Traverse a bounded tree and invalidate previous control references."""
        return self.matching_snapshot(handle, depth, limit)

    def matching_snapshot(
        self, handle: int, depth: int, limit: int,
        *, query: str = "", control_types: Collection[str] = (),
    ) -> Snapshot:
        """Keep only controls matching a name/automation-id substring and types.

        depth and limit still bound the visit, not the number of matches.
        """
        try:
            return self._matching_snapshot(
                handle, depth, limit, query=query, control_types=control_types,
            )
        except COMError as exc:
            self.refs.clear()
            msg = (
                "Capstone controls became inaccessible during inspection. "
                "Check the application state and permissions, then take a new snapshot."
            )
            raise AutomationError(msg) from exc

    def _matching_snapshot(
        self, handle: int, depth: int, limit: int,
        *, query: str, control_types: Collection[str],
    ) -> Snapshot:
        root = self.window(handle)
        self.generation += 1
        self.refs.clear()
        needle = query.casefold()
        controls: list[Control] = []
        pending: list[tuple[UIAWrapper, str | None, int]] = [(root, None, 0)]
        truncated = False
        visited = 0
        while pending and visited < limit:
            node, parent, level = pending.pop()
            ref = f"{self.session_id}:{self.generation}:{visited}"
            visited += 1
            info = node.element_info
            if (
                not needle or needle in info.name.casefold()
                or needle in info.automation_id.casefold()
            ) and (not control_types or info.control_type in control_types):
                self.refs[ref] = node
                controls.append(Control(
                    ref=ref, parent=parent, name=info.name,
                    control_type=info.control_type,
                    automation_id=info.automation_id,
                    enabled=node.is_enabled(), visible=node.is_visible(),
                    bounds=bounds(node),
                ))
            child_budget = 1 if level >= depth else limit - visited + 1
            children = list(islice(node.iter_children(), child_budget))
            if level < depth:
                pending.extend((child, ref, level + 1) for child in reversed(children))
            elif children:
                truncated = True
        return Snapshot(
            window=describe(root), controls=controls,
            truncated=truncated or bool(pending),
        )

    def require_input_ready(self, handle: int) -> None:
        """Refuse input that a modal dialog would silently take over or drop."""
        if win32gui.IsWindowEnabled(handle):
            return
        blockers = ", ".join(
            f"{w.handle}: {w.title or 'untitled'}" for w in self.windows()
            if w.handle != handle and win32gui.IsWindowEnabled(w.handle)
        )
        msg = (
            "Window is disabled by a modal dialog, so no input was sent. Handle "
            "the blocking window first: "
        ) + (blockers or "none is visible")
        raise AutomationError(msg)

    def owning_window(self, node: UIAWrapper) -> int:
        """Find the nearest visible native window that contains a control.

        Qt reports a modal dialog below its owner in the accessibility tree,
        so the top-level UIA parent of a dialog button is the disabled owner.
        """
        handles = {w.handle for w in self.windows()}
        current: UIAWrapper | None = node
        while current is not None:
            if current.handle in handles:
                return current.handle
            current = current.parent()
        msg = "Control no longer belongs to a visible Capstone window."
        raise AutomationError(msg)

    def require_uncovered(self, owner: int, point: tuple[int, int]) -> None:
        """Refuse a click that a captioned window above the owner would receive."""
        root = win32gui.GetAncestor(win32gui.WindowFromPoint(point), GA_ROOT)
        if root == owner or not win32gui.GetWindowLong(root, GWL_STYLE) & WS_CAPTION:
            return
        title = next(
            (w.title for w in self.windows() if w.handle == root),
            "another application",
        )
        msg = (
            f"Control is covered by another window ({root}: {title}), so no "
            "click was sent. Handle that window first."
        )
        raise AutomationError(msg)

    def require_foreground(self) -> None:
        """Refuse input when another application kept the foreground.

        Windows can decline activation. Keys and clicks would then reach
        whatever application is in front instead of Capstone.
        """
        foreground = win32gui.GetForegroundWindow()
        if not foreground:
            msg = (
                "No interactive foreground window is active (desktop locked or "
                "background/sandbox desktop). Bring Capstone to an interactive "
                "desktop, then retry."
            )
            raise AutomationError(msg)
        if win32process.GetWindowThreadProcessId(foreground)[1] == self.pid:
            return
        title = win32gui.GetWindowText(foreground) or "an untitled window"
        msg = (
            "Capstone could not be brought to the foreground, so no input was "
            f"sent. The active window is {title!r}. Bring Capstone to the "
            "front, then retry."
        )
        raise AutomationError(msg)

    @staticmethod
    def _select_safe_update_button(controls: list[Control]) -> Control | None:
        safe_buttons = [
            c for c in controls
            if c.visible
            and c.enabled
            and c.control_type == "Button"
            and not any(bad in c.name.lower() for bad in UPDATE_UNSAFE_BUTTON_WORDS)
        ]
        for keyword in UPDATE_SAFE_BUTTON_WORDS:
            target = next(
                (b for b in safe_buttons if keyword in b.name.lower()),
                None,
            )
            if target is not None:
                return target
        return None

    def _dismiss_single_update_window(self, handle: int) -> bool:
        try:
            snap = self.snapshot(handle, depth=12, limit=500)
        except AutomationError:
            return False
        target = self._select_safe_update_button(snap.controls)
        if target is None:
            return False
        try:
            node = self.control(target.ref)
            invoke = getattr(node, "iface_invoke", None)
            if invoke is not None:
                invoke.Invoke()
                return True
        except (
            AutomationError,
            AttributeError,
            RuntimeError,
            NoPatternInterfaceError,
            COMError,
            OSError,
        ):
            return False
        return False

    def dismiss_update_dialogs(self, *, max_passes: int = 3) -> int:
        """Safely dismiss delayed PASCO Software Update prompts without installing.

        Inspects visible windows owned by ``self.pid`` whose title contains
        ``Software Update``, explicitly skips any download/install/accept buttons,
        and invokes ``Remind Me Later`` (or close) via UIA without mouse input.
        """
        if self.pid is None or not psutil.pid_exists(self.pid):
            return 0
        saved_refs = self.refs.copy()
        dismissed = 0
        try:
            for _ in range(max_passes):
                update_windows = [
                    w for w in self.windows()
                    if UPDATE_WINDOW_TITLE_FRAGMENT in (w.title or "").lower()
                ]
                if not update_windows:
                    break
                acted = False
                for win in update_windows:
                    if self._dismiss_single_update_window(win.handle):
                        dismissed += 1
                        acted = True
                if not acted:
                    break
        finally:
            self.refs = saved_refs
        return dismissed

    def focus_window(self, handle: int) -> UIAWrapper:
        """Activate the native HWND; UIA SetFocus alone may not activate Qt."""
        window = self.window(handle)
        self.require_input_ready(handle)
        _focus_hwnd(handle)
        fg = win32gui.GetForegroundWindow()
        if (
            fg
            and self.pid is not None
            and win32process.GetWindowThreadProcessId(fg)[1] == self.pid
            and UPDATE_WINDOW_TITLE_FRAGMENT
            in (win32gui.GetWindowText(fg) or "").lower()
            and self.dismiss_update_dialogs() > 0
        ):
            _focus_hwnd(handle)
        self.require_foreground()
        return window

    def control(self, ref: str) -> UIAWrapper:
        """Resolve only current references and recheck process and enabled state."""
        if ref not in self.refs:
            msg = "Unknown or stale ref. Take a new snapshot."
            raise AutomationError(msg)
        node = self.refs[ref]
        if node.process_id() != self.pid or not node.is_enabled():
            msg = "Control is disabled or no longer belongs to Capstone."
            raise AutomationError(msg)
        return node

    def _invoke_control(
        self, node: UIAWrapper, *, allow_foreground: bool, double: bool,
    ) -> Result:
        if not allow_foreground:
            msg = "Activation uses mouse input; set allow_foreground=true."
            raise AutomationError(msg)
        top_level = node.top_level_parent().handle
        modal = not win32gui.IsWindowEnabled(top_level)
        if modal:
            top_level = self.owning_window(node)
            self.require_input_ready(top_level)
        _focus_hwnd(top_level)
        self.require_foreground()
        rect = node.rectangle()
        point = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        if modal:
            self.require_uncovered(top_level, point)
        try:
            node.click_input(
                button="left", coords=point, absolute=True, double=double,
            )
        except (RuntimeError, pywintypes.error) as exc:
            msg = (
                "Pointer input could not be delivered because the interactive "
                "Windows desktop is locked or unavailable."
            )
            raise AutomationError(msg) from exc
        return Result(detail="Control clicked; inspect to verify.")

    def act(
        self, ref: str, action: Action, *, allow_foreground: bool = True,
        double: bool = False,
    ) -> Result:
        """Activate by physical click; use UIA for non-invoke control patterns."""
        node = self.control(ref)
        self.refs.clear()
        match action:
            case Action.INVOKE:
                return self._invoke_control(
                    node, allow_foreground=allow_foreground, double=double,
                )
            case Action.TOGGLE:
                node.iface_toggle.Toggle()
                return Result(detail="Toggle delivered; inspect to verify.")
            case Action.SELECT:
                node.iface_selection_item.Select()
                return Result(detail="Selection delivered; inspect to verify.")
            case Action.EXPAND:
                _ = node.expand()
                return Result(detail="Expand delivered; inspect to verify.")
            case Action.COLLAPSE:
                _ = node.collapse()
                return Result(detail="Collapse delivered; inspect to verify.")
            case Action.FOCUS:
                _ = node.set_focus()
                return Result(detail="Focus delivered; inspect to verify.")
        assert_never(action)

    def read_value(self, ref: str) -> str:
        """Read the current literal value from a control supporting ValuePattern."""
        node = self.control(ref)
        try:
            return node.iface_value.CurrentValue
        except (NoPatternInterfaceError, AttributeError) as exc:
            msg = "Selected control does not expose a readable UIA ValuePattern."
            raise NoPatternInterfaceError(msg) from exc

    def set_value(self, ref: str, value: str) -> Result:
        """Set a control through its Value pattern, preserving literal text."""
        node = self.control(ref)
        try:
            node.iface_value.SetValue(value)
        except (NoPatternInterfaceError, AttributeError) as exc:
            msg = "Selected control does not expose a writable UIA ValuePattern."
            raise NoPatternInterfaceError(msg) from exc
        self.refs.clear()
        return Result(detail="Value delivered; take a snapshot to verify.")

    def click_point(
        self,
        handle: int,
        x: int,
        y: int,
        button: str = "left",
        *,
        allow_foreground: bool = True,
    ) -> Result:
        """Click at absolute screen coordinates within target window."""
        if not allow_foreground:
            msg = "Coordinate clicking uses mouse input; set allow_foreground=true."
            raise AutomationError(msg)
        _ = self.focus_window(handle)
        mouse_click(button=button, coords=(x, y))
        return Result(detail=f"Clicked at ({x}, {y}) with {button} button.")

    def click(
        self,
        handle: int,
        ref: str,
        *,
        allow_foreground: bool = True,
        double: bool = False,
    ) -> Result:
        """Click a control reference; handle parameter accepted for compatibility."""
        del handle
        return self.act(
            ref, Action.INVOKE, allow_foreground=allow_foreground, double=double,
        )

    def drag_mouse(
        self, window: UIAWrapper, source: tuple[int, int], target: tuple[int, int],
    ) -> None:
        """Send a guarded drag in screen coordinates and invalidate control refs."""
        try:
            _ = window.drag_mouse_input(src=source, dst=target, absolute=True)
        except Exception:
            with contextlib.suppress(Exception):
                _ = window.release_mouse_input(coords=target, absolute=True)
            raise
        finally:
            self.refs.clear()

    def type_text(self, text: str) -> None:
        """Type literal text without interpreting keyboard shortcut syntax."""
        escaped = "".join(
            "{" + char + "}" if char in "+^%(){}~" else char for char in text
        )
        keyboard_send_keys(escaped, with_spaces=True)

    def screenshot(
        self, handle: int, *, scale: float = 1.0,
        crop_region: list[int] | None = None,
    ) -> bytes:
        """Capture the target HWND rather than unrelated overlapping windows."""
        if scale <= 0.0 or scale > 1.0:
            msg = "scale must be a positive float <= 1.0."
            raise AutomationError(msg)
        if crop_region is not None and len(crop_region) != CROP_COORDINATE_COUNT:
            msg = (
                "crop_region must contain exactly 4 integers: "
                "[left, top, right, bottom]."
            )
            raise AutomationError(msg)
        window = self.window(handle)
        if win32gui.IsIconic(window.handle):
            msg = (
                "Capstone window is minimized. "
                "Restore it before requesting a screenshot."
            )
            raise AutomationError(msg)
        try:
            with BytesIO() as output, ImageGrab.grab(window=window.handle) as raw:
                processed = raw
                if crop_region is not None:
                    processed = processed.crop((
                        crop_region[0], crop_region[1], crop_region[2], crop_region[3],
                    ))
                if scale != 1.0:
                    new_width = max(1, int(processed.width * scale))
                    new_height = max(1, int(processed.height * scale))
                    processed = processed.resize(
                        (new_width, new_height), Image.Resampling.LANCZOS,
                    )
                processed.save(output, format="PNG")
                return output.getvalue()
        except OSError as error:
            msg = (
                "Capstone window capture failed. Ensure the window is restored "
                "and the interactive desktop is available, then retry."
            )
            raise AutomationError(msg) from error

    def flush_paint(self, handle: int) -> None:
        """Complete pending native painting before issuing a coordinate receipt."""
        _ = self.window(handle)
        win32gui.RedrawWindow(handle, None, None, 0x0001 | 0x0080 | 0x0100)
        function = WinDLL("dwmapi")["DwmFlush"]
        function.argtypes = ()
        function.restype = ctypes.c_long
        flush: Callable[[], int] = function
        if flush() < 0:
            msg = "Windows compositor could not confirm the graph frame."
            raise AutomationError(msg)

    def graph_screenshot(self, handle: int, *, activate: bool = False) -> bytes:
        """Capture the actual foreground client pixels used for coordinate input."""
        _ = self.window(handle)
        if win32gui.IsIconic(handle):
            msg = "Restore the graph window before observing coordinates."
            raise AutomationError(msg)
        if activate:
            _ = self.focus_window(handle)
            self.flush_paint(handle)
        if win32gui.GetForegroundWindow() != handle:
            msg = "The graph window is no longer foreground; observe it again."
            raise AutomationError(msg)
        left, top = win32gui.ClientToScreen(handle, (0, 0))
        _, _, width, height = win32gui.GetClientRect(handle)
        with BytesIO() as output, ImageGrab.grab(
            bbox=(left, top, left + width, top + height),
        ) as image:
            image.save(output, format="PNG")
            return output.getvalue()

    def keys(
        self, handle: int, keys: str, *, allow_foreground: bool = True,
        unicode_input: bool = False,
    ) -> Result:
        """Send key syntax with foreground input enabled unless explicitly disabled."""
        if not allow_foreground:
            msg = "Keyboard input changes focus. Set allow_foreground=true explicitly."
            raise AutomationError(msg)
        target = self.focus_window(handle)
        if unicode_input:
            initial_windows = {w.handle for w in self.windows()}
            tokens = tokenize_keys(keys)
            typed_tokens: list[str] = []
            for token in tokens:
                _ = target.type_keys(
                    token, with_spaces=True, set_foreground=False, pause=0,
                    vk_packet=True,
                )
                typed_tokens.append(token)
                current_windows = self.windows()
                new_popups = [
                    w for w in current_windows if w.handle not in initial_windows
                ]
                if new_popups:
                    self.refs.clear()
                    typed_str = "".join(typed_tokens)
                    popup = new_popups[0]
                    return Result(
                        delivered=True,
                        interrupted=True,
                        typed_text=typed_str,
                        popup_window=popup,
                        detail=(
                            f"Typing interrupted by popup window '{popup.title}' "
                            f"(handle {popup.handle})."
                        ),
                    )
        else:
            _ = target.type_keys(
                keys, with_spaces=True, set_foreground=False, pause=0,
                vk_packet=False,
            )
        self.refs.clear()
        return Result(detail="Keys delivered; inspect the window to verify.")
