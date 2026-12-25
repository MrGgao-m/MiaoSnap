"""图片拼接窗口：把几张图竖着或横着拼成一张。"""
from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .recorder import from_bgr
from .render import to_bgr
from .settings import STYLE, Segmented

MOST = 150_000_000  # 结果最多多少像素
GAPS = (("0", "无"), ("10", "窄"), ("30", "宽"))
EXTRA = """
#window { background: #f5f6f8; }
#footer { background: #ffffff; border-top: 1px solid #e6e8ec; }
#images { background: #ffffff; border: none; border-right: 1px solid #e6e8ec; outline: none; }
#images::item { padding: 6px; border-radius: 6px; color: #7a828e; }
#images::item:selected { background: #e8f1fd; color: #1a7fe8; }
QScrollArea { border: none; background: #e4e7ec; }
#board { background: #e4e7ec; color: #7a828e; }
QPushButton:disabled { color: #b6bcc6; border-color: #e6e8ec; background: #f5f6f8; }
"""


def flatten(image: QImage) -> np.ndarray:
    """透明的地方当作白色。"""
    out = QImage(image.size(), QImage.Format.Format_RGB32)
    out.fill(QColor("white"))
    plain = QImage(image)
    plain.setDevicePixelRatio(1)
    p = QPainter(out)
    p.drawImage(0, 0, plain)
    p.end()
    return to_bgr(out)


def join(images: list[np.ndarray], across: bool, same: bool, gap: int) -> np.ndarray:
    """across 横排；same 把各图等比放大到一样高（横排）或一样宽（竖排）。"""
    side = 0 if across else 1  # 需要对齐的那条边
    widest = max(i.shape[side] for i in images)
    sizes = []
    for i in images:
        k = widest / i.shape[side] if same else 1
        h, w = max(1, round(i.shape[0] * k)), max(1, round(i.shape[1] * k))
        sizes.append((widest, w) if same and across else (h, widest) if same else (h, w))
    length = sum(s[1 - side] for s in sizes) + gap * (len(images) - 1)
    if length * widest > MOST:
        raise ValueError("拼出来的图太大了，请减少图片")
    out = np.full((widest, length, 3) if across else (length, widest, 3), 255, np.uint8)
    at = 0
    for image, (h, w) in zip(images, sizes):
        if image.shape[:2] != (h, w):
            image = cv2.resize(image, (w, h), interpolation=cv2.INTER_CUBIC)
        if across:
            out[:h, at:at + w] = image
        else:
            out[at:at + h, :w] = image
        at += (w if across else h) + gap
    return out


class Joiner(QWidget):
    finished = Signal(str, QImage)  # pin | save | copy
    closed = Signal()

    def __init__(self, images: list[QImage]) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("window")
        self.setWindowTitle("妙截 图片拼接")
        self.setStyleSheet(STYLE + EXTRA)
        self.setAcceptDrops(True)
        self.result: np.ndarray | None = None
        self.dpr = 1.0
        self.store: dict[int, tuple[np.ndarray, float]] = {}  # 图片放在这里，列表里只存编号
        self.list = QListWidget()
        self.list.setObjectName("images")
        self.list.setFixedWidth(190)
        self.list.setIconSize(QSize(150, 90))
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.model().rowsMoved.connect(lambda *_: self.refresh())
        self.list.itemSelectionChanged.connect(lambda: self.remove_btn.setEnabled(bool(self.list.selectedItems())))
        self.board = QLabel()
        self.board.setObjectName("board")
        self.board.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll = self.scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.board)
        self.way = Segmented("down", [("down", "竖排"), ("across", "横排")])
        self.fit = Segmented("keep", [("keep", "原大小"), ("same", "对齐大小")])
        self.gap = Segmented("0", list(GAPS))
        for seg in (self.way, self.fit, self.gap):
            seg.changed.connect(self.refresh)
        self.fit.setToolTip("对齐大小：竖排时放大到一样宽，横排时放大到一样高")
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.remove_btn = self._button("移除", self.remove, "Delete")
        self.remove_btn.setEnabled(False)
        top = QHBoxLayout()
        top.setContentsMargins(16, 10, 16, 10)
        top.setSpacing(10)
        for w in (self._button("添加图片…", self.pick_files, "也可以把图片文件拖进来"),
                  self._button("粘贴", self.paste, "Ctrl+V"), self.remove_btn):
            top.addWidget(w)
        top.addStretch(1)
        for text, seg in (("方向", self.way), ("大小", self.fit), ("间距", self.gap)):
            label = QLabel(text)
            label.setObjectName("muted")
            top.addWidget(label)
            top.addWidget(seg)
        foot = QFrame()
        foot.setObjectName("footer")
        line = QHBoxLayout(foot)
        line.setContentsMargins(16, 10, 16, 10)
        line.setSpacing(10)
        line.addWidget(self.status, 1)
        self.outputs = [self._button("贴图", lambda: self.finish("pin")),
                        self._button("复制", lambda: self.finish("copy"), "Ctrl+C"),
                        self._button("保存", lambda: self.finish("save"), "Ctrl+S")]
        self.outputs[-1].setObjectName("primary")
        for b in self.outputs:
            line.addWidget(b)
        middle = QHBoxLayout()
        middle.setSpacing(0)
        middle.addWidget(self.list)
        middle.addWidget(scroll, 1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addLayout(top)
        root.addLayout(middle, 1)
        root.addWidget(foot)
        self.resize(940, 640)
        self.add(images)

    def _button(self, text: str, slot, tip: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setObjectName("plain")
        b.setAutoDefault(False)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setToolTip(tip)
        b.clicked.connect(lambda _=False: slot())
        return b

    # ---- 增减图片 ----
    def add(self, images: list[QImage]) -> None:
        for image in images:
            if image.isNull():
                continue
            key = max(self.store, default=0) + 1
            self.store[key] = (flatten(image), image.devicePixelRatio())
            thumb = QPixmap.fromImage(image.scaled(self.list.iconSize(), Qt.AspectRatioMode.KeepAspectRatio,
                                                   Qt.TransformationMode.SmoothTransformation))
            thumb.setDevicePixelRatio(1)
            item = QListWidgetItem(QIcon(thumb), "")
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(f"{image.width()} × {image.height()}，拖动调整顺序")
            item.setSizeHint(QSize(166, 104))
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
            self.list.addItem(item)
        self.refresh()

    def add_files(self, paths: list[str]) -> None:
        images, bad = [], 0
        for path in paths:
            reader = QImageReader(path)
            reader.setAutoTransform(True)  # 手机照片按拍摄方向摆正
            image = reader.read()
            bad += image.isNull()
            images.append(image)
        self.add(images)
        if bad:
            self.status.setText(f"有 {bad} 个文件不是能打开的图片")

    def pick_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "添加图片", "", "图片 (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
        if paths:
            self.add_files(paths)

    def paste(self) -> None:
        clip = QGuiApplication.clipboard()
        files = [u.toLocalFile() for u in clip.mimeData().urls() if u.isLocalFile()]
        if files:
            self.add_files(files)
        elif not clip.image().isNull():
            self.add([clip.image()])
        else:
            self.status.setText("剪贴板里没有图片")

    def remove(self) -> None:
        for item in self.list.selectedItems():
            self.store.pop(item.data(Qt.ItemDataRole.UserRole))
            self.list.takeItem(self.list.row(item))
        self.refresh()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        self.add_files([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
        event.acceptProposedAction()

    # ---- 结果 ----
    def refresh(self) -> None:
        chosen = [self.store[self.list.item(i).data(Qt.ItemDataRole.UserRole)] for i in range(self.list.count())]
        self.result, problem = None, "还没有图片。点“添加图片”，把文件拖进来，或按 Ctrl+V 粘贴"
        if chosen:
            self.dpr = max(d for _, d in chosen)
            try:
                self.result = join([a for a, _ in chosen], self.way.value() == "across",
                                   self.fit.value() == "same", int(self.gap.value()))
            except ValueError as e:
                problem = str(e)
        for b in self.outputs:
            b.setEnabled(self.result is not None)
        if self.result is None:
            self.board.setPixmap(QPixmap())
            self.board.setText(problem)
            self.status.setText("")
        else:
            h, w = self.result.shape[:2]
            self.status.setText(f"{len(chosen)} 张，拼成 {w} × {h}。在左侧拖动调整顺序")
            self._preview()

    def _preview(self) -> None:
        """短边放得下，长边滚动查看。"""
        h, w = self.result.shape[:2]
        room = self.scroll.viewport().size() - QSize(24, 24)
        k = room.height() / h if self.way.value() == "across" else room.width() / w
        k = min(max(k, 0.02), 1 / self.dpr, 16000 / max(h, w))
        real = max(self.devicePixelRatioF(), 1.0)
        size = max(1, round(w * min(k * real, 1))), max(1, round(h * min(k * real, 1)))
        pix = QPixmap.fromImage(from_bgr(cv2.resize(self.result, size, interpolation=cv2.INTER_AREA)))
        pix.setDevicePixelRatio(size[0] / max(w * k, 1))
        self.board.setPixmap(pix)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.result is not None:
            self._preview()

    def finish(self, action: str) -> None:
        if self.result is not None:
            self.finished.emit(action, from_bgr(self.result, self.dpr))
            if action != "save":  # 保存可能被取消，窗口留着
                self.close()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.remove()
        elif event.matches(QKeySequence.StandardKey.Paste):
            self.paste()
        elif event.matches(QKeySequence.StandardKey.Copy):
            self.finish("copy")
        elif event.matches(QKeySequence.StandardKey.Save):
            self.finish("save")
        elif event.key() == Qt.Key.Key_Escape:
            self.close()

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)
