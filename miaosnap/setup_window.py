"""安装程序的窗口。安装包（zip）附在 exe 末尾。

静默安装：妙截-安装.exe --silent [--dir 文件夹] [--no-shortcuts] [--startup]，成功返回 0。
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget)

from . import __version__, autostart
from .install import EXE, NAME, InstallError, check_target, clean_env, default_dir, install, register, target_in
from .logo import app_icon, pixmap

STYLE = """
QWidget { background: #ffffff; color: #1f2329; font-size: 13px; %s }
#title { font-size: 20px; font-weight: 600; }
#muted { color: #8a919c; font-size: 12px; }
#error { color: #d9363e; }
QLineEdit { border: 1px solid #d5dae1; border-radius: 5px; padding: 7px 9px; }
QLineEdit:focus { border-color: #1a7fe8; }
QLineEdit:disabled { color: #8a919c; background: #f5f6f8; }
QPushButton { border: 1px solid #d5dae1; border-radius: 5px; padding: 7px 18px; }
QPushButton:hover { border-color: #1a7fe8; color: #1a7fe8; }
QPushButton:disabled { color: #b6bcc6; border-color: #e6e8ec; }
#link { border: none; padding: 0; color: #8a919c; font-size: 12px; }
#link:hover { color: #1a7fe8; text-decoration: underline; }
QPlainTextEdit { border: 1px solid #d5dae1; border-radius: 5px; padding: 6px; font-size: 12px; }
#primary { background: #1a7fe8; border-color: #1a7fe8; color: #ffffff; padding: 8px 20px; min-width: 64px; }
#primary:hover { background: #3390f0; }
#primary:disabled { background: #a9cdf5; border-color: #a9cdf5; color: #ffffff; }
QProgressBar { border: none; border-radius: 3px; background: #eef0f3; max-height: 6px; min-height: 6px; }
QProgressBar::chunk { border-radius: 3px; background: #1a7fe8; }
""" % ('font-family: "Microsoft YaHei UI", "Segoe UI";' if sys.platform == "win32" else "")


def license_text(package: Path) -> str:
    try:
        with zipfile.ZipFile(package) as z:
            return z.read(f"{NAME}/LICENSE.txt").decode("utf-8")
    except (OSError, KeyError, zipfile.BadZipFile):
        return "没有找到许可证文件，全文见 https://www.gnu.org/licenses/gpl-3.0.html"


class LicenseDialog(QDialog):
    def __init__(self, text: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle("许可证")
        self.resize(620, 460)
        note = QLabel("妙截（MiaoSnap）是自由软件，按 GNU 通用公共许可证第 3 版或更新的版本发布，不提供任何担保。\n"
                      "安装后，第三方组件的许可证见安装文件夹里的“第三方许可.txt”。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        self.view = QPlainTextEdit(text)
        self.view.setReadOnly(True)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.setSpacing(12)
        box.addWidget(note)
        box.addWidget(self.view, 1)
        box.addWidget(close, 0, Qt.AlignmentFlag.AlignRight)


class SetupWindow(QWidget):
    progress = Signal(int)
    finished = Signal(str)  # 空表示成功，否则是原因

    def __init__(self, package: Path) -> None:
        super().__init__()
        self.package, self.busy, self.done = package, False, False
        self.target = default_dir()
        self.setWindowTitle("安装妙截")
        self.setWindowIcon(app_icon())
        self.setStyleSheet(STYLE)
        self.setFixedWidth(500)
        icon = QLabel()
        icon.setPixmap(pixmap(48))
        self.title = QLabel("安装妙截")
        self.title.setObjectName("title")
        self.note = QLabel(f"截图、标注、提取文字、翻译　版本 {__version__}")
        self.note.setObjectName("muted")
        words = QVBoxLayout()
        words.setSpacing(4)
        words.addWidget(self.title)
        words.addWidget(self.note)
        head = QHBoxLayout()
        head.setSpacing(14)
        head.addWidget(icon)
        head.addLayout(words, 1)
        self.edit = QLineEdit(str(self.target))
        self.edit.textChanged.connect(lambda: self.say(""))
        self.browse = QPushButton("浏览")
        self.browse.clicked.connect(self._browse)
        where = QHBoxLayout()
        where.addWidget(self.edit, 1)
        where.addWidget(self.browse)
        self.desktop = QCheckBox("在桌面放快捷方式")
        self.desktop.setChecked(True)
        self.startup = QCheckBox("开机自动启动")
        self.startup.setChecked(autostart.enabled())  # 升级时保持原来的选择，第一次安装不勾
        self.license = QPushButton("许可证：GPL 3")
        self.license.setObjectName("link")
        self.license.setAutoDefault(False)
        self.license.setCursor(Qt.CursorShape.PointingHandCursor)
        self.license.clicked.connect(self.show_license)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        keep = self.bar.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.bar.setSizePolicy(keep)
        self.bar.hide()
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setMinimumHeight(34)
        self.close_btn, self.go = QPushButton("取消"), QPushButton("安装")
        self.go.setObjectName("primary")
        self.go.setDefault(True)
        self.close_btn.clicked.connect(self.close)
        self.go.clicked.connect(self.start)
        foot = QHBoxLayout()
        foot.addWidget(self.license)
        foot.addStretch(1)
        foot.addWidget(self.close_btn)
        foot.addWidget(self.go)
        box = QVBoxLayout(self)
        box.setContentsMargins(28, 26, 28, 22)
        box.setSpacing(10)
        box.addLayout(head)
        box.addSpacing(10)
        box.addWidget(QLabel("安装位置"))
        box.addLayout(where)
        ticks = QHBoxLayout()
        ticks.setSpacing(24)
        ticks.addWidget(self.desktop)
        ticks.addWidget(self.startup)
        ticks.addStretch(1)
        box.addLayout(ticks)
        box.addSpacing(6)
        box.addWidget(self.bar)
        box.addWidget(self.message)
        box.addLayout(foot)
        self.progress.connect(self.bar.setValue)
        self.finished.connect(self._finished)

    def say(self, text: str, error: bool = False) -> None:
        self.message.setObjectName("error" if error else "muted")
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)
        self.message.setText(text)

    def show_license(self) -> None:
        LicenseDialog(license_text(self.package), self).exec()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择安装位置", str(Path(self.edit.text()).parent))
        if folder:
            self.edit.setText(str(target_in(folder)))

    def _lock(self, on: bool) -> None:
        self.busy = on
        for w in (self.edit, self.browse, self.desktop, self.startup, self.go, self.close_btn):
            w.setEnabled(not on)
        self.bar.setVisible(on)

    def start(self) -> None:
        if self.done:
            launch(self.target)
            self.close()
            return
        self.target = target_in(self.edit.text().strip())
        self.edit.setText(str(self.target))
        try:
            check_target(self.target)
        except InstallError as e:
            self.say(str(e), True)
            return
        self._lock(True)
        self.say("正在安装…")
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        try:
            install(self.package, self.target, lambda n, total: self.progress.emit(int(n * 1000 / max(total, 1))))
        except InstallError as e:
            self.finished.emit(str(e))
        except Exception as e:
            self.finished.emit(f"安装失败（{type(e).__name__}: {e}）")
        else:
            self.finished.emit("")

    def _finished(self, problem: str) -> None:
        self._lock(False)
        if problem:
            self.say(problem, True)
            return
        self.done = True
        try:
            register(self.target, self.desktop.isChecked(), self.startup.isChecked())
            self.say("程序在任务栏右侧的托盘里运行，按 F1 截图。")
        except Exception as e:
            self.say(f"程序已装好，但快捷方式或开机启动没有设置成功（{e}）。可以直接运行 {self.target / EXE}", True)
        self.title.setText("安装完成")
        self.edit.setEnabled(False)
        self.browse.setEnabled(False)
        self.desktop.setEnabled(False)
        self.startup.setEnabled(False)
        self.close_btn.setText("关闭")
        self.go.setText("立即运行")

    def closeEvent(self, event) -> None:
        if self.busy:
            event.ignore()  # 正在替换文件，不能中断


def launch(target: Path) -> None:
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)  # 否则新程序会从安装程序的临时目录加载组件
    subprocess.Popen([str(target / EXE)], cwd=str(target), env=clean_env(), close_fds=True)


def silent(package: Path, args: list[str]) -> int:
    log = Path(tempfile.gettempdir()) / "MiaoSnap-install.log"
    start = time.perf_counter()
    with log.open("a", encoding="utf-8") as f:
        def say(text: str) -> None:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text}（{time.perf_counter() - start:.1f}s）\n")
            f.flush()
        try:
            target = Path(args[args.index("--dir") + 1]) if "--dir" in args else default_dir()
            say(f"开始安装 {__version__} 到 {target}")
            check_target(target)
            install(package, target)
            say("文件已写入")
            if "--no-shortcuts" not in args:
                register(target, startup=True if "--startup" in args else None)
                say("快捷方式已建好")
        except Exception as e:
            say(f"失败：{type(e).__name__}: {e}")
            return 1
        say("完成")
    return 0


def main() -> int:
    package = Path(sys.executable)
    app = QApplication(sys.argv[:1])
    if "--silent" in sys.argv:
        return silent(package, sys.argv[1:])
    if not zipfile.is_zipfile(package):
        QMessageBox.warning(None, "安装妙截", "安装包不完整，可能没有下载完，请重新获取。")
        return 1
    window = SetupWindow(package)
    window.show()
    return app.exec()
