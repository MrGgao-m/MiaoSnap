"""录制后的回放窗口：预览、剪辑、裁剪、效果和导出。"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PySide6.QtCore import QMimeData, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QScrollArea, QSlider, QToolButton, QVBoxLayout, QWidget)

from .annotate import Watermark
from .config import Config, home_dir, log, timed
from .icons import icon
from .record_core import RATE, Recording, load_soundcard
from .record_render import SPEEDS, Cancelled, Composer, Edit, FrameReader, export, mix_audio, output_size
from .settings import STYLE, Segmented
from .worker import submit

ACCENT = QColor("#1a7fe8")
FORMATS = [("mp4", "MP4"), ("gif", "GIF"), ("webp", "WebP")]
EXTRA = """
#window { background: #f5f6f8; }
#panel { background: #ffffff; border-left: 1px solid #e6e8ec; }
#footer { background: #ffffff; border-top: 1px solid #e6e8ec; }
#section { font-weight: 600; }
#tool { border: none; border-radius: 5px; padding: 6px; background: transparent; }
#tool:hover { background: #e3e9f1; }
#tool:checked { background: #d6e7fb; }
QCheckBox { spacing: 8px; }
QProgressBar { border: none; border-radius: 3px; background: #dfe3e8; height: 6px; }
QProgressBar::chunk { border-radius: 3px; background: #1a7fe8; }
QScrollArea { border: none; background: #ffffff; }
#options { background: #ffffff; }
"""


def clock_text(seconds: float) -> str:
    return f"{int(seconds) // 60:02d}:{seconds % 60:04.1f}"


def clips_dir() -> Path:
    return home_dir() / "clips"


class Canvas(QWidget):
    """画面预览。打开裁剪后可以拖动四周的边框。"""
    crop_changed = Signal()

    def __init__(self, size: tuple[int, int]) -> None:
        super().__init__()
        self.full = QRect(0, 0, *size)
        self.crop = QRect(self.full)
        self.raw = QImage()
        self.done = QImage()
        self.cropping = False
        self.edge = ""
        self.setMouseTracking(True)
        self.setMinimumSize(360, 240)

    def show_frame(self, raw: QImage, done: QImage) -> None:
        self.raw, self.done = raw, done
        self.update()

    def shown_area(self) -> QRect:
        return self.full if self.cropping else self.crop

    def target(self) -> QRectF:
        area, box = self.shown_area(), self.rect().adjusted(16, 16, -16, -16)
        k = min(box.width() / area.width(), box.height() / area.height(), 1.0 / self.devicePixelRatioF() * 2)
        w, h = area.width() * k, area.height() * k
        return QRectF(self.width() / 2 - w / 2, self.height() / 2 - h / 2, w, h)

    def to_view(self, r: QRect) -> QRectF:
        t, area = self.target(), self.shown_area()
        k = t.width() / area.width()
        return QRectF(t.x() + (r.x() - area.x()) * k, t.y() + (r.y() - area.y()) * k, r.width() * k, r.height() * k)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#e4e7ec"))
        if self.done.isNull():
            return
        if self.cropping:
            p.drawImage(self.target(), self.raw)
            p.fillRect(self.target(), QColor(0, 0, 0, 130))
        box = self.to_view(self.crop)
        p.drawImage(box, self.done)
        if self.cropping:
            p.setPen(QPen(ACCENT, 2))
            p.drawRect(box)
            p.setBrush(QColor("white"))
            c = box.center()
            for x, y in ((box.left(), c.y()), (box.right(), c.y()), (c.x(), box.top()), (c.x(), box.bottom())):
                p.drawRect(QRectF(x - 4, y - 4, 8, 8))

    def _hit(self, pos: QPointF) -> str:
        box = self.to_view(self.crop)
        if not self.cropping or not box.adjusted(-10, -10, 10, 10).contains(pos):
            return ""
        x = "l" if abs(pos.x() - box.left()) < 10 else "r" if abs(pos.x() - box.right()) < 10 else ""
        y = "t" if abs(pos.y() - box.top()) < 10 else "b" if abs(pos.y() - box.bottom()) < 10 else ""
        return x + y

    def mousePressEvent(self, event) -> None:
        self.edge = self._hit(event.position())

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if not self.edge:
            shape = {"": Qt.CursorShape.ArrowCursor, "l": Qt.CursorShape.SizeHorCursor,
                     "r": Qt.CursorShape.SizeHorCursor, "t": Qt.CursorShape.SizeVerCursor,
                     "b": Qt.CursorShape.SizeVerCursor, "lt": Qt.CursorShape.SizeFDiagCursor,
                     "rb": Qt.CursorShape.SizeFDiagCursor}.get(self._hit(pos), Qt.CursorShape.SizeBDiagCursor)
            self.setCursor(shape)
            return
        t = self.target()
        k = self.full.width() / t.width()
        x, y = round((pos.x() - t.x()) * k), round((pos.y() - t.y()) * k)
        left, top = self.crop.left(), self.crop.top()
        right, bottom = left + self.crop.width(), top + self.crop.height()
        if "l" in self.edge:
            left = min(max(x, 0), right - 32)
        if "r" in self.edge:
            right = max(min(x, self.full.width()), left + 32)
        if "t" in self.edge:
            top = min(max(y, 0), bottom - 32)
        if "b" in self.edge:
            bottom = max(min(y, self.full.height()), top + 32)
        self.crop = QRect(left, top, right - left, bottom - top)
        self.crop_changed.emit()

    def mouseReleaseEvent(self, _event) -> None:
        self.edge = ""


class Timeline(QWidget):
    """进度条，两端的手柄用来剪掉开头和结尾。"""
    seeked = Signal(float)
    trimmed = Signal()
    M = 14

    def __init__(self, duration: float) -> None:
        super().__init__()
        self.duration = duration
        self.start, self.end, self.pos = 0.0, duration, 0.0
        self.drag = ""
        self.setFixedHeight(40)
        self.setMinimumWidth(200)
        self.setToolTip("拖动两端的手柄剪掉开头和结尾")

    def x_of(self, t: float) -> float:
        return self.M + t / self.duration * (self.width() - 2 * self.M)

    def t_of(self, x: float) -> float:
        return min(max((x - self.M) / (self.width() - 2 * self.M), 0), 1) * self.duration

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#d5dae1"))
        p.drawRoundedRect(QRectF(self.M, 14, self.width() - 2 * self.M, 12), 3, 3)
        a, b = self.x_of(self.start), self.x_of(self.end)
        p.setBrush(QColor("#9cc8f7"))
        p.drawRect(QRectF(a, 14, b - a, 12))
        p.setBrush(ACCENT)
        p.drawRoundedRect(QRectF(a - 8, 8, 8, 24), 2, 2)
        p.drawRoundedRect(QRectF(b, 8, 8, 24), 2, 2)
        p.setBrush(QColor("#1f2329"))
        x = self.x_of(self.pos)
        p.drawRoundedRect(QRectF(x - 1.5, 4, 3, 32), 1, 1)

    def mousePressEvent(self, event) -> None:
        x = event.position().x()
        if x <= self.x_of(self.start) + 1:
            self.drag = "start"
        elif x >= self.x_of(self.end) - 1:
            self.drag = "end"
        else:
            self.drag = "pos"
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if not self.drag:
            return
        t, gap = self.t_of(event.position().x()), min(0.2, self.duration)
        if self.drag == "start":
            self.start = max(0.0, min(t, self.end - gap))
            t = self.start
        elif self.drag == "end":
            self.end = min(self.duration, max(t, self.start + gap))
            t = self.end
        self.pos = min(max(t, self.start), self.end)
        self.update()
        if self.drag != "pos":
            self.trimmed.emit()
        self.seeked.emit(self.pos)

    def mouseReleaseEvent(self, _event) -> None:
        self.drag = ""


class AudioPlayer:
    """预览时播放声音。每次播放一个线程，停止或拖动进度时丢弃。"""

    def __init__(self, rec: Recording) -> None:
        self.rec = rec
        self.quit: threading.Event | None = None

    def play(self, edit: Edit, position: float) -> None:
        self.stop()
        self.quit = threading.Event()
        threading.Thread(target=self._run, args=(edit, position, self.quit), daemon=True).start()

    def stop(self) -> None:
        if self.quit:
            self.quit.set()
            self.quit = None

    def _run(self, edit: Edit, position: float, quit_: threading.Event) -> None:
        from dataclasses import replace
        try:
            first = mix_audio(self.rec, replace(edit, start=position, end=min(position + 5, edit.end)))
            if not len(first):
                return
            sc = load_soundcard()
            with sc.default_speaker().player(RATE, channels=2, blocksize=2048) as out:
                while len(first) and not quit_.is_set():
                    for i in range(0, len(first), RATE // 10):
                        if quit_.is_set():
                            return
                        out.play(first[i:i + RATE // 10].astype(np.float32) / 32768)
                    position += 5
                    if position >= edit.end:
                        return
                    first = mix_audio(self.rec, replace(edit, start=position, end=min(position + 5, edit.end)))
        except Exception:
            log.exception("预览声音播放失败")


class ExportSignals(QObject):
    progress = Signal(float)


class RecordEditor(QWidget):
    again = Signal()  # 重新录制
    closed = Signal()
    saved_folder = Signal(str)

    def __init__(self, rec: Recording, cfg: Config, mark: Watermark | None = None) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.rec, self.cfg, self.mark = rec, cfg, mark
        self.reader = FrameReader(rec)
        self.composer = Composer(rec, mark if mark and mark.on and mark.label else None)
        self.player = AudioPlayer(rec)
        self.playing = False
        self.exported = self.exporting = self.cancelled = False
        self.play_from = (0.0, 0.0)  # 开始播放时的 (系统时间, 进度)
        self.last_file = ""
        self.signals = ExportSignals()
        self.signals.progress.connect(lambda v: self.bar.setValue(round(v * 1000)))
        self.setObjectName("window")
        self.setWindowTitle("妙截 录制")
        self.setStyleSheet(STYLE + EXTRA)
        self.dpr = max(self.devicePixelRatioF(), 1.0)

        self.canvas = Canvas(rec.size)
        self.canvas.crop_changed.connect(self.refresh)
        self.line = Timeline(rec.duration)
        self.line.seeked.connect(self._seek)
        self.line.trimmed.connect(self._sync)
        self.play_btn = self._tool("play", "播放或暂停（空格）", self.toggle_play)
        self.crop_btn = self._tool("crop", "裁剪画面，拖动四周的边框", self._toggle_crop, True)
        self.time_label = QLabel()
        self.time_label.setMinimumWidth(118)
        controls = QHBoxLayout()
        controls.setContentsMargins(12, 4, 12, 4)
        for w in (self.play_btn, self.time_label):
            controls.addWidget(w)
        controls.addWidget(self.line, 1)
        controls.addWidget(self.crop_btn)
        self.again_btn = self._tool("restart", "重新录制", self._again)
        controls.addWidget(self.again_btn)
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(self.canvas, 1)
        left.addLayout(controls)
        top = QHBoxLayout()
        top.setSpacing(0)
        top.addLayout(left, 1)
        top.addWidget(self._side())
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addLayout(top, 1)
        root.addWidget(self._footer())

        self.timer = QTimer(self)
        self.timer.setInterval(max(16, round(1000 / min(rec.fps, 30))))
        self.timer.timeout.connect(self._advance)
        self._sync()
        self.refresh()

    def fit(self, screen) -> None:
        """在屏幕中间打开，不超出屏幕，否则底部的保存按钮会看不到。"""
        area = screen.availableGeometry()
        self.resize(min(1040, area.width() - 32), min(700, area.height() - 56))  # 留出标题栏
        self.move(area.center().x() - self.width() // 2, area.top() + max(36, (area.height() - self.height()) // 2))

    # ---- 界面 ----
    def _tool(self, name: str, tip: str, slot, checkable: bool = False) -> QToolButton:
        b = QToolButton()
        b.setObjectName("tool")
        b.setIcon(icon(name, self.dpr, checked="#1a7fe8"))
        b.setIconSize(QSize(20, 20))
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(slot)
        return b

    def _slider(self, low: int, high: int, value: int) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(low, high)
        s.setValue(value)
        s.setMinimumHeight(24)
        s.valueChanged.connect(self._changed)
        return s

    def _check(self, text: str, on: bool = True) -> QCheckBox:
        c = QCheckBox(text)
        c.setChecked(on)
        c.toggled.connect(self._changed)
        return c

    def _side(self) -> QWidget:
        holder = QFrame()
        holder.setObjectName("options")
        box = QVBoxLayout(holder)
        box.setContentsMargins(16, 14, 16, 14)
        box.setSpacing(8)

        def section(title: str, *widgets: QWidget) -> None:
            label = QLabel(title)
            label.setObjectName("section")
            box.addWidget(label)
            for w in widgets:
                box.addWidget(w)
            box.addSpacing(8)

        def named(text: str, w: QWidget) -> QWidget:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            label = QLabel(text)
            label.setFixedWidth(56)
            line.addWidget(label)
            line.addWidget(w, 1)
            return row

        self.speed = QSlider(Qt.Orientation.Horizontal)
        self.speed.setRange(0, len(SPEEDS) - 1)
        self.speed.setValue(SPEEDS.index(1.0))
        self.speed.setPageStep(1)
        self.speed.setMinimumHeight(24)
        self.speed.valueChanged.connect(self._changed)
        self.speed_label = QLabel()
        section("播放速度", self.speed, self.speed_label)
        has_mouse = bool(self.rec.mouse)
        self.cursor = self._check("显示鼠标", has_mouse)
        self.clicks = self._check("显示点击效果", has_mouse)
        self.cursor_size = self._slider(50, 300, 100)
        if has_mouse:
            section("鼠标", self.cursor, named("大小", self.cursor_size), self.clicks)
        self.keys = self._check("显示按键", bool(self.rec.keys))
        self.key_size = self._slider(50, 250, 100)
        if self.rec.keys:
            section("按键", self.keys, named("大小", self.key_size))
        self.progress = Segmented("none", [("none", "不显示"), ("bar", "进度条"), ("text", "倒计时")])
        self.progress.changed.connect(self._changed)
        section("进度", self.progress)
        self.system_volume, self.mic_volume = self._slider(0, 200, 100), self._slider(0, 200, 100)
        sounds = [named(text, w) for kind, text, w in (("system", "系统", self.system_volume),
                                                       ("mic", "麦克风", self.mic_volume))
                  if len(self.rec.audio(kind, 0, 1))]
        if sounds:
            section("音量（拖到最左为静音）", *sounds)
        for text in self.rec.problems:
            note = QLabel(text)
            note.setObjectName("error")
            note.setWordWrap(True)
            box.addWidget(note)
        box.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("panel")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(holder)
        scroll.setFixedWidth(270)
        return scroll

    def _footer(self) -> QWidget:
        foot = QFrame()
        foot.setObjectName("footer")
        outer = QVBoxLayout(foot)
        outer.setContentsMargins(16, 10, 16, 12)
        outer.setSpacing(8)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.hide()
        outer.addWidget(self.bar)
        line = QHBoxLayout()
        line.setSpacing(10)
        self.format = Segmented(self.cfg.record_format, FORMATS)
        self.quality = Segmented(self.cfg.record_quality, [("high", "高"), ("medium", "中"), ("low", "低")])
        self.size_seg = Segmented("1", [("1", "原尺寸"), ("0.75", "75%"), ("0.5", "50%")])
        for text, w in (("格式", self.format), ("画质", self.quality), ("尺寸", self.size_seg)):
            line.addWidget(QLabel(text))
            line.addWidget(w)
            w.changed.connect(self._sync)
        line.addStretch(1)

        def button(text: str, kind: str, slot) -> QPushButton:
            b = QPushButton(text)
            b.setObjectName(kind)
            b.setAutoDefault(False)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(slot)
            line.addWidget(b)
            return b

        self.copy_btn = button("复制", "plain", self.copy)
        self.copy_btn.setToolTip("生成文件并复制，可以直接粘贴到聊天窗口或文件夹")
        self.save_btn = button("保存", "primary", self.save)
        self.cancel_btn = button("取消导出", "plain", self.cancel_export)
        self.cancel_btn.hide()
        outer.addLayout(line)
        status = QHBoxLayout()
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.open_btn = QPushButton("打开所在文件夹")
        self.open_btn.setObjectName("plain")
        self.open_btn.setAutoDefault(False)
        self.open_btn.clicked.connect(self._open_folder)
        self.open_btn.hide()
        status.addWidget(self.status, 1)
        status.addWidget(self.open_btn)
        outer.addLayout(status)
        return foot

    # ---- 预览 ----
    def edit(self) -> Edit:
        crop = None if self.canvas.crop == self.canvas.full else QRect(self.canvas.crop)
        return Edit(self.line.start, self.line.end, SPEEDS[self.speed.value()], crop, self.cursor.isChecked(),
                    self.cursor_size.value() / 100, self.clicks.isChecked(), self.keys.isChecked(),
                    self.key_size.value() / 100, self.progress.value(), self.system_volume.value() / 100,
                    self.mic_volume.value() / 100, float(self.size_seg.value()))

    def refresh(self) -> None:
        try:
            frame = self.reader.at(self.line.pos)
        except Exception:
            log.exception("读取录制画面失败")
            self.status.setText("读取录制画面失败，详情见日志")
            self.pause()
            return
        h, w = frame.shape[:2]
        raw = QImage(frame.data, w, h, w * 3, QImage.Format.Format_BGR888).copy() if self.canvas.cropping else QImage()
        self.canvas.show_frame(raw, self.composer.draw(frame, self.edit(), self.line.pos))
        self.time_label.setText(f"{clock_text(self.line.pos)} / {clock_text(self.rec.duration)}")

    def _changed(self) -> None:
        if not hasattr(self, "timer"):
            return  # 还在创建界面
        self._sync()
        self.refresh()
        if self.playing:
            self._restart_clock()

    def _sync(self) -> None:
        if not hasattr(self, "timer"):
            return
        e = self.edit()
        size = output_size(self.rec, e)
        text = f"导出 {size.width()} × {size.height()}，{e.seconds:.1f} 秒"
        if self.format.value() != "mp4":
            text += "，不含声音"
            if e.seconds > 30:
                text += "。时间较长，文件会很大，建议用 MP4"
        self.save_btn.setText(f"保存为 {dict(FORMATS)[self.format.value()]}")
        self.speed_label.setText(f"{e.speed:g} 倍")
        if not self.exporting:
            self.status.setText(text)
            self.open_btn.hide()

    def _toggle_crop(self) -> None:
        self.canvas.cropping = self.crop_btn.isChecked()
        self._sync()
        self.refresh()

    def _seek(self, _t: float) -> None:
        self.refresh()
        if self.playing:
            self._restart_clock()

    def _restart_clock(self) -> None:
        self.play_from = (time.perf_counter(), self.line.pos)
        self.player.play(self.edit(), self.line.pos)

    def toggle_play(self) -> None:
        if self.playing:
            self.pause()
            return
        if self.line.pos >= self.line.end - 0.05:
            self.line.pos = self.line.start
        self.playing = True
        self.play_btn.setIcon(icon("pause", self.dpr))
        self._restart_clock()
        self.timer.start()

    def pause(self) -> None:
        self.playing = False
        self.player.stop()
        if hasattr(self, "timer"):
            self.timer.stop()
        self.play_btn.setIcon(icon("play", self.dpr))

    def _advance(self) -> None:
        began, pos = self.play_from
        self.line.pos = min(pos + (time.perf_counter() - began) * SPEEDS[self.speed.value()], self.line.end)
        self.line.update()
        self.refresh()
        if self.line.pos >= self.line.end:
            self.pause()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space:
            self.toggle_play()
        elif event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            step = (1 if event.key() == Qt.Key.Key_Right else -1) / self.rec.fps
            self.line.pos = min(max(self.line.pos + step, self.line.start), self.line.end)
            self.line.update()
            self._seek(self.line.pos)

    # ---- 导出 ----
    def _name(self) -> str:
        return datetime.now().strftime("录制_%Y%m%d_%H%M%S.") + self.format.value()

    def save(self) -> None:
        kind = self.format.value()
        folder = self.cfg.save_dir or str(Path.home())
        filters = {f"{name} (*.{key})": key for key, name in FORMATS}
        current = next(f for f, key in filters.items() if key == kind)
        path, chosen = QFileDialog.getSaveFileName(self, "保存录制", str(Path(folder) / self._name()),
                                                   ";;".join(filters), current)
        if not path:
            return
        typed = Path(path).suffix.lower().lstrip(".")
        # 手动写的扩展名优先，其次是对话框里选的类型
        kind = typed if typed in filters.values() and typed != kind else filters.get(chosen, kind)
        if typed != kind:
            stem = Path(path).with_suffix("") if typed in filters.values() else Path(path)
            path, n = f"{stem}.{kind}", 1
            while Path(path).exists():  # 对话框没有就这个名字确认过覆盖
                path, n = f"{stem} ({n}).{kind}", n + 1
        self.format.group.button([k for k, _ in FORMATS].index(kind)).click()
        self.saved_folder.emit(str(Path(path).parent))
        self._export(path, False)

    def copy(self) -> None:
        clips_dir().mkdir(parents=True, exist_ok=True)
        self._export(str(clips_dir() / self._name()), True)

    def _export(self, path: str, to_clipboard: bool) -> None:
        if self.exporting:
            return
        self.pause()
        self.exporting, self.cancelled = True, False
        self.cfg.record_format, self.cfg.record_quality = self.format.value(), self.quality.value()
        self.cfg.save()
        self._set_busy(True)
        self.status.setText("正在导出…")
        edit, kind, quality, mark = self.edit(), self.format.value(), self.quality.value(), self.composer.mark

        def report(value: float) -> bool:
            self.signals.progress.emit(value)
            return not self.cancelled

        def work():
            try:
                with timed(f"导出 {kind}，{edit.seconds:.1f} 秒"):
                    export(self.rec, edit, path, kind, quality, mark, report)
            except Cancelled:
                return None
            return path

        submit(work, lambda p: self._exported(p, to_clipboard), self._export_failed)

    def _set_busy(self, busy: bool) -> None:
        self.bar.setValue(0)
        self.bar.setVisible(busy)
        self.cancel_btn.setVisible(busy)
        self.open_btn.hide()
        for b in (self.save_btn, self.copy_btn, self.again_btn):
            b.setVisible(not busy)

    def _exported(self, path: str | None, to_clipboard: bool) -> None:
        self.exporting = False
        self._set_busy(False)
        if path is None:
            self.status.setText("已取消导出")
            return
        self.exported, self.last_file = True, path
        megabytes = Path(path).stat().st_size / 1e6
        if to_clipboard:
            data = QMimeData()
            data.setUrls([QUrl.fromLocalFile(path)])
            QGuiApplication.clipboard().setMimeData(data)
            self.status.setText(f"已复制，{megabytes:.1f} MB，可以直接粘贴")
        else:
            self.status.setText(f"已保存，{megabytes:.1f} MB：{path}")
            self.open_btn.show()

    def _export_failed(self, _message: str) -> None:
        self.exporting = False
        self._set_busy(False)
        self.status.setText("导出失败，请检查磁盘空间和保存位置，详情见日志")

    def cancel_export(self) -> None:
        self.cancelled = True
        self.status.setText("正在取消…")

    def _open_folder(self) -> None:
        if sys.platform == "win32":
            subprocess.Popen(f'explorer /select,"{Path(self.last_file)}"')

    # ---- 关闭 ----
    def confirm_lose(self) -> bool:
        if self.exported:
            return True
        box = QMessageBox(QMessageBox.Icon.Question, "妙截", "录制内容还没有保存，确定要丢弃吗？", parent=self)
        yes = box.addButton("丢弃", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("继续编辑", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def _again(self) -> None:
        if self.confirm_lose():
            self.exported = True
            self.close()
            self.again.emit()

    def closeEvent(self, event) -> None:
        if self.exporting:
            self.status.setText("正在导出，请等待完成或先取消导出")
            event.ignore()
            return
        if not self.confirm_lose():
            event.ignore()
            return
        self.pause()
        self.reader.close()  # Windows 上要先关闭文件才能删除
        self.rec.delete()
        self.closed.emit()
        super().closeEvent(event)
