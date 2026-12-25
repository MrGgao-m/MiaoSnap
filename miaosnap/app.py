"""托盘程序：把热键、截图、贴图、OCR 和翻译串起来。"""
from __future__ import annotations

import importlib.util
import faulthandler
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from datetime import datetime
from math import ceil
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QPoint, QPointF, QRect, QRectF, QSizeF, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QImage, QPainter
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QMessageBox,
                               QSystemTrayIcon)

from . import autostart
from .annotate import bake, compose, make_stamp, stamp_image, Watermark
from .capture import CaptureSession, Overlay
from .beauty import Beauty
from .areas import MOST, Area, find_screen, load_areas, make_area
from .config import Config, home_dir, log, setup_logging, timed
from .install import clean_env
from .keys import parse_keys
from .logo import app_icon
from .history import History
from .hotkey import HotkeyManager
from .menu import RED, Menu
from .ocr import Block, OcrEngine
from .pdf import save_pdf
from .pin import PinWindow
from .render import to_bgr
from .record_core import clean_leftovers
from .recorder import Countdown, LongShot, RegionTool, ScreenRecorder
from .settings import SettingsDialog
from .translate import make_translator
from .worker import cancel_all, ocr_and_translate, ocr_blocks, retranslate, submit


def text_image(text: str) -> QImage:
    """把剪贴板文字画成便签图。"""
    dpr = QApplication.primaryScreen().devicePixelRatio()
    font = QFont()
    font.setPixelSize(15)
    flags = int(Qt.TextFlag.TextWordWrap | Qt.TextFlag.TextExpandTabs)
    probe = QPainter()
    canvas = QImage(1, 1, QImage.Format.Format_ARGB32)
    probe.begin(canvas)
    probe.setFont(font)
    box = probe.boundingRect(QRect(0, 0, 600, 4000), flags, text)
    probe.end()
    height = min(box.height(), 4000)
    img = QImage(int((box.width() + 24) * dpr), int((height + 20) * dpr),
                 QImage.Format.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(dpr)
    img.fill(QColor("#fffbe6"))
    p = QPainter(img)
    p.setFont(font)
    p.setPen(QColor("#222222"))
    p.drawText(QRect(12, 10, box.width() + 2, height), flags, text)
    p.end()
    return img


def parse_sizes(text: str) -> list[tuple[int, int]]:
    found = [tuple(map(int, part.split("x"))) for part in text.split(",") if re.fullmatch(r"[1-9]\d{0,4}x[1-9]\d{0,4}", part)]
    return found[:6]


def flat(image: QImage) -> QImage:
    """透明部分填成白色，JPEG 和 PDF 用。"""
    if not image.hasAlphaChannel():
        return image
    out = QImage(image.size(), QImage.Format.Format_RGB32)
    out.setDevicePixelRatio(image.devicePixelRatio())
    out.fill(Qt.GlobalColor.white)
    p = QPainter(out)
    p.drawImage(0, 0, image)
    p.end()
    return out


class Controller(QObject):
    def __init__(self, cfg: Config) -> None:
        super().__init__()
        self.cfg = cfg
        self.ocr = Overlay.ocr = OcrEngine()
        Overlay.redact_off, Overlay.redact_words = set(filter(None, cfg.redact_off.split(","))), cfg.redact_words
        Overlay.save_redact = self._remember_redact
        Overlay.beauty, Overlay.save_beauty = Beauty.load(cfg.beauty), self._remember_beauty
        Overlay.sizes, Overlay.save_sizes = parse_sizes(cfg.sizes), self._remember_sizes
        Overlay.layout_marks, Overlay.layout_actions = cfg.toolbar_marks, cfg.toolbar_actions
        Overlay.keys, Overlay.save_area = parse_keys(cfg.tool_keys), self._remember_area
        CaptureSession.web_blocks = cfg.web_blocks
        self.translator = make_translator(cfg)
        self.jobs: dict[PinWindow, object] = {}  # 贴图上最近一次识别或翻译
        self.pins: list[PinWindow] = []
        self.told_hidden = False
        self.closed_pins: deque[dict] = deque(maxlen=10)
        self.history = History()
        self.tables: list = []  # 打开着的表格窗口
        self.annotator: Overlay | None = None  # 正在给贴图做标注
        self.session: CaptureSession | None = None
        self.dialog: SettingsDialog | None = None
        self.recorder: RegionTool | None = None
        self.editor = None  # 录制后的回放窗口
        self.joiner = None  # 图片拼接窗口
        self.source_editors: dict = {}  # 贴图 -> 修改原文的窗口
        self.long_editors: list = []  # 打开着的长截图裁剪窗口
        self.countdown: Countdown | None = None
        self.delay_until = 0.0
        self.save_later = QTimer(self)
        self.save_later.setSingleShot(True)
        self.save_later.setInterval(500)
        self.save_later.timeout.connect(lambda: self.cfg.save())
        self.delay_timer = QTimer(self)
        self.delay_timer.setInterval(80)
        self.delay_timer.timeout.connect(self._tick_delay)
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.menu = Menu()
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._tray_clicked)
        self.tray.show()
        self.hotkeys = HotkeyManager(self)
        self.hotkeys.triggered.connect(self._hotkey)
        self.hotkeys.failed.connect(self.notify)
        self.bind_hotkeys()

    def _fill_menu(self) -> None:
        """托盘菜单，右侧显示当前的快捷键。"""
        c, m = self.cfg, self.menu
        m.clear()
        m.add("crop", "截图", lambda: self.capture(), c.hotkey_capture)
        m.add("translate", "截图翻译", lambda: self.capture("translate"), c.hotkey_translate)
        m.add("clock", "延时截图", self.capture_later, c.hotkey_delay)
        areas = load_areas(c.areas)
        if areas:
            sub = m.submenu("light_rect", "固定区域")
            for area in areas:
                sub.add("crop", area.name.replace("&", "&&"), lambda a=area: QTimer.singleShot(250, self, lambda: self.capture_area(a)), area.hotkey)
        m.addSeparator()
        m.add("pin", "把剪贴板贴到屏幕", self.pin_clipboard, c.hotkey_pin)
        m.add("undo", "恢复最近关闭的贴图", self.restore_closed, c.hotkey_restore)
        self.hide_action = m.add("eye", "", self.toggle_pins, c.hotkey_hide)
        self._sync_hide()
        m.add("join", "拼接图片…", self.open_joiner)
        m.add("mouse", "取消所有鼠标穿透", self.restore_pins)
        m.add("cancel", "关闭所有贴图", self.close_pins)
        m.addSeparator()
        m.add("trash", "清除截图和贴图历史", self.clear_history)
        m.add("gear", "设置…", self.open_settings)
        m.add("exit", "退出", QApplication.quit, color=RED)

    def bind_hotkeys(self) -> None:
        self._fill_menu()
        c = self.cfg
        self.hotkeys.start({"capture": c.hotkey_capture, "pin": c.hotkey_pin,
                            "translate": c.hotkey_translate, "restore": c.hotkey_restore,
                            "delay": c.hotkey_delay, "hide": c.hotkey_hide,
                            **{f"area:{i}": a.hotkey for i, a in enumerate(load_areas(c.areas))}})
        self.tray.setToolTip(f"妙截　截图 {c.hotkey_capture}　截图翻译 {c.hotkey_translate}"
                             f"　贴图 {c.hotkey_pin}")

    def notify(self, text: str) -> None:
        self.tray.showMessage("妙截", text, QSystemTrayIcon.MessageIcon.Information, 4000)

    def _hotkey(self, action: str) -> None:
        if action.startswith("area:"):
            areas, i = load_areas(self.cfg.areas), int(action[5:])
            if i < len(areas):
                self.capture_area(areas[i])
            return
        {"capture": self.capture, "pin": self.pin_clipboard, "restore": self.restore_closed,
         "hide": self.toggle_pins, "delay": self.capture_later,
         "translate": lambda: self.capture("translate")}[action]()

    def _tray_clicked(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.capture()

    # ---- 截图 ----
    def capture(self, quick: str = "") -> None:
        if self.session or self.dialog or self.annotator:
            return
        mark = self._watermark()
        self.session = CaptureSession(quick, self, mark, self.history)
        self.session.mark_changed.connect(lambda: self._remember_mark(mark))
        self.session.finished.connect(self.on_captured)
        self.session.closed.connect(self._session_closed)
        self.session.show()

    def _remember_area(self, screen, size: tuple[int, int], rect: QRect) -> str:
        areas = load_areas(self.cfg.areas)
        same = next((a for a in areas if a.rect == [rect.x(), rect.y(), rect.width(), rect.height()]
                     and a.size == list(size) and a.screen == screen.name()), None)
        if same:
            return f"这个区域已经记住了，名字是“{same.name}”"
        if len(areas) >= MOST:
            return f"最多记住 {MOST} 个区域，请先在设置的“固定区域”里删掉不用的"
        area = make_area(screen, size, rect, areas)
        self.cfg.areas = [a.dump() for a in [*areas, area]]
        self.cfg.save()
        self.bind_hotkeys()
        return f"已记住“{area.name}”，以后按 {area.hotkey} 直接截取并复制。名字、快捷键和用途在设置里改"

    def capture_area(self, area: Area) -> None:
        """不用框选，直接截取记住的区域。"""
        if self.session or self.dialog or self.annotator:
            return
        screen = find_screen(area)
        if screen is None:
            self.notify(f"没有找到“{area.name}”所在的屏幕，可能是分辨率变了，请重新框选并记住")
            return
        if area.action == "edit":
            self.capture()
            overlay = next((o for o in self.session.overlays if o.home is screen), None) if self.session else None
            if overlay:
                overlay.select_pixels(QRect(*area.rect))
                overlay.activateWindow()
                overlay.setFocus()
            return
        with timed("截取固定区域"):
            shot = screen.grabWindow(0).toImage()
        if shot.isNull():
            self.notify("截图失败，请再试一次")
            return
        k = shot.devicePixelRatio()
        where = area.local(k)
        image = compose(shot, where, [], self._watermark())
        place = where.toRect().translated(screen.geometry().topLeft())
        self.history.add(shot, where.toRect(), [])
        if Overlay.beauty.on and area.action in ("copy", "quicksave", "pin"):
            image, m = Overlay.beauty.apply(image), Overlay.beauty.margin
            place.adjust(-m, -m, m, m)
        if area.action == "quicksave":
            self.quick_save(image, name=area.file_name)
            return
        self.on_captured(area.action, image, place)
        if area.action == "copy":
            self.notify(f"已复制“{area.name}”，{image.width()} × {image.height()}")

    def capture_later(self) -> None:
        """倒计时后截图。倒计时不抢焦点，打开的菜单不会消失；倒计时中再按一次取消。"""
        if self.delay_timer.isActive():
            self._end_delay()
            return
        if self.session or self.dialog or self.annotator:
            return
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.countdown = Countdown(QRect(area.right() - 150, area.bottom() - 150, 140, 140))
        self.delay_until = time.monotonic() + self.cfg.delay_seconds
        self.countdown.text = str(self.cfg.delay_seconds)
        self.countdown.show()
        self.delay_timer.start()

    def _tick_delay(self) -> None:
        left = self.delay_until - time.monotonic()
        if left <= 0:
            self._end_delay()
            self.capture()
            return
        if left <= 0.2:
            self.countdown.hide()  # 提前消失，不会被截进去
        self.countdown.text = str(ceil(left))
        self.countdown.update()

    def _end_delay(self) -> None:
        self.delay_timer.stop()
        if self.countdown:
            self.countdown.close()
            self.countdown.deleteLater()
            self.countdown = None

    def _remember_redact(self, off: set[str], words: str) -> None:
        self.cfg.redact_off, self.cfg.redact_words = ",".join(sorted(off)), words
        self.cfg.save()

    def _remember_beauty(self, beauty: Beauty) -> None:
        self.cfg.beauty = beauty.dump()
        self.save_later.start()  # 拖动滑块时变化很快，停下来再写文件

    def _remember_sizes(self, sizes: list[tuple[int, int]]) -> None:
        self.cfg.sizes = ",".join(f"{w}x{h}" for w, h in sizes)
        self.cfg.save()

    def _remember_mark(self, mark: Watermark) -> None:
        self.cfg.watermark_on, self.cfg.watermark_text = mark.on, mark.text
        self.cfg.save()

    def _session_closed(self) -> None:
        if self.session:
            self.session.deleteLater()
            self.session = None

    def on_captured(self, action: str, image: QImage, rect: QRect) -> None:
        log.info("截图完成：%s %dx%d", action, image.width(), image.height())
        if self.cfg.auto_save and action in ("copy", "pin"):
            self.quick_save(image, quiet=True)
        if action == "copy":
            QApplication.clipboard().setImage(image)
        elif action == "save":
            self.save_image(image)
        elif action == "quicksave":
            self.quick_save(image)
        elif action == "table":
            self.open_table(image)
        elif action == "qr":
            self.qr_pin(self.add_pin(image, rect.topLeft()))
        elif action == "pin":
            self.add_pin(image, rect.topLeft())
        elif action == "translate":
            self.translate_pin(self.add_pin(image, rect.topLeft()))
        elif action == "ocr":
            self.ocr_pin(self.add_pin(image, rect.topLeft()))
        elif action in ("long", "record"):
            self.start_recorder(action, rect)

    # ---- 长截图和录制 ----
    def start_recorder(self, kind: str, rect: QRect) -> None:
        if self.recorder:
            self.notify("请先结束正在进行的长截图或录制")
            return
        if kind == "long":
            tool = LongShot(rect, self)
            tool.finished.connect(self.on_long_shot)
            tool.crop_requested.connect(self.crop_long_shot)
        else:
            if self.editor:
                self.notify("请先处理上一次的录制")
                self.editor.activateWindow()
                return
            tool = self.make_recorder(rect)
            if tool is None:
                return
        self.recorder = tool
        tool.closed.connect(self._recorder_closed)
        # 等截图遮罩完全消失，否则第一帧会拍到它
        QTimer.singleShot(250, tool, tool.show)

    def _recorder_closed(self) -> None:
        if self.recorder:
            self.recorder.deleteLater()
            self.recorder = None

    def crop_long_shot(self, image, across: bool, dpr: float) -> None:
        from .long_editor import LongEditor
        window = LongEditor(image, across, dpr)
        window.finished.connect(self.on_long_shot)
        window.closed.connect(lambda: self.long_editors.remove(window) if window in self.long_editors else None)
        self.long_editors.append(window)
        window.show()
        window.raise_()
        window.activateWindow()

    def on_long_shot(self, action: str, image: QImage) -> None:
        image = stamp_image(image, self._watermark())
        if action == "copy":
            QApplication.clipboard().setImage(image)
            self.notify(f"长截图已复制，{image.width()} × {image.height()}")
        elif action == "save":
            self.save_image(image)
        else:
            self.add_pin(image).fit()

    def on_joined(self, action: str, image: QImage) -> None:
        """贴图截取时已经带了水印，拼接后不再重复加。"""
        if action == "copy":
            QApplication.clipboard().setImage(image)
            self.notify(f"拼接的图片已复制，{image.width()} × {image.height()}")
        elif action == "save":
            self.save_image(image)
        else:
            self.add_pin(image).fit()

    def make_recorder(self, rect: QRect) -> ScreenRecorder | None:
        missing = [m for m in ("av", "mss", "soundcard") if importlib.util.find_spec(m) is None]
        if missing:
            log.warning("缺少录制组件：%s", missing)
            QMessageBox.information(None, "妙截", "录制功能需要新的组件，请退出程序后重新运行 install.bat。")
            return None
        tool = ScreenRecorder(rect, self.cfg, self)
        tool.settings_changed.connect(lambda: self.cfg.save())
        tool.recorded.connect(lambda rec: self.open_editor(rec, rect, tool.save_after))
        return tool

    def open_editor(self, rec, rect: QRect, save: bool = False) -> None:
        try:
            from .record_editor import RecordEditor
            self.editor = RecordEditor(rec, self.cfg, self._watermark())
        except Exception as e:
            log.exception("打开回放窗口失败")
            QMessageBox.warning(None, "妙截", f"打开录制内容失败（{type(e).__name__}: {e}），详情见日志：{home_dir() / 'logs'}\n"
                                f"原始录像暂时保留在：{rec.folder}，下次启动程序时会清除。")
            return
        self.editor.closed.connect(self._editor_closed)
        self.editor.saved_folder.connect(lambda folder: self._remember_folder(str(Path(folder) / "x")))
        self.editor.again.connect(lambda: self.start_recorder("record", rect))
        self.editor.fit(QApplication.screenAt(rect.center()) or QApplication.primaryScreen())
        self.editor.show()
        self.editor.raise_()
        self.editor.activateWindow()
        if save:
            QTimer.singleShot(0, self.editor.save)

    def _editor_closed(self) -> None:
        self.editor = None

    def _save_folder(self) -> Path:
        return Path(self.cfg.save_dir or QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.PicturesLocation))

    def _remember_folder(self, path: str) -> None:
        self.cfg.save_dir = str(Path(path).parent)
        self.cfg.save()

    def _watermark(self) -> Watermark:
        c = self.cfg
        return Watermark(c.watermark_on, c.watermark_text, c.watermark_style,
                         c.watermark_opacity, make_stamp(c.watermark_time))

    def quick_save(self, image: QImage, quiet: bool = False, name: str = "截图") -> None:
        """不弹对话框，直接存到设定的文件夹。"""
        folder = self.cfg.quick_path
        path = folder / (name + datetime.now().strftime("_%Y%m%d_%H%M%S_%f.png"))

        def work() -> str:
            folder.mkdir(parents=True, exist_ok=True)
            if not image.save(str(path)):
                raise OSError("图片写入失败")
            return str(path)

        submit(work, lambda p: None if quiet else self.notify(f"已保存：{p}"),
               lambda _: self.notify(f"保存失败，请检查文件夹：{folder}"))

    def save_image(self, image: QImage) -> None:
        name = datetime.now().strftime("截图_%Y%m%d_%H%M%S.png")
        kinds = {"PNG 图片 (*.png)": ".png", "JPEG 图片 (*.jpg)": ".jpg", "PDF 文档，A4 自动分页 (*.pdf)": ".pdf"}
        path, chosen = QFileDialog.getSaveFileName(None, "保存截图", str(self._save_folder() / name), ";;".join(kinds))
        if not path:
            return
        wanted = kinds.get(chosen, ".png")
        if not Path(path).suffix:
            path += wanted
        elif wanted != ".png" and Path(path).suffix.lower() == ".png":  # 换了类型但文件名还是默认的
            path = str(Path(path).with_suffix(wanted))
        if path.lower().endswith(".pdf"):
            def done(pages: int) -> None:
                self._remember_folder(path)
                self.notify(f"已保存 PDF，共 {pages} 页：{path}")
            submit(lambda: save_pdf(flat(image), path), done, lambda _: self._save_failed(path))
        elif (image if path.lower().endswith(".png") else flat(image)).save(path):
            self._remember_folder(path)
        else:
            self._save_failed(path)

    @staticmethod
    def _save_failed(path: str) -> None:
        QMessageBox.warning(None, "妙截", f"保存失败：{path}\n文件可能正被其他程序打开，或没有写入权限。")

    # ---- 贴图 ----
    def add_pin(self, image: QImage, pos: QPoint | None = None) -> PinWindow:
        pin = PinWindow(image, pos, self.cfg.translate_view == "side")
        pin.view_changed.connect(self._remember_view)
        pin.cancel_requested.connect(self.cancel_pin)
        pin.translate_requested.connect(self.translate_pin)
        pin.ocr_requested.connect(self.ocr_pin)
        pin.qr_requested.connect(self.qr_pin)
        pin.table_requested.connect(lambda p: self.open_table(p.image))
        pin.edit_requested.connect(self.edit_source)
        pin.join_requested.connect(self.open_joiner)
        pin.annotate_requested.connect(self.annotate_pin)
        pin.save_requested.connect(self.save_image)
        pin.beauty_requested.connect(self.copy_beauty)
        pin.closed.connect(self._pin_closed)
        self.pins.append(pin)
        pin.show()
        self._sync_hide()
        pin.activateWindow()
        return pin

    def copy_beauty(self, image: QImage) -> None:
        QApplication.clipboard().setImage(Overlay.beauty.apply(image))
        self.notify("已复制美化后的图片，圆角和背景在截图工具栏的美化图标里调整")

    def _remember_view(self, side: bool) -> None:
        self.cfg.translate_view = "side" if side else "cover"
        self.cfg.save()

    def pin_clipboard(self) -> None:
        clip = QApplication.clipboard()
        image = clip.image()
        if not image.isNull():
            image.setDevicePixelRatio(QApplication.primaryScreen().devicePixelRatio())
            self.add_pin(image)
        elif clip.text().strip():
            self.add_pin(text_image(clip.text()[:5000]))
        else:
            self.notify("剪贴板里没有图片或文字")

    def _pin_closed(self, pin: PinWindow) -> None:
        job = self.jobs.pop(pin, None)
        if job:
            job.cancel()
        if pin in self.source_editors:
            self.source_editors[pin].close()
        if pin in self.pins:
            self.pins.remove(pin)
            self.closed_pins.append(pin.state())
            self._sync_hide()

    def restore_closed(self) -> None:
        if not self.closed_pins:
            self.notify("没有可以恢复的贴图")
            return
        state = self.closed_pins.pop()
        self.add_pin(state["image"], state["pos"]).apply_state(state)

    def clear_history(self) -> None:
        self.history.clear()
        self.closed_pins.clear()
        self.notify("截图和贴图历史已清除")

    def qr_pin(self, pin: PinWindow) -> None:
        image = pin.image

        def work():
            from .barcode import decode
            return decode(to_bgr(image))

        self._run_on_pin(pin, work, pin.set_codes)
        pin.set_status("识别中…")

    def open_table(self, image: QImage) -> None:
        from .table_window import TableWindow
        window = TableWindow(image, self.ocr, self._save_folder())
        window.saved.connect(self._remember_folder)
        window.closed.connect(lambda: self.tables.remove(window) if window in self.tables else None)
        self.tables.append(window)
        window.show()
        window.raise_()
        window.activateWindow()

    def annotate_pin(self, pin: PinWindow) -> None:
        """在贴图所在的屏幕上打开标注工具，图片保持贴图现在的大小；比屏幕大时缩小到放得下。"""
        if self.session or self.dialog or self.annotator:
            return
        pin.set_thumb(False)
        screen = QApplication.screenAt(pin.geometry().center()) or QApplication.primaryScreen()
        image = QImage(pin.shown)
        shot = screen.grabWindow(0).toImage().convertToFormat(QImage.Format.Format_RGB32)
        k = shot.devicePixelRatio()
        area = QRect(0, 0, screen.geometry().width(), screen.geometry().height())
        scale = min(pin.scale, area.width() * k / image.width(), area.height() * k / image.height())
        exact = QSizeF(image.width() * scale / k, image.height() * scale / k)
        w, h = min(ceil(round(exact.width(), 3)), area.width()), min(ceil(round(exact.height(), 3)), area.height())
        small = image if scale >= 1 else image.scaled(
            max(1, round(image.width() * scale)), max(1, round(image.height() * scale)),
            Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        at = pin.pos() - screen.geometry().topLeft()
        x, y = min(max(at.x(), 0), area.width() - w), min(max(at.y(), 0), area.height() - h)
        p = QPainter(shot)
        shown = QRectF(QPointF(x, y), exact)
        p.drawImage(shown, small, QRectF(small.rect()))
        p.end()
        overlay = self.annotator = Overlay(screen, shot, fixed=QRect(x, y, w, h))

        def close() -> None:
            self.annotator = None
            overlay.close()

        def finish(_action: str, _result: QImage, _rect: QRect) -> None:
            result = bake(image, shown, overlay.shapes) if overlay.shapes else None
            close()
            if result is not None and pin in self.pins:
                pin.replace_image(result)

        overlay.finished.connect(finish)
        overlay.cancelled.connect(close)
        overlay.show()
        overlay.activateWindow()
        overlay.setFocus()

    def toggle_pins(self) -> None:
        """屏幕上有贴图时全部藏起来，都藏着时全部显示。"""
        if self.session or self.annotator:
            return
        if not self.pins:
            self.notify("现在没有贴图")
            return
        hide = any(not p.tucked for p in self.pins)
        for pin in self.pins:
            if pin.tucked != hide:
                pin.set_tucked(hide)
        self._sync_hide()
        if hide and not self.told_hidden:  # 只提醒一次，免得以为贴图丢了
            self.told_hidden = True
            key = self.cfg.hotkey_hide
            self.notify(f"已隐藏 {len(self.pins)} 张贴图，" + (f"再按 {key} 恢复" if key else "从托盘菜单恢复"))

    def _sync_hide(self) -> None:
        hidden = sum(p.tucked for p in self.pins)
        everything = bool(self.pins) and hidden == len(self.pins)
        self.hide_action.setText(f"显示隐藏的贴图（{hidden}）" if everything else "隐藏所有贴图")
        self.hide_action.setEnabled(bool(self.pins))

    def restore_pins(self) -> None:
        for pin in self.pins:
            if pin.click_through:
                pin.set_click_through(False)

    def close_pins(self) -> None:
        for pin in list(self.pins):
            if not pin.locked:
                pin.close()
        if self.pins:
            self.notify(f"保留了 {len(self.pins)} 个锁定的贴图，按 L 解锁后可以关闭")

    def _run_on_pin(self, pin: PinWindow, fn, done) -> None:
        if pin.busy:
            return  # 已经在处理

        def guard(slot):
            # 处理期间贴图可能已被关闭
            return lambda value: slot(value) if pin in self.pins else None

        self.jobs[pin] = submit(fn, guard(done), guard(pin.set_status))

    def cancel_pin(self, pin: PinWindow) -> None:
        if pin.busy and pin in self.jobs:
            self.jobs.pop(pin).cancel()
            pin.stopped()

    def translate_pin(self, pin: PinWindow) -> None:
        image, translator, target = pin.image, self.translator, self.cfg.target
        self._run_on_pin(pin, lambda: ocr_and_translate(self.ocr, translator, image, target),
                         lambda r: pin.set_translation(*r))
        pin.set_status("翻译中…")

    def edit_source(self, pin: PinWindow) -> None:
        """修改识别出的文字，并重新翻译改过的段落。"""
        from .source_editor import SourceEditor
        window = self.source_editors.get(pin)
        if window is not None and not window.current:
            window.close()  # 贴图已经重新识别过
            window = None
        if window is None:
            if pin.busy or not pin.editable:
                return
            window = self.source_editors[pin] = SourceEditor(pin)
            opened = window

            jobs = []

            def cancel() -> None:
                while jobs:
                    jobs.pop().cancel()

            def closed() -> None:
                cancel()
                if self.source_editors.get(pin) is opened:
                    del self.source_editors[pin]

            def translate(picked: list[int]) -> None:
                alive = lambda slot: lambda value: slot(value) if self.source_editors.get(pin) is opened else None
                blocks, translator, target = [Block(b.lines, edited=b.text) for b in pin.blocks], self.translator, self.cfg.target
                jobs[:] = [submit(lambda: retranslate(blocks, picked, translator, target), alive(opened.apply), alive(opened.fail))]

            window.closed.connect(closed)
            window.translate.connect(translate)
            window.cancelled.connect(cancel)
            window.show()
        window.raise_()
        window.activateWindow()

    def open_joiner(self) -> None:
        """拼接图片，先放入屏幕上现有的贴图。"""
        from .joiner import Joiner
        if self.joiner is None:
            self.joiner = Joiner([p.shown for p in self.pins])
            self.joiner.finished.connect(self.on_joined)
            self.joiner.closed.connect(lambda: setattr(self, "joiner", None))
            self.joiner.show()
        self.joiner.raise_()
        self.joiner.activateWindow()

    def ocr_pin(self, pin: PinWindow) -> None:
        image = pin.image
        self._run_on_pin(pin, lambda: ocr_blocks(self.ocr, image), pin.set_text)
        pin.set_status("识别中…")

    # ---- 设置 ----
    def open_settings(self) -> None:
        if self.dialog:
            self.dialog.activateWindow()
            return
        self.hotkeys.stop()  # 否则录入快捷键时，按键会被全局热键截走
        self.dialog = SettingsDialog(self.cfg)
        accepted = self.dialog.exec() == QDialog.DialogCode.Accepted
        cfg, startup, leaving = self.dialog.result_config(), self.dialog.autostart_choice(), self.dialog.leaving
        self.dialog = None
        if leaving:  # 先退出自己，由新启动的进程卸载
            subprocess.Popen([sys.executable, "--uninstall", "--yes"], env=clean_env(), cwd=tempfile.gettempdir())
            QApplication.quit()
            return
        if accepted:
            self.cfg = cfg
            cfg.save()
            self.translator = make_translator(cfg)
            Overlay.layout_marks, Overlay.layout_actions = cfg.toolbar_marks, cfg.toolbar_actions
            Overlay.keys = parse_keys(cfg.tool_keys)
            CaptureSession.web_blocks = cfg.web_blocks
            if startup is not None and startup != autostart.enabled():
                try:
                    autostart.set_enabled(startup)
                except OSError:
                    log.exception("设置开机自启失败")
                    self.notify("设置开机自启失败，可能被安全软件拦截")
        self.bind_hotkeys()


def main() -> int:
    # pythonw 和打包后的 exe 没有控制台，这两个是 None，第三方库往里写会出错
    sys.stdout = sys.stdout or open(os.devnull, "w", encoding="utf-8")
    sys.stderr = sys.stderr or open(os.devnull, "w", encoding="utf-8")
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        from .selftest import run
        return min(run(sys.argv[2]), 100)
    if sys.argv[1:2] == ["--uninstall"]:
        from .install import uninstall
        return uninstall(sys.argv[2:])
    log_path = setup_logging()
    print(f"日志文件：{log_path}", flush=True)
    crash = open(home_dir() / "crash.log", "a", encoding="utf-8")  # 程序崩溃时记录当时执行到哪里
    faulthandler.enable(crash)
    sys.excepthook = lambda *exc: log.error("未处理的异常", exc_info=exc)
    app = QApplication(sys.argv)
    app.setApplicationName("MiaoSnap")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    lock = QLockFile(str(home_dir() / "app.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, "妙截", "妙截已经在运行，请看任务栏右侧的托盘图标。")
        return 0
    clean_leftovers()
    shutil.rmtree(home_dir() / "clips", ignore_errors=True)  # 上次“复制”录制时生成的文件
    controller = Controller(Config.load())
    controller.notify(f"已启动。截图 {controller.cfg.hotkey_capture}，"
                      f"截图翻译 {controller.cfg.hotkey_translate}")
    code = app.exec()
    cancel_all()
    controller.hotkeys.stop()
    if controller.editor:
        controller.editor.player.stop()
    return code
