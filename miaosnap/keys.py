"""截图时选工具用的单键快捷键。"""
from __future__ import annotations

DEFAULTS = {"rect": "1", "ellipse": "2", "arrow": "3", "line": "4", "pen": "5", "marker": "6", "text": "7",
            "number": "8", "mosaic": "9", "spotlight": "0", "magnify": "G", "eraser": "E",
            "watermark": "W", "redact": "D", "beauty": "M",
            "translate": "T", "ocr": "O", "table": "B", "qr": "Q", "pin": "P", "long": "L", "record": "V",
            "save": "", "copy": ""}


def valid(key: str) -> bool:
    return len(key) == 1 and key.isascii() and (key.isdigit() or key.isupper())


def parse_keys(text: str) -> dict[str, str]:
    """'rect=1,arrow=' -> 名称到按键，空表示不用快捷键。没写到的用默认值，和已用的重复时留空。"""
    out: dict[str, str] = {}
    for part in text.split(","):
        name, sep, key = part.partition("=")
        if sep and name in DEFAULTS and (not key or valid(key) and key not in out.values()):
            out[name] = key
    for name, key in DEFAULTS.items():
        if name not in out:
            out[name] = "" if key in out.values() else key
    return out


def dump_keys(keys: dict[str, str]) -> str:
    """和默认一样时存空值，以后默认值有调整也能跟上。"""
    return "" if keys == DEFAULTS else ",".join(f"{name}={keys[name]}" for name in DEFAULTS)


def key_name(event) -> str:
    """按下的是单个字母或数字时返回它，带 Ctrl 等修饰键时不算。"""
    from PySide6.QtCore import Qt
    if event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
        return ""
    code = event.key()
    return chr(code) if 0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A else ""
