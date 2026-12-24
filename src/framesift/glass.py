"""Frosted-glass window background on macOS.

A system NSVisualEffectView lies behind Qt's own view; the sidebar, title bar and toolbars
are drawn see-through on top of it. Photos keep an opaque background, because colour coming
through would affect how they are judged. macOS itself replaces the blur with a plain colour
when "Reduce transparency" is on.

The Objective-C runtime is called through ctypes, so no extra package is needed.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import sys

from PySide6.QtGui import QGuiApplication

_SIDEBAR_MATERIAL = 7  # NSVisualEffectMaterialSidebar, the one Finder uses
_BEHIND_WINDOW = 0  # NSVisualEffectBlendingModeBehindWindow
_FOLLOW_WINDOW = 0  # NSVisualEffectStateFollowsWindowActiveState
_RESIZE_WITH_PARENT = 2 | 16  # NSViewWidthSizable | NSViewHeightSizable
_BELOW = -1  # NSWindowBelow


class _Rect(ctypes.Structure):
    _fields_ = [(name, ctypes.c_double) for name in ("x", "y", "width", "height")]


def supported() -> bool:
    return sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa"


_runtime = None


def _objc():
    global _runtime
    if _runtime is None:
        ctypes.CDLL(ctypes.util.find_library("AppKit"))
        _runtime = ctypes.CDLL(ctypes.util.find_library("objc"))
        _runtime.objc_getClass.restype = ctypes.c_void_p
        _runtime.objc_getClass.argtypes = [ctypes.c_char_p]
        _runtime.sel_registerName.restype = ctypes.c_void_p
        _runtime.sel_registerName.argtypes = [ctypes.c_char_p]
    return _runtime


def _send(target, selector: str, *arguments, result=ctypes.c_void_p):
    """objc_msgSend with the exact signature of each call, as arm64 requires."""
    objc = _objc()
    types = [argument.__class__ for argument in arguments]
    call = ctypes.CFUNCTYPE(result, ctypes.c_void_p, ctypes.c_void_p, *types)(("objc_msgSend", objc))
    return call(target, objc.sel_registerName(selector.encode()), *arguments)


class Glass:
    """The blur behind one top-level widget; the widget needs WA_TranslucentBackground."""

    def __init__(self, widget):
        self.widget = widget
        self._view = None  # the NSVisualEffectView; its superview keeps it alive
        self._window_id = 0

    def show(self, enabled: bool) -> bool:
        """Turn the blur on or off; False if this system has none."""
        if not supported():
            return False
        try:
            view = ctypes.c_void_p(int(self.widget.winId()))
            window = ctypes.c_void_p(_send(view, "window"))
            if not window.value:
                return False
            if enabled and (self._view is None or self._window_id != view.value):
                self._insert(view, window)
            if self._view is not None:
                _send(self._view, "setHidden:", ctypes.c_bool(not enabled), result=None)
            _send(window, "setTitlebarAppearsTransparent:", ctypes.c_bool(enabled), result=None)
            return True
        except (AttributeError, OSError, TypeError, ValueError):
            return False

    def _insert(self, view, window) -> None:
        frame_view = ctypes.c_void_p(_send(view, "superview"))
        effect_class = ctypes.c_void_p(_objc().objc_getClass(b"NSVisualEffectView"))
        if not frame_view.value or not effect_class.value:
            raise OSError("NSVisualEffectView is not available")
        size = self.widget.frameGeometry()  # the title bar included
        effect = ctypes.c_void_p(_send(
            ctypes.c_void_p(_send(effect_class, "alloc")), "initWithFrame:",
            _Rect(0, 0, size.width(), size.height()),
        ))
        number = ctypes.c_long
        _send(effect, "setMaterial:", number(_SIDEBAR_MATERIAL), result=None)
        _send(effect, "setBlendingMode:", number(_BEHIND_WINDOW), result=None)
        _send(effect, "setState:", number(_FOLLOW_WINDOW), result=None)
        _send(effect, "setAutoresizingMask:", ctypes.c_ulong(_RESIZE_WITH_PARENT), result=None)
        _send(frame_view, "addSubview:positioned:relativeTo:", effect, number(_BELOW), ctypes.c_void_p(None),
              result=None)
        _send(effect, "release", result=None)
        self._view, self._window_id = effect, view.value
