"""标注选项：跟随工具的选项条（粗细、常用颜色）和自由取色面板。

直接画在截图遮罩里，不会被遮罩挡住。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QConicalGradient, QIcon, QImage, QIntValidator, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QSlider, QToolButton, QVBoxLayout, QWidget

from .annotate import text_size
from .beauty import BACKS, Beauty
from .icons import SIZE, icon
from .redact import KINDS

SWATCHES = ["#e5343d", "#f5822a", "#f7c325", "#2bb24c", "#17b8a6", "#1a7fe8", "#7a4fe0", "#e84fa0",
            "#000000", "#4a4f57", "#8a919c", "#c9ced6", "#ffffff", "#7b3f1d", "#0b3d91", "#0f6b35"]
PAD, CELL, GAP, COLS = 10, 22, 4, 8
MAX_WIDTH = 30
WIDTH = PAD * 2 + COLS * CELL + (COLS - 1) * GAP


class HexEdit(QLineEdit):
    def keyPressEvent(self, event) -> None:
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()  # 不让回车传给遮罩触发复制


class Palette(QWidget):
    picked = Signal(QColor)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.hue, self.sat, self.val = 0.0, 1.0, 1.0
        top = PAD + 2 * CELL + GAP + 10
        self.square = QRect(PAD, top, WIDTH - PAD * 2 - 24, 110)
        self.bar = QRect(self.square.right() + 9, top, 16, 110)
        bottom = self.square.bottom() + 10
        self.preview = QRect(PAD, bottom, 40, 26)
        self.hex = HexEdit(self)
        self.hex.setGeometry(PAD + 48, bottom, WIDTH - PAD * 2 - 48, 26)
        self.hex.setMaxLength(7)
        self.hex.setToolTip("输入色值，回车确定")
        self.hex.setStyleSheet("background: #fff; color: #222; border: 1px solid #c9ced6;"
                               "border-radius: 3px; padding: 2px 6px; font-size: 13px;")
        self.hex.returnPressed.connect(self._hex_entered)
        self.setFixedSize(WIDTH, bottom + 26 + PAD)
        self.dragging = ""
        self.hide()

    @property
    def color(self) -> QColor:
        return QColor.fromHsvF(self.hue, self.sat, self.val)

    def set_color(self, color: QColor) -> None:
        h, s, v, _ = color.getHsvF()
        if h >= 0:  # 灰色没有色相，保留原来的
            self.hue = min(h, 0.999)
        self.sat, self.val = s, v
        self.hex.setText(color.name().upper())
        self.update()

    def _pick(self, color: QColor) -> None:
        self.set_color(color)
        self.picked.emit(QColor(color.name()))

    def _hex_entered(self) -> None:
        text = self.hex.text().strip()
        color = QColor(text if text.startswith("#") else "#" + text)
        if color.isValid():
            self._pick(color)
        else:
            self.hex.setText(self.color.name().upper())

    @staticmethod
    def swatch_rect(i: int) -> QRect:
        return QRect(PAD + i % COLS * (CELL + GAP), PAD + i // COLS * (CELL + GAP), CELL, CELL)

    def mousePressEvent(self, event) -> None:
        event.accept()
        pos = event.position().toPoint()
        self.dragging = ""
        if event.button() != Qt.MouseButton.LeftButton:
            return
        for i, name in enumerate(SWATCHES):
            if self.swatch_rect(i).contains(pos):
                self._pick(QColor(name))
                self.hide()
                return
        if self.square.contains(pos):
            self.dragging = "square"
        elif self.bar.adjusted(-3, 0, 3, 0).contains(pos):
            self.dragging = "bar"
        self._drag_to(event.position())

    def mouseMoveEvent(self, event) -> None:
        event.accept()
        self._drag_to(event.position())

    def mouseReleaseEvent(self, event) -> None:
        event.accept()
        self.dragging = ""

    def _drag_to(self, pos: QPointF) -> None:
        def ratio(value: float, start: int, length: int) -> float:
            return min(max((value - start) / (length - 1), 0.0), 1.0)

        if self.dragging == "square":
            self.sat = ratio(pos.x(), self.square.left(), self.square.width())
            self.val = 1 - ratio(pos.y(), self.square.top(), self.square.height())
        elif self.dragging == "bar":
            self.hue = min(ratio(pos.y(), self.bar.top(), self.bar.height()), 0.999)
        else:
            return
        self.hex.setText(self.color.name().upper())
        self.update()
        self.picked.emit(QColor(self.color.name()))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#c9ced6"), 1))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        current = self.color.name()
        for i, name in enumerate(SWATCHES):
            chosen = name == current
            p.setPen(QPen(QColor("#1a7fe8" if chosen else "#c9ced6"), 2 if chosen else 1))
            p.setBrush(QColor(name))
            p.drawRoundedRect(QRectF(self.swatch_rect(i)).adjusted(1, 1, -1, -1), 3, 3)
        across = QLinearGradient(self.square.topLeft(), self.square.topRight())
        across.setColorAt(0, QColor("white"))
        across.setColorAt(1, QColor.fromHsvF(self.hue, 1, 1))
        down = QLinearGradient(self.square.topLeft(), self.square.bottomLeft())
        down.setColorAt(0, QColor(0, 0, 0, 0))
        down.setColorAt(1, QColor(0, 0, 0, 255))
        p.fillRect(self.square, across)
        p.fillRect(self.square, down)
        hues = QLinearGradient(self.bar.topLeft(), self.bar.bottomLeft())
        for i in range(7):
            hues.setColorAt(i / 6, QColor.fromHsvF(min(i / 6, 0.999), 1, 1))
        p.fillRect(self.bar, hues)
        p.setBrush(Qt.BrushStyle.NoBrush)
        at = QPointF(self.square.left() + self.sat * (self.square.width() - 1),
                     self.square.top() + (1 - self.val) * (self.square.height() - 1))
        p.setPen(QPen(QColor("black"), 1))
        p.drawEllipse(at, 6, 6)
        p.setPen(QPen(QColor("white"), 2))
        p.drawEllipse(at, 4.5, 4.5)
        y = self.bar.top() + self.hue * (self.bar.height() - 1)
        p.setPen(QPen(QColor("#222222"), 1.5))
        p.drawRoundedRect(QRectF(self.bar.left() - 2, y - 3, self.bar.width() + 4, 6), 2, 2)
        p.setPen(QPen(QColor("#c9ced6"), 1))
        p.setBrush(self.color)
        p.drawRoundedRect(QRectF(self.preview), 3, 3)


def draw_frame(p: QPainter, widget: QWidget) -> None:
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor("#c9ced6"), 1))
    p.setBrush(QColor("#ffffff"))
    p.drawRoundedRect(QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)


def rainbow_icon(dpr: float) -> QIcon:
    pix = QPixmap(round(20 * dpr), round(20 * dpr))
    pix.setDevicePixelRatio(dpr)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QConicalGradient(10, 10, 90)
    for i in range(7):
        gradient.setColorAt(i / 6, QColor.fromHsvF(min(i / 6, 0.999), 0.85, 1))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(gradient)
    p.drawEllipse(1, 1, 18, 18)
    p.end()
    return QIcon(pix)


class OptionBar(QWidget):
    """当前工具的粗细和颜色，显示在该工具图标旁边。"""
    picked = Signal(QColor)
    width_picked = Signal(int)
    more_clicked = Signal()
    COLORS = SWATCHES[:9] + ["#ffffff"]
    LEFT, STEP, SIDE, HEIGHT = 186, 25, 20, 36

    def __init__(self, parent: QWidget, dpr: float) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.color, self.is_text, self.is_lens = QColor(self.COLORS[0]), False, False
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(1, MAX_WIDTH)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setGeometry(42, 6, 88, 24)
        self.slider.valueChanged.connect(self.width_picked)
        self.more = QToolButton(self)
        self.more.setIcon(rainbow_icon(dpr))
        self.more.setIconSize(QSize(20, 20))
        self.more.setToolTip("更多颜色")
        self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more.setStyleSheet("QToolButton { border: none; border-radius: 3px; padding: 2px; }"
                                "QToolButton:hover { background: #e3e9f1; }")
        self.more.setGeometry(self.LEFT + len(self.COLORS) * self.STEP + 2, 5, 26, 26)
        self.more.clicked.connect(self.more_clicked)
        self.setFixedSize(self.more.x() + 26 + 8, self.HEIGHT)
        self.hide()

    def show_style(self, kind: str, color: QColor, width: int) -> None:
        self.color, self.is_text, self.is_lens = QColor(color), kind == "text", kind == "magnify"
        self.slider.blockSignals(True)
        self.slider.setValue(width)
        self.slider.blockSignals(False)
        self.slider.setToolTip("滚轮也可以调整")
        self.update()

    def swatch_rect(self, i: int) -> QRect:
        return QRect(self.LEFT + i * self.STEP, 8, self.SIDE, self.SIDE)

    def mousePressEvent(self, event) -> None:
        event.accept()
        for i, name in enumerate(self.COLORS):
            if self.swatch_rect(i).contains(event.position().toPoint()):
                self.picked.emit(QColor(name))

    def mouseMoveEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        event.accept()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        draw_frame(p, self)
        font = p.font()
        font.setPixelSize(13)
        p.setFont(font)
        p.setPen(QColor("#222222"))
        value = self.slider.value()
        middle = int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        p.drawText(QRect(10, 0, 32, self.HEIGHT), middle, "字号" if self.is_text else "倍数" if self.is_lens else "粗细")
        p.drawText(QRect(136, 0, 40, self.HEIGHT), middle,
                   str(text_size(value)) if self.is_text else f"{1 + value * 0.25:g}" if self.is_lens else str(value))
        p.fillRect(QRect(self.LEFT - 11, 9, 1, 18), QColor("#d5dae1"))
        for i, name in enumerate(self.COLORS):
            chosen = name == self.color.name()
            p.setPen(QPen(QColor("#1a7fe8" if chosen else "#c9ced6"), 2 if chosen else 1))
            p.setBrush(QColor(name))
            box = QRectF(self.swatch_rect(i))
            p.drawRoundedRect(box if chosen else box.adjusted(1.5, 1.5, -1.5, -1.5), 3, 3)
        if self.color.name() not in self.COLORS:  # 自定义颜色画在“更多颜色”下面
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.color)
            p.drawRect(QRect(self.more.x() + 3, self.HEIGHT - 6, 20, 3))


class FormBar(QWidget):
    """聚光灯和马赛克的形状选项，显示在工具图标旁边。"""
    picked = Signal(str)
    width_picked = Signal(int)
    TIPS = {"rect": "矩形（按住 Shift 画正方形）", "ellipse": "椭圆（按住 Shift 画正圆）",
            "free": "自由圈选（按住鼠标圈出范围）", "brush": "涂抹（滚轮调整笔刷粗细）"}
    FORMS = {"spotlight": ("rect", "ellipse", "free"), "mosaic": ("rect", "ellipse", "brush"), "magnify": ("rect", "ellipse"), "eraser": ()}

    def __init__(self, parent: QWidget, dpr: float) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet("QToolButton { border: none; border-radius: 3px; padding: 4px; }"
                           "QToolButton:hover { background: #e3e9f1; }"
                           "QToolButton:checked { background: #1a7fe8; }")
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 3, 4, 3)
        row.setSpacing(2)
        self.buttons = {}
        for form, tip in self.TIPS.items():
            b = QToolButton(self)
            b.setIcon(icon(f"light_{form}", dpr))
            b.setIconSize(QSize(SIZE, SIZE))
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, f=form: self.picked.emit(f))
            row.addWidget(b)
            self.buttons[form] = b
        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(1, MAX_WIDTH)
        self.slider.setFixedWidth(88)
        self.slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.slider.setToolTip("笔刷粗细，滚轮也可以调整")
        self.slider.valueChanged.connect(self.width_picked)
        row.addWidget(self.slider)
        self.hide()

    def show_form(self, kind: str, form: str, width: int) -> None:
        for key, b in self.buttons.items():
            b.setVisible(key in self.FORMS[kind])
            b.setChecked(key == form)
        self.slider.blockSignals(True)
        self.slider.setValue(width)
        self.slider.blockSignals(False)
        self.slider.setVisible(form == "brush" or kind == "eraser")
        self.layout().activate()
        self.adjustSize()

    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        event.accept()

    def paintEvent(self, _event) -> None:
        draw_frame(QPainter(self), self)


class WordsEdit(QLineEdit):
    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            event.ignore()  # 交给遮罩关闭面板
            return
        super().keyPressEvent(event)
        event.accept()  # 方向键、回车、Ctrl+S 等不能传给遮罩


class RedactPanel(QWidget):
    """自动打码的选项：遮哪几类，以及用户自己指定的内容。改动后立即生效。"""
    changed = Signal()

    def __init__(self, parent: QWidget, off: set[str], words: str) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet(
            "QLabel { color: #7a828e; font-size: 12px; }"
            "QToolButton { border: 1px solid #d5dae1; border-radius: 12px; padding: 3px 11px; color: #4a4f57;"
            " background: #ffffff; font-size: 13px; }"
            "QToolButton:hover { border-color: #1a7fe8; }"
            "QToolButton:checked { background: #e8f1fd; border-color: #1a7fe8; color: #1a7fe8; }"
            "QLineEdit { background: #ffffff; color: #1f2329; border: 1px solid #d5dae1; border-radius: 5px;"
            " padding: 5px 8px; font-size: 13px; }"
            "QLineEdit:focus { border-color: #1a7fe8; }")
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.chips = {}
        for kind, name in KINDS.items():
            b = QToolButton(self)
            b.setText(name)
            b.setCheckable(True)
            b.setChecked(kind not in off)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setToolTip(f"点击选择是否遮住{name}")
            b.clicked.connect(self.changed)
            row.addWidget(b)
            self.chips[kind] = b
        row.addStretch(1)
        box.addLayout(row)
        self.words = WordsEdit(words, self)
        self.words.setPlaceholderText("还要打码的内容，多个用逗号隔开，例如：张三，ZY*，备注：")
        self.words.setMaxLength(500)
        box.addWidget(self.words)
        box.addWidget(QLabel("直接写文字：找到就遮住　　* 代表任意字母和数字　　以冒号结尾：遮住它后面的内容，或列表里这一整列"))
        self.wait = QTimer(self)
        self.wait.setSingleShot(True)
        self.wait.setInterval(400)  # 停止输入后再查找
        self.wait.timeout.connect(self.changed)
        self.words.textEdited.connect(lambda _: self.wait.start())
        self.words.returnPressed.connect(self._now)
        self.adjustSize()
        self.hide()

    def _now(self) -> None:
        self.wait.stop()
        self.changed.emit()

    @property
    def off(self) -> set[str]:
        return {k for k, b in self.chips.items() if not b.isChecked()}

    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        event.accept()

    def paintEvent(self, _event) -> None:
        draw_frame(QPainter(self), self)


CHIPS = ("QLabel { color: #7a828e; font-size: 12px; }"
         "QToolButton { border: 1px solid #d5dae1; border-radius: 12px; padding: 3px 11px; color: #4a4f57;"
         " background: #ffffff; font-size: 13px; }"
         "QToolButton:hover { border-color: #1a7fe8; }"
         "QToolButton:checked { background: #e8f1fd; border-color: #1a7fe8; color: #1a7fe8; }"
         "QLineEdit { background: #ffffff; color: #1f2329; border: 1px solid #d5dae1; border-radius: 5px;"
         " padding: 5px 8px; font-size: 13px; }"
         "QLineEdit:focus { border-color: #1a7fe8; }")


class FloatPanel(QWidget):
    """工具图标或标签旁边弹出的小面板。"""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setStyleSheet(CHIPS)
        self.hide()

    def chip(self, text: str, tip: str, slot, checkable: bool = False) -> QToolButton:
        b = QToolButton(self)
        b.setText(text)
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(lambda _=False: slot())
        return b

    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        event.accept()

    def wheelEvent(self, event) -> None:
        event.accept()

    def paintEvent(self, _event) -> None:
        draw_frame(QPainter(self), self)


RATIOS = {"自由": None, "1:1": 1.0, "4:3": 4 / 3, "3:2": 3 / 2, "16:9": 16 / 9}


class SizePanel(FloatPanel):
    """精确设定选区：宽高、比例和常用尺寸，单位是图片的实际像素。"""
    applied = Signal(int, int)
    ratio_picked = Signal(object)  # 宽高比，None 表示不限制
    saved_changed = Signal(list)
    area_wanted = Signal()
    MOST = 6

    def __init__(self, parent: QWidget, saved: list[tuple[int, int]]) -> None:
        super().__init__(parent)
        self.saved, self.ratio = list(saved), None
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 10, 12, 10)
        box.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.w_edit, self.h_edit = WordsEdit(self), WordsEdit(self)
        for text, edit in (("宽", self.w_edit), ("高", self.h_edit)):
            edit.setValidator(QIntValidator(1, 99999, self))
            edit.setFixedWidth(66)
            edit.returnPressed.connect(self.apply)
            row.addWidget(QLabel(text))
            row.addWidget(edit)
        self.w_edit.textEdited.connect(lambda: self._follow(True))
        self.h_edit.textEdited.connect(lambda: self._follow(False))
        row.addWidget(self.chip("确定", "回车", self.apply))
        row.addWidget(self.chip("记住这个尺寸", "加到下面的常用尺寸里", self.remember))
        self.area_chip = self.chip("记住这个区域", "位置和大小都记住，以后按快捷键直接截这一块", self.area_wanted.emit)
        row.addWidget(self.area_chip)
        row.addStretch(1)
        box.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(QLabel("比例"))
        self.ratios = {}
        for name, value in RATIOS.items():
            self.ratios[name] = self.chip(name, "拖动选区时保持这个比例" if value else "不限制比例",
                                          lambda n=name: self.pick_ratio(n), True)
            row.addWidget(self.ratios[name])
        self.ratios["自由"].setChecked(True)
        row.addStretch(1)
        box.addLayout(row)
        self.sizes = QHBoxLayout()
        self.sizes.setSpacing(6)
        box.addLayout(self.sizes)
        self._fill()

    def _fill(self) -> None:
        while self.sizes.count():
            old = self.sizes.takeAt(0).widget()
            if old:
                old.hide()
                old.deleteLater()
        for size in self.saved:
            b = self.chip(f"{size[0]}×{size[1]}", "点击使用，右键移除", lambda s=size: self.applied.emit(*s))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(lambda _, s=size: self._forget(s))
            self.sizes.addWidget(b)
        self.sizes.addStretch(1)
        self.layout().activate()
        self.adjustSize()

    def show_size(self, w: int, h: int) -> None:
        self.w_edit.setText(str(w))
        self.h_edit.setText(str(h))

    @property
    def value(self) -> tuple[int, int] | None:
        w, h = self.w_edit.text(), self.h_edit.text()
        return (int(w), int(h)) if w and h and int(w) and int(h) else None

    def _follow(self, by_width: bool) -> None:
        source, other = (self.w_edit, self.h_edit) if by_width else (self.h_edit, self.w_edit)
        if self.ratio and source.text():
            other.setText(str(max(1, round(int(source.text()) / self.ratio if by_width else int(source.text()) * self.ratio))))

    def apply(self) -> None:
        if self.value:
            self.applied.emit(*self.value)

    def pick_ratio(self, name: str) -> None:
        self.ratio = RATIOS[name]
        for key, b in self.ratios.items():
            b.setChecked(key == name)
        self.ratio_picked.emit(self.ratio)

    def remember(self) -> None:
        if self.value and self.value not in self.saved:
            self.saved = [*self.saved, self.value][-self.MOST:]
            self._fill()
            self.saved_changed.emit(self.saved)

    def _forget(self, size: tuple[int, int]) -> None:
        self.saved = [s for s in self.saved if s != size]
        QTimer.singleShot(0, self._fill)  # 等这次右键处理完再删按钮
        self.saved_changed.emit(self.saved)


class BeautyPanel(FloatPanel):
    """美化选项，左侧是当前选区的效果预览。"""
    changed = Signal()
    turned_off = Signal()

    def __init__(self, parent: QWidget, beauty: Beauty, dpr: float) -> None:
        super().__init__(parent)
        self.beauty = beauty
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(14)
        self.preview = QLabel(self)
        self.preview.setFixedSize(190, 130)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("background: #e4e7ec; border-radius: 4px;")
        row.addWidget(self.preview)
        side = QVBoxLayout()
        side.setSpacing(8)
        row.addLayout(side)
        self.sliders = {}
        for key, name, most in (("radius", "图片圆角", 40), ("outer", "外框圆角", 60), ("shadow", "阴影", 40),
                                ("margin", "边距", 100)):
            line = QHBoxLayout()
            line.setSpacing(8)
            line.addWidget(QLabel(name))
            slider = QSlider(Qt.Orientation.Horizontal, self)
            slider.setRange(0, most)
            slider.setValue(getattr(beauty, key))
            slider.setFixedWidth(150)
            slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            number = QLabel(str(slider.value()))
            number.setFixedWidth(24)
            slider.valueChanged.connect(lambda v, k=key, n=number: self._set(k, v, n))
            line.addWidget(slider)
            line.addWidget(number)
            side.addLayout(line)
            self.sliders[key] = slider
        line = QHBoxLayout()
        line.setSpacing(5)
        line.addWidget(QLabel("背景"))
        self.backs = {}
        for key, (tip, colors) in BACKS.items():
            b = QToolButton(self)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setIcon(self._swatch(colors, dpr))
            b.setIconSize(QSize(18, 18))
            b.setStyleSheet("QToolButton { border: 2px solid transparent; border-radius: 5px; padding: 1px; }"
                            "QToolButton:checked { border-color: #1a7fe8; background: transparent; }")
            b.setChecked(key == beauty.back)
            b.clicked.connect(lambda _=False, k=key: self._set("back", k))
            line.addWidget(b)
            self.backs[key] = b
        line.addStretch(1)
        side.addLayout(line)
        line = QHBoxLayout()
        line.addWidget(QLabel("复制、保存、贴图时生效"))
        line.addStretch(1)
        line.addWidget(self.chip("关闭美化", "以后截图不再美化", self.turned_off.emit))
        side.addLayout(line)
        self.adjustSize()

    @staticmethod
    def _swatch(colors: tuple, dpr: float) -> QIcon:
        pix = QPixmap(round(18 * dpr), round(18 * dpr))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(0.5, 0.5, 17, 17)
        path = QPainterPath()
        path.addRoundedRect(box, 4, 4)
        if colors:
            flow = QLinearGradient(box.topLeft(), box.bottomRight())
            flow.setColorAt(0, QColor(colors[0]))
            flow.setColorAt(1, QColor(colors[-1]))
            p.fillPath(path, flow)
        else:  # 透明用棋盘格表示
            p.setClipPath(path)
            for x in range(3):
                for y in range(3):
                    p.fillRect(QRectF(x * 6, y * 6, 6, 6), QColor("#ffffff" if (x + y) % 2 else "#c3c9d2"))
            p.setClipping(False)
        p.setPen(QPen(QColor("#c9ced6"), 1))
        p.drawPath(path)
        p.end()
        return QIcon(pix)

    def _set(self, key: str, value, number: QLabel | None = None) -> None:
        setattr(self.beauty, key, value)
        if number:
            number.setText(str(value))
        for name, b in self.backs.items():
            b.setChecked(name == self.beauty.back)
        self.changed.emit()

    def show_sample(self, image: QImage) -> None:
        """image 是没有美化的选区。先缩小再处理，拖动滑块时才跟手。"""
        dpr = max(self.devicePixelRatioF(), 1.0)
        m = 2 * self.beauty.margin * image.devicePixelRatio()
        k = min(180 * dpr / (image.width() + m), 120 * dpr / (image.height() + m), 1)
        small = image.scaled(max(1, round(image.width() * k)), max(1, round(image.height() * k)),
                             Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        small.setDevicePixelRatio(image.devicePixelRatio())
        out = QPixmap.fromImage(self.beauty.apply(small, k))
        out.setDevicePixelRatio(dpr)
        self.preview.setPixmap(out)
