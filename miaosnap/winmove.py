"""用物理像素移动窗口（Windows）。两块屏幕缩放比例不同时，逻辑坐标在交界处不连续，拖动会跳。"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from functools import lru_cache

WM_GETDPISCALEDSIZE = 0x02E4  # 换到另一种缩放比例的屏幕前，系统询问窗口想要多大


@lru_cache(maxsize=1)
def _user32():
    lib = ctypes.WinDLL("user32")
    lib.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    lib.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    lib.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, wintypes.UINT]
    return lib


def grab(hwnd: int) -> tuple[int, int] | None:
    """鼠标相对窗口左上角的物理像素距离；不支持时返回 None。"""
    if sys.platform != "win32":
        return None
    lib, p, r = _user32(), wintypes.POINT(), wintypes.RECT()
    if not lib.GetCursorPos(ctypes.byref(p)) or not lib.GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return p.x - r.left, p.y - r.top


def follow_cursor(hwnd: int, offset: tuple[int, int]) -> None:
    lib, p = _user32(), wintypes.POINT()
    if lib.GetCursorPos(ctypes.byref(p)):
        # 只移动：不改大小、层次，不抢焦点
        lib.SetWindowPos(hwnd, None, p.x - offset[0], p.y - offset[1], 0, 0, 0x0001 | 0x0004 | 0x0010)


def answer_dpi_size(message: int, size: tuple[int, int]) -> bool:
    """message 是 MSG 的地址。系统询问新尺寸时填入 size（物理像素），返回是否已处理。"""
    msg = wintypes.MSG.from_address(message)
    if msg.message != WM_GETDPISCALEDSIZE or not msg.lParam:
        return False
    out = wintypes.SIZE.from_address(msg.lParam)
    out.cx, out.cy = size
    return True
