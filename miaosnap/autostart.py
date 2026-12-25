"""开机自动启动，写在当前用户的注册表里，不需要管理员权限。"""
from __future__ import annotations

import sys
from pathlib import Path

from .config import app_dir

KEY, NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "MiaoSnap"


def supported() -> bool:
    return sys.platform == "win32"


def command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    return f'"{windowless if windowless.exists() else python}" "{app_dir() / "scripts" / "entry.py"}"'


def enabled() -> bool:
    if not supported():
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return bool(winreg.QueryValueEx(key, NAME)[0])
    except OSError:
        return False


def set_enabled(on: bool, exe: Path | None = None) -> None:
    """失败时抛出 OSError。exe 是要启动的程序，不填表示当前程序。"""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, KEY) as key:
        if on:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, f'"{exe}"' if exe else command())
        else:
            try:
                winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass
