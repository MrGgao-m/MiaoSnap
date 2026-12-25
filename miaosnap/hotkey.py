"""Windows 全局热键。用独立线程注册并收消息，不依赖 Qt 的消息循环。"""
from __future__ import annotations

import sys
import threading

from PySide6.QtCore import QObject, Signal

from .config import log

MODS = {"alt": 1, "ctrl": 2, "shift": 4, "win": 8}
MOD_NOREPEAT = 0x4000
KEYS = {"printscreen": 0x2C, "space": 0x20, "insert": 0x2D, "home": 0x24, "end": 0x23}
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012


def parse(text: str) -> tuple[int, int]:
    """'Ctrl+F1' -> (修饰键, 虚拟键码)，写法不对时抛 ValueError。"""
    *mods, key = [p.strip().lower() for p in text.split("+")]
    if any(m not in MODS for m in mods):
        raise ValueError(f"不认识的修饰键：{text}")
    mod = 0
    for m in mods:
        mod |= MODS[m]
    if key in KEYS:
        return mod, KEYS[key]
    if key[:1] == "f" and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return mod, 0x6F + int(key[1:])
    if len(key) == 1 and key.isascii() and key.isalnum():
        if not mod & ~MODS["shift"]:
            raise ValueError(f"单个字母或数字需要配合 Ctrl、Alt 或 Win：{text}")
        return mod, ord(key.upper())
    raise ValueError(f"不认识的按键：{text}")


class HotkeyManager(QObject):
    triggered = Signal(str)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: threading.Thread | None = None
        self._tid = 0

    def start(self, bindings: dict[str, str]) -> None:
        """bindings 为 动作 -> 热键；热键为空表示不启用。"""
        self.stop()
        parsed = []
        for action, text in bindings.items():
            if not text.strip():
                continue
            try:
                parsed.append((action, text, *parse(text)))
            except ValueError as e:
                self.failed.emit(str(e))
        if sys.platform != "win32":
            log.info("当前系统不支持全局热键，请用托盘菜单")
            return
        ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(parsed, ready), daemon=True)
        self._thread.start()
        ready.wait(2)

    def stop(self) -> None:
        if self._thread and self._thread.is_alive():
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._thread.join(2)
        self._thread = None

    def _loop(self, parsed, ready: threading.Event) -> None:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                       wintypes.UINT, wintypes.UINT]
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # 先建立消息队列，stop() 才能投递
        self._tid = ctypes.WinDLL("kernel32").GetCurrentThreadId()
        actions = {}
        for i, (action, text, mod, vk) in enumerate(parsed, 1):
            if user32.RegisterHotKey(None, i, mod | MOD_NOREPEAT, vk):
                actions[i] = action
            else:
                log.warning("热键注册失败 %s，错误码 %s", text, ctypes.get_last_error())
                self.failed.emit(f"热键 {text} 被其他程序占用，请在设置里更换")
        ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in actions:
                self.triggered.emit(actions[msg.wParam])
        for i in actions:
            user32.UnregisterHotKey(None, i)
