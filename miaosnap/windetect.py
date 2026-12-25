"""列出屏幕上的窗口和控件边界，用于截图时自动选中。只在 Windows 上有效，其他系统返回空。"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QRect

from .config import log, timed
from .uia import BROWSERS

MIN_SIDE = 8


@dataclass
class Window:
    rect: QRect
    children: list[QRect] = field(default_factory=list)
    browser: int = 0  # 浏览器窗口的句柄，可以继续查询网页里的区块


def list_windows() -> list[Window]:
    """从最上层到最下层，坐标为桌面物理像素。必须在显示截图遮罩之前调用。"""
    if sys.platform != "win32":
        return []
    try:
        with timed("窗口识别"):
            return _enumerate()
    except Exception:
        log.exception("窗口识别失败，仍可手动框选")
        return []


def _enumerate() -> list[Window]:
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    dwm = ctypes.WinDLL("dwmapi")
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, callback, wintypes.LPARAM]
    for name in ("IsWindowVisible", "IsIconic"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

    def to_rect(r) -> QRect:
        return QRect(r.left, r.top, r.right - r.left, r.bottom - r.top)

    def frame(hwnd) -> QRect:
        r = wintypes.RECT()
        # 扩展边框不含系统阴影，比 GetWindowRect 准
        if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
            user32.GetWindowRect(hwnd, ctypes.byref(r))
        return to_rect(r)

    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]

    def click_through(hwnd) -> bool:
        return bool(user32.GetWindowLongW(hwnd, -20) & 0x20)  # 显卡浮层一类的透明窗口

    def cloaked(hwnd) -> bool:
        value = wintypes.DWORD()
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(value), ctypes.sizeof(value))
        return value.value != 0  # 其他虚拟桌面上的窗口、挂起的应用

    windows: list[Window] = []

    def on_window(hwnd, _param) -> bool:
        if (user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd)
                and not click_through(hwnd) and not cloaked(hwnd)):
            window = Window(frame(hwnd))
            if min(window.rect.width(), window.rect.height()) >= MIN_SIDE:
                def on_child(child, _param) -> bool:
                    if user32.IsWindowVisible(child):
                        r = wintypes.RECT()
                        user32.GetWindowRect(child, ctypes.byref(r))
                        window.children.append(to_rect(r))
                    return True

                user32.EnumChildWindows(hwnd, callback(on_child), 0)
                name = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, name, 64)
                if name.value.startswith(BROWSERS):
                    window.browser = hwnd
                windows.append(window)
        return True

    user32.EnumWindows(callback(on_window), 0)
    return windows


def to_local(r: QRect, origin: QPoint, dpr: float, clip: QRect) -> QRect:
    x0, y0 = (r.left() - origin.x()) / dpr, (r.top() - origin.y()) / dpr
    x1, y1 = x0 + r.width() / dpr, y0 + r.height() / dpr
    return QRect(round(x0), round(y0), round(x1) - round(x0), round(y1) - round(y0)).intersected(clip)


def localize(windows: list[Window], origin: QPoint, dpr: float, bounds: QRect) -> list[Window]:
    """换算成某个屏幕内的逻辑坐标。Qt 的屏幕原点是物理坐标，只有尺寸按缩放换算。"""
    out = []
    for w in windows:
        rect = to_local(w.rect, origin, dpr, bounds)
        if min(rect.width(), rect.height()) < MIN_SIDE:
            continue
        kids = [to_local(c, origin, dpr, rect) for c in w.children]
        out.append(Window(rect, [k for k in kids if min(k.width(), k.height()) >= MIN_SIDE], w.browser))
    return out


def _alike(a: QRect, b: QRect) -> bool:
    return max(abs(a.left() - b.left()), abs(a.top() - b.top()),
               abs(a.right() - b.right()), abs(a.bottom() - b.bottom())) <= 3


def candidates(windows: list[Window], pos: QPoint, bounds: QRect,
               tables: list[QRect] = (), boxes: list[QRect] = ()) -> list[QRect]:
    """鼠标所在位置可选的区域，从小到大：控件、窗口、整个屏幕。tables 和 boxes 是从画面里找到的。"""
    chain: list[QRect] = []
    for w in windows:
        if w.rect.contains(pos):  # 只看最上层的窗口
            chain = [c for c in w.children if c.contains(pos)] + [w.rect]
            break
    chain.append(bounds)
    unique: list[QRect] = [t for t in tables if t.contains(pos)]
    for r in chain:
        if r not in unique and not any(_alike(r, t) for t in unique if t in tables):
            unique.append(r)
    for r in boxes:  # 和已有的几乎一样时不重复，否则滚轮要多滚一下
        if r.contains(pos) and min(r.width(), r.height()) >= MIN_SIDE and not any(_alike(r, u) for u in unique):
            unique.append(r)
    return sorted(unique, key=lambda r: r.width() * r.height())
