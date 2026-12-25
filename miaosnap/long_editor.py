"""长截图裁剪窗口：拖动选一段，删掉它或只保留它。"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .settings import STYLE

LEAST = 16  # 至少保留多少像素
EXTRA = """
#window { background: #f5f6f8; }
#footer { background: #ffffff; border-top: 1px solid #e6e8ec; }
QScrollArea { border: none; background: #e4e7ec; }
QPushButton:disabled { color: #b6bcc6; border-color: #e6e8ec; }
"""


class Strip(QWidget):
    """显示长图，沿长边拖动选出一段。"""
    changed = Signal()
    dragged = Signal(int)  # 鼠标在长边方向的位置，用来自动滚动
    EDGE = 6

    def __init__(self, image: np.ndarray, across: bool) -> None:
        super().__init__()
        self.across = across  # 横向长图
        self.zoom = 1.0
        self.range: tuple[int, int] | None = None  # 选中的一段，图片像素
        self.fixed = 0  # 拖动时不动的那一端
        self.dragging = False
        self.setMouseTracking(True)
        self.set_image(image)

    @property
    def length(self) -> int:
        return self.image.shape[1 if self.across else 0]

    def set_image(self, image: np.ndarray) -> None:
        self.image = image
        h, w = image.shape[:2]
        self.data = np.ascontiguousarray(image)
        self.picture = QImage(self.data.data, w, h, w * 3, QImage.Format.Format_BGR888)
        self.range = None
        self.set_zoom(self.zoom)
        self.changed.emit()

    def set_zoom(self, zoom: float) -> None:
        self.zoom = zoom
        self.tile_cache: dict[int, QPixmap] = {}
        self.setFixedSize(max(1, round(self.picture.width() * zoom)), max(1, round(self.picture.height() * zoom)))
        self.update()

    def _tile(self, i: int, size: int) -> QPixmap:
        """按段缩放并缓存，几万像素的长图滚动时也流畅。"""
        if i not in self.tile_cache:
            if len(self.tile_cache) > 12:
                self.tile_cache.pop(next(iter(self.tile_cache)))
            box = (QRect(i * size, 0, size, self.picture.height()) if self.across
                   else QRect(0, i * size, self.picture.width(), size)).intersected(self.picture.rect())
            k = self.zoom * self.devicePixelRatioF()
            part = self.picture.copy(box)
            if k < 1:
                part = part.scaled(max(1, round(box.width() * k)), max(1, round(box.height() * k)),
                                   Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.tile_cache[i] = QPixmap.fromImage(part)
        return self.tile_cache[i]

    def band(self, a: int, b: int) -> QRectF:
        a, b = a * self.zoom, b * self.zoom
        return QRectF(a, 0, b - a, self.height()) if self.across else QRectF(0, a, self.width(), b - a)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        size = 1024
        first, last = ((event.rect().left(), event.rect().right()) if self.across
                       else (event.rect().top(), event.rect().bottom()))
        for i in range(int(first / self.zoom) // size, min(int(last / self.zoom), self.length - 1) // size + 1):
            pix = self._tile(i, size)
            p.drawPixmap(self.band(i * size, min((i + 1) * size, self.length)), pix, QRectF(pix.rect()))
        if self.range:
            box = self.band(*self.range)
            p.fillRect(box, QColor(26, 127, 232, 60))
            p.setPen(QPen(QColor("#1a7fe8"), 2))
            p.drawRect(box.adjusted(1, 1, -1, -1))

    def _at(self, event) -> int:
        v = event.position().x() if self.across else event.position().y()
        return min(max(round(v / self.zoom), 0), self.length)

    def _edge(self, at: int) -> int | None:
        """鼠标靠近选中段的哪一端，返回另一端的位置。"""
        if self.range:
            a, b = self.range
            near = self.EDGE / self.zoom
            if abs(at - a) <= near:
                return b
            if abs(at - b) <= near:
                return a
        return None

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        at = self._at(event)
        other = self._edge(at)
        self.fixed, self.dragging = at if other is None else other, True
        if other is None:
            self.range = None
        self.changed.emit()
        self.update()

    def mouseMoveEvent(self, event) -> None:
        at = self._at(event)
        if self.dragging:
            a, b = sorted((self.fixed, at))
            self.range = (a, b) if (b - a) * self.zoom >= 3 else None
            self.changed.emit()
            self.dragged.emit(round(at * self.zoom))
            self.update()
        else:
            resize = Qt.CursorShape.SizeHorCursor if self.across else Qt.CursorShape.SizeVerCursor
            self.setCursor(Qt.CursorShape.CrossCursor if self._edge(at) is None else resize)

    def mouseReleaseEvent(self, _event) -> None:
        self.dragging = False


class LongEditor(QWidget):
    finished = Signal(str, QImage)  # pin | save | copy
    closed = Signal()

    def __init__(self, image: np.ndarray, across: bool, dpr: float = 1.0) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("window")
        self.setWindowTitle("妙截 长截图裁剪")
        self.setStyleSheet(STYLE + EXTRA)
        self.dpr, self.past, self.done = dpr, [], False
        self.strip = Strip(image, across)
        self.strip.changed.connect(self._sync)
        self.scroll = QScrollArea()
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll.setWidget(self.strip)
        self.strip.dragged.connect(self._reveal)
        foot = QFrame()
        foot.setObjectName("footer")
        line = QHBoxLayout(foot)
        line.setContentsMargins(16, 10, 16, 10)
        line.setSpacing(10)
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.delete_btn = self._button("删除选中", self.delete_range, "Delete")
        self.keep_btn = self._button("只保留选中", self.keep_range)
        self.undo_btn = self._button("撤销", self.undo, "Ctrl+Z")
        self.pin_btn = self._button("贴图", lambda: self.finish("pin"))
        self.copy_btn = self._button("复制", lambda: self.finish("copy"), "Ctrl+C")
        self.save_btn = self._button("保存", lambda: self.finish("save"), "Ctrl+S")
        self.save_btn.setObjectName("primary")
        for w in (self.delete_btn, self.keep_btn, self.undo_btn):
            line.addWidget(w)
        line.addWidget(self.status, 1)
        for w in (self.pin_btn, self.copy_btn, self.save_btn):
            line.addWidget(w)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.scroll, 1)
        root.addWidget(foot)
        self._fit()
        self._sync()

    def _button(self, text: str, slot, tip: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("plain")
        b.setAutoDefault(False)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setToolTip(tip)
        b.clicked.connect(slot)
        return b

    def _fit(self) -> None:
        """短边放得下，长边滚动查看。"""
        area = (QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()).availableGeometry()
        width, height = min(1000, area.width() - 32), min(820, area.height() - 56)
        h, w = self.strip.image.shape[:2]
        room, short = (height - 90, h) if self.strip.across else (width - 40, w)
        self.strip.set_zoom(min(1 / max(self.dpr, 1.0), room / short))
        self.resize(width, height)
        self.move(area.center().x() - width // 2, area.top() + max(36, (area.height() - height) // 2))

    def _reveal(self, at: int) -> None:
        """拖到窗口边缘时跟着滚动。"""
        s = self.strip
        self.scroll.ensureVisible(at if s.across else 0, 0 if s.across else at, 40 if s.across else 0,
                                  0 if s.across else 40)

    def _sync(self) -> None:
        s = self.strip
        h, w = s.image.shape[:2]
        size = f"{w} × {h}"
        if s.range:
            self.status.setText(f"{size}，选中 {s.range[1] - s.range[0]} 像素")
        else:
            self.status.setText(f"{size}。在图上拖动，选出要删除或保留的一段")
        rest = s.length - (s.range[1] - s.range[0]) if s.range else 0
        self.delete_btn.setEnabled(bool(s.range) and rest >= LEAST)
        self.keep_btn.setEnabled(bool(s.range) and s.range[1] - s.range[0] >= LEAST)
        self.undo_btn.setEnabled(bool(self.past))

    def _change(self, image: np.ndarray) -> None:
        self.past = [*self.past[-9:], self.strip.image]
        self.strip.set_image(image)

    def delete_range(self) -> None:
        if self.delete_btn.isEnabled():
            (a, b), axis = self.strip.range, 1 if self.strip.across else 0
            first, _, last = np.split(self.strip.image, [a, b], axis=axis)
            self._change(np.concatenate([first, last], axis=axis))

    def keep_range(self) -> None:
        if self.keep_btn.isEnabled():
            a, b = self.strip.range
            image = self.strip.image
            self._change((image[:, a:b] if self.strip.across else image[a:b]).copy())

    def undo(self) -> None:
        if self.past:
            self.strip.set_image(self.past.pop())

    def finish(self, action: str) -> None:
        image = self.strip.picture.copy()
        image.setDevicePixelRatio(self.dpr)
        self.done = True
        self.finished.emit(action, image)
        self.close()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_range()
        elif event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
        elif event.matches(QKeySequence.StandardKey.Copy):
            self.finish("copy")
        elif event.matches(QKeySequence.StandardKey.Save):
            self.finish("save")
        elif event.key() == Qt.Key.Key_Escape:
            self.close()

    def confirm_lose(self) -> bool:
        box = QMessageBox(QMessageBox.Icon.Question, "妙截", "长截图还没有保存，确定要丢弃吗？", parent=self)
        yes = box.addButton("丢弃", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("继续编辑", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def closeEvent(self, event) -> None:
        if not self.done and not self.confirm_lose():
            event.ignore()
            return
        self.closed.emit()
        super().closeEvent(event)
