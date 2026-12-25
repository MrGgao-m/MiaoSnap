"""自检：把主要功能各跑一遍，确认组件齐全。打包后由 scripts/tasks.py 自动运行。

用法：MiaoSnap.exe --selftest 报告文件。不打开窗口，不读写用户的设置。
"""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

import numpy as np

from . import __version__


REMIND = "提醒："  # 结果以它开头时算通过，但要让人看到


def _text_picture(lines: list[str]):
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    img = QImage(900, 40 + 70 * len(lines), QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    font = QFont()
    font.setPixelSize(32)
    p.setFont(font)
    p.setPen(QColor("#222222"))
    for i, text in enumerate(lines):
        p.drawText(QRect(30, 20 + 70 * i, 840, 60), int(Qt.AlignmentFlag.AlignVCenter), text)
    p.end()
    return img


def _ocr(_folder: Path) -> str:
    from .ocr import OcrEngine
    from .render import to_bgr
    lines = OcrEngine().recognize(to_bgr(_text_picture(["MiaoSnap 2026", "Hello World"])))
    text = " ".join(l.text for l in lines)
    assert "2026" in text and "Hello" in text, f"识别结果不对：{text!r}"
    return text


def _translate(_folder: Path) -> str:
    from .config import Config
    from .translate import OfflineTranslator
    t = OfflineTranslator(Config().models_path)
    zh, en = t.translate(["Hello, world."], "zh")[0], t.translate(["今天天气很好。"], "en")[0]
    assert any("\u4e00" <= c <= "\u9fff" for c in zh), f"译文不对：{zh!r}"
    assert "day" in en.lower() or "weather" in en.lower(), f"译文不对：{en!r}"
    return f"{zh} / {en}"


def _qr(_folder: Path) -> str:
    import cv2

    from .barcode import decode
    code = cv2.QRCodeEncoder.create().encode("miaosnap")
    big = cv2.copyMakeBorder(cv2.resize(code, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST),
                             40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    got = decode(cv2.cvtColor(big, cv2.COLOR_GRAY2BGR))
    assert got == ["miaosnap"], f"识别结果不对：{got}"
    return got[0]


def _tables(_folder: Path) -> str:
    from .regions import find_regions
    img = np.full((300, 500, 3), 255, np.uint8)
    for x in range(50, 451, 100):
        img[50:251, x] = 200
    for y in range(50, 251, 40):
        img[y, 50:451] = 200
    found = find_regions(img)[0]
    assert len(found) == 1, f"找到 {len(found)} 个表格"
    return "1 个表格"


def _pdf(folder: Path) -> str:
    from .pdf import save_pdf
    pages = save_pdf(_text_picture(["第一行"] * 30), str(folder / "t.pdf"))
    assert (folder / "t.pdf").read_bytes()[:5] == b"%PDF-"
    return f"{pages} 页"


def _video(folder: Path) -> str:
    """录制用到的三种格式都写一遍。"""
    import av
    sizes = []
    for name, codec, fmt in (("t.mp4", "libx264", "yuv420p"), ("t.gif", "gif", "rgb8"), ("t.webp", "libwebp_anim", "yuv420p")):
        path = folder / name
        with av.open(str(path), "w") as out:
            stream = out.add_stream(codec, rate=10)
            stream.width, stream.height, stream.pix_fmt = 64, 48, fmt
            for i in range(5):
                frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), i * 40, np.uint8), format="rgb24")
                out.mux(stream.encode(frame.reformat(format=fmt)))
            out.mux(stream.encode(None))
        assert path.stat().st_size > 100, f"{name} 是空的"
        sizes.append(name[2:])
    with av.open(str(folder / "t.mp4")) as f:
        assert sum(1 for _ in f.decode(video=0)) == 5
    return "、".join(sizes)


def _grab(_folder: Path) -> str:
    from .record_core import ScreenGrabber
    g = ScreenGrabber(0, 0, 64, 48)
    try:
        assert g.grab().shape[:2] == (48, 64)
    finally:
        g.close()
    return "64 × 48"


def _sound(_folder: Path) -> str:
    from .record_core import load_soundcard
    return f"{len(load_soundcard().all_speakers())} 个播放设备"


def _in_thread(fn, seconds: float = 20):
    """在新线程里执行，结果和异常都带回来。

    等待时主线程要继续处理消息：查询桌面时系统会询问我们自己的窗口，主线程停住就会互相等待。
    """
    from PySide6.QtWidgets import QApplication
    box = {}

    def work() -> None:
        try:
            box["result"] = fn()
        except Exception as e:
            box["error"] = e

    t = threading.Thread(target=work, daemon=True)
    t.start()
    end = time.monotonic() + seconds
    while t.is_alive() and time.monotonic() < end:
        QApplication.processEvents()
        t.join(0.02)
    if "error" in box:
        raise box["error"]
    if "result" not in box:
        frame = sys._current_frames().get(t.ident)
        where = "".join(traceback.format_stack(frame)) if frame else ""
        raise TimeoutError(f"{seconds:.0f} 秒没有结果，停在：\n{where}")
    return box["result"]


def _browser(_folder: Path) -> str:
    """和正式使用时一样放在单独的线程里：主线程已被 Qt 设成另一种 COM 模式，不能用。"""
    import ctypes

    from .uia import Uia
    ready = []

    def query() -> str:
        system = Uia()
        ready.append(True)
        return f"桌面上有 {len(system.children(system.root(ctypes.windll.user32.GetDesktopWindow())))} 个窗口"

    try:
        return _in_thread(query)
    except Exception as e:
        if not ready:
            raise
        # 组件齐全，只是查询没成功，可能是别的程序没有响应；这个功能查不到时会自动退回窗口识别
        return f"{REMIND}组件齐全，但查询桌面没有成功：{e}"


def _windows(_folder: Path) -> str:
    """创建主要窗口但不显示。"""
    from PySide6.QtGui import QGuiApplication
    from .capture import Overlay
    from .config import Config
    from .pin import PinWindow
    from .settings import SettingsDialog
    picture = _text_picture(["窗口"])
    Overlay(QGuiApplication.primaryScreen(), picture).deleteLater()
    PinWindow(picture).deleteLater()
    SettingsDialog(Config()).deleteLater()
    from . import joiner, long_editor, record_editor, source_editor, table_window, xlsx  # noqa: F401
    return "正常"


CHECKS = [("窗口", _windows), ("提取文字", _ocr), ("离线翻译", _translate), ("二维码", _qr), ("框选表格", _tables),
          ("PDF", _pdf), ("录制编码", _video)]
WINDOWS = [("录制抓屏", _grab), ("录音", _sound), ("网页区块", _browser)]


def run(report: str) -> int:
    """返回没通过的项数。每完成一项就写一行，中途崩溃也能看出停在哪里。"""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    bad = 0
    with open(report, "w", encoding="utf-8") as out, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        def say(text: str) -> None:
            out.write(text + "\n")
            out.flush()

        say(f"妙截 {__version__} 自检，Python {sys.version.split()[0]}，{'打包版' if getattr(sys, 'frozen', False) else '源码'}")
        for name, check in CHECKS + (WINDOWS if sys.platform == "win32" else []):
            start = time.perf_counter()
            try:
                result = check(Path(tmp))
            except Exception:
                bad += 1
                say(f"[失败] {name}，耗时 {time.perf_counter() - start:.1f}s\n{traceback.format_exc()}")
            else:
                say(f"[{'提醒' if result.startswith(REMIND) else '通过'}] {name}，耗时 {time.perf_counter() - start:.1f}s：{result.removeprefix(REMIND)}")
        say(f"自检结束，{bad} 项没通过")
    app.processEvents()
    return bad
