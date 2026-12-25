"""安装、升级和卸载。安装程序和装好的程序共用，只依赖标准库和 Qt。

只处理 PARTS 列出的几项，文件夹里用户自己的文件不会动。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from . import __version__

NAME = "MiaoSnap"  # 文件夹、exe 和注册表用
TITLE = "妙截"  # 给用户看的
EXE = NAME + (".exe" if os.name == "nt" else "")
MARK = ".miaosnap"  # 有这个文件说明是安装程序装的
PARTS = (EXE, "_internal", "models", "使用说明.txt", "第三方许可.txt", "LICENSE.txt", MARK)
PATIENCE = 15  # 文件被占用时最多等几秒
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + NAME


class InstallError(Exception):
    """说明可以直接给用户看。"""


def default_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) / "Programs" if base else Path.home() / ".local" / "share") / NAME


def target_in(folder: str) -> Path:
    """用户选的是上级文件夹时，在里面建一个 MiaoSnap。"""
    path = Path(folder)
    return path if path.name.lower() == NAME.lower() else path / NAME


def running(target: Path) -> bool:
    """程序开着时，Windows 不允许改写它的 exe。"""
    exe = target / EXE
    if not exe.exists():
        return False
    try:
        with exe.open("r+b"):
            return False
    except OSError:
        return True


def check_target(target: Path, need: int = 0) -> None:
    if not target.is_absolute():
        raise InstallError("请填写完整的文件夹路径，例如 D:\\MiaoSnap")
    if target.exists() and not target.is_dir():
        raise InstallError("这个位置有一个同名的文件，请换一个文件夹")
    if target.is_dir() and any(target.iterdir()) and not (target / EXE).exists() and not (target / MARK).exists():
        raise InstallError("这个文件夹里有其他文件，请换一个文件夹")
    if running(target):
        raise InstallError("妙截正在运行，请先右键托盘图标退出，再重试")
    place = target
    while not place.exists() and place != place.parent:
        place = place.parent
    if not place.exists():
        raise InstallError("找不到这个磁盘，请换一个文件夹")
    if need and shutil.disk_usage(place).free < need * 1.1:
        raise InstallError(f"磁盘空间不够，至少需要 {need / 1e6:.0f} MB")


def _members(z: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, Path]]:
    out = []
    for info in z.infolist():
        parts = PurePosixPath(info.filename).parts
        if info.is_dir():
            continue
        if len(parts) < 2 or parts[0] != NAME or parts[1] not in PARTS or ".." in parts:
            raise InstallError("安装包已损坏，请重新获取")
        out.append((info, Path(*parts[1:])))
    return out


def install(package: Path, target: Path, progress=lambda done, total: None) -> None:
    """先全部解压好再替换，中途失败时保留原来的版本。"""
    new, old = target / ".new", target / ".old"
    try:
        with zipfile.ZipFile(package) as z:
            members = _members(z)
            total = sum(info.file_size for info, _ in members)
            check_target(target, total)
            for leftover in (new, old):
                shutil.rmtree(leftover, ignore_errors=True)
            target.mkdir(parents=True, exist_ok=True)
            done = 0
            for info, name in members:
                to = new / name
                to.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, to.open("wb") as dst:  # 读完时会核对校验值
                    shutil.copyfileobj(src, dst, 1 << 20)
                if os.name != "nt" and name == Path(EXE):
                    to.chmod(0o755)
                done += info.file_size
                progress(done, total)
        (new / MARK).write_text(__version__, "utf-8")
        _swap(target, new, old)
    except (zipfile.BadZipFile, zlib.error, EOFError):
        raise InstallError("安装包已损坏，请重新获取") from None
    except PermissionError as e:
        raise InstallError(f"没有权限写入，或文件正被占用：{e.filename or target}") from None
    except OSError as e:
        raise InstallError(f"写入失败：{e.strerror or e}") from None
    finally:
        shutil.rmtree(new, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)


def _rename(a: Path, b: Path) -> None:
    """杀毒软件扫描刚写入的文件时，Windows 会暂时拒绝改名，等一等再试。"""
    end = time.monotonic() + PATIENCE
    while True:
        try:
            a.rename(b)
            return
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.3)


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def _swap(target: Path, new: Path, old: Path) -> None:
    old.mkdir()
    kept: list[str] = []  # 已经挪到 old 里的
    placed: list[str] = []  # 新版本已经放好（或放了一部分）的
    try:
        for part in PARTS:
            if (target / part).exists():
                _rename(target / part, old / part)
                kept.append(part)
        for part in PARTS:
            source = new / part
            if not source.exists():
                continue
            placed.append(part)
            try:
                _rename(source, target / part)
            except PermissionError:  # 一直被别的程序占着：读取通常是允许的，改用复制
                if source.is_dir():
                    shutil.copytree(source, target / part, dirs_exist_ok=True)
                else:
                    shutil.copy2(source, target / part)
    except (OSError, shutil.Error) as e:
        for part in placed:
            _remove(target / part)
        for part in kept:
            _rename(old / part, target / part)
        if isinstance(e, shutil.Error):  # copytree 把每个文件的错误合在一起
            raise PermissionError(13, "复制失败", str(target)) from e
        raise


# ---- 快捷方式和注册表 ----
def _links() -> tuple[Path, Path]:
    from PySide6.QtCore import QStandardPaths
    places = QStandardPaths.StandardLocation
    return tuple(Path(QStandardPaths.writableLocation(p)) / f"{TITLE}.lnk"
                 for p in (places.DesktopLocation, places.ApplicationsLocation))


def register(target: Path, desktop: bool = True, startup: bool | None = None) -> None:
    """建快捷方式，并登记到“已安装的应用”。startup 为 None 时不改动原来的开机启动设置。"""
    if sys.platform != "win32":
        return
    import winreg

    from PySide6.QtCore import QFile
    exe = target / EXE
    wide, menu = _links()
    for link in ([wide] if desktop else []) + [menu]:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.unlink(missing_ok=True)
        if not QFile.link(str(exe), str(link)):
            raise InstallError(f"快捷方式创建失败：{link}")
    size = sum(p.stat().st_size for p in target.rglob("*") if p.is_file()) // 1024
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        for name, value in (("DisplayName", f"{TITLE} {NAME}"), ("DisplayVersion", __version__), ("DisplayIcon", str(exe)),
                            ("Publisher", NAME), ("InstallLocation", str(target)),
                            ("UninstallString", f'"{exe}" --uninstall')):
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        for name, value in (("EstimatedSize", size), ("NoModify", 1), ("NoRepair", 1)):
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, value)
    if startup is not None:
        from . import autostart
        autostart.set_enabled(startup, exe)


def unregister() -> None:
    if sys.platform != "win32":
        return
    import winreg

    from . import autostart
    for link in _links():
        link.unlink(missing_ok=True)
    try:
        autostart.set_enabled(False)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass


def removal_script(target: Path) -> str:
    """等程序退出后删除它自己。只删 PARTS，最后的 rd 不带 /s，文件夹里还有别的文件时会保留。"""
    lines = ["@echo off", "chcp 65001 >nul", "ping -n 3 127.0.0.1 >nul", "for /l %%i in (1,1,15) do ("]
    exe = str(target / EXE).replace("%", "%%")
    lines += [f'  if exist "{exe}" (', f'    del /f /q "{exe}" >nul 2>nul', f'    if exist "{exe}" ping -n 2 127.0.0.1 >nul', "  )", ")",
              f'if exist "{exe}" exit /b 1']
    for part in PARTS[1:]:
        path = str(target / part).replace("%", "%%")
        lines.append(f'rd /s /q "{path}" 2>nul' if part in ("_internal", "models") else f'del /f /q "{path}" 2>nul')
    lines += [f'rd "{str(target).replace("%", "%%")}" 2>nul', 'del "%~f0"']
    return "\r\n".join(lines) + "\r\n"


def clean_env() -> dict[str, str]:
    """启动另一个打包程序时，不能让它以为自己是当前程序的子进程。"""
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def installed() -> bool:
    """当前运行的是不是用安装程序装的。"""
    return bool(getattr(sys, "frozen", False)) and (Path(sys.executable).parent / MARK).exists()


def still_open(wait: int = 100) -> bool:
    """程序是否还开着，最多等 wait 毫秒。"""
    from PySide6.QtCore import QLockFile

    from .config import home_dir
    home_dir().mkdir(parents=True, exist_ok=True)  # 装好后从没运行过时还没有这个文件夹
    lock = QLockFile(str(home_dir() / "app.lock"))
    return not lock.tryLock(wait) and lock.error() == QLockFile.LockError.LockFailedError


def start_removal(target: Path) -> None:
    fd, name = tempfile.mkstemp(prefix="miaosnap_", suffix=".bat")
    with os.fdopen(fd, "wb") as f:
        f.write(removal_script(target).encode("utf-8"))
    subprocess.Popen(["cmd", "/c", name], cwd=tempfile.gettempdir(), env=clean_env(),
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


ASK = "确定要卸载妙截吗？\n截图文件和设置会保留。"


def uninstall(args: list[str]) -> int:
    """在装好的程序里运行：MiaoSnap.exe --uninstall [--yes] [--no-shortcuts]。

    --yes 不再询问；--no-shortcuts 不动快捷方式和注册表，打包时试卸载用。
    """
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication(sys.argv[:1])  # noqa: F841
    quiet = "--yes" in args

    def say(text: str) -> None:
        if not quiet:
            QMessageBox.information(None, TITLE, text)

    if not installed():
        say("这个文件夹不是用安装程序装的，直接删除文件夹就行。")
        return 1
    if not quiet and QMessageBox.question(None, "卸载妙截", ASK) != QMessageBox.StandardButton.Yes:
        return 1
    if still_open(10000 if quiet else 100):
        QMessageBox.information(None, TITLE, "妙截正在运行，请先右键托盘图标退出，再卸载。")
        return 1
    if "--no-shortcuts" not in args:
        unregister()
    start_removal(Path(sys.executable).parent)
    return 0
