"""贴图窗口：置顶、拖动、缩放、透明度、原文与译文切换。"""
from __future__ import annotations

import re
import sys
from math import ceil

from PySide6.QtCore import (QEvent, QPoint, QPointF, QRect, QRectF, QSize, QSizeF, Qt, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import (QColor, QDesktopServices, QGuiApplication, QImage, QKeySequence, QPainter, QPainterPath, QPen,
                           QTextBlockFormat, QTextCursor, QTransform)
from PySide6.QtWidgets import QTextEdit, QToolButton, QToolTip, QWidget

from . import winmove
from .beauty import see_through
from .icons import SIZE, icon
from .menu import RED, Menu
from .ocr import Block, Line
from .render import render_translation


TURNS = {Qt.Key.Key_1: ("向左旋转 90°", QTransform().rotate(-90)),
         Qt.Key.Key_2: ("向右旋转 90°", QTransform().rotate(90)),
         Qt.Key.Key_3: ("水平翻转", QTransform().scale(-1, 1)),
         Qt.Key.Key_4: ("垂直翻转", QTransform().scale(1, -1))}
CURSORS = {"l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
           "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
           "lt": Qt.CursorShape.SizeFDiagCursor, "rb": Qt.CursorShape.SizeFDiagCursor,
           "rt": Qt.CursorShape.SizeBDiagCursor, "lb": Qt.CursorShape.SizeBDiagCursor}
SCREEN_EVENTS = (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.DevicePixelRatioChange)
FORWARDED = (Qt.Key.Key_Escape, Qt.Key.Key_Space, Qt.Key.Key_Tab)


_closing: set[QWidget] = set()


def hold(widget: QWidget) -> None:
    """关闭后仍保留引用，直到 Qt 真正销毁它。

    否则最后一个引用可能在它的右键菜单里：菜单销毁时放掉引用，贴图随即被删除，
    贴图又去删除自己的菜单，同一个菜单删了两次，整个程序崩溃。
    """
    if widget not in _closing:
        _closing.add(widget)
        widget.destroyed.connect(lambda: _closing.discard(widget))


def turned(image: QImage, change: QTransform) -> QImage:
    out = image.transformed(change)
    out.setDevicePixelRatio(image.devicePixelRatio())
    return out


def beside(pin: QRect, size: QSize, area: QRect, gap: int = 6) -> QPoint:
    """面板位置：依次尝试右、左、下、上，都放不下时贴着屏幕右侧。"""
    y = max(area.top(), min(pin.top(), area.bottom() - size.height() + 1))
    x = max(area.left(), min(pin.left(), area.right() - size.width() + 1))
    for pos in (QPoint(pin.right() + 1 + gap, y), QPoint(pin.left() - gap - size.width(), y),
                QPoint(x, pin.bottom() + 1 + gap), QPoint(x, pin.top() - gap - size.height())):
        if area.contains(QRect(pos, size)):
            return pos
    return QPoint(area.right() - size.width() + 1, y)


class SidePanel(QTextEdit):
    """贴图旁边的文字面板，显示译文或识别出的原文，可以选中复制。"""

    def __init__(self, pin: "PinWindow") -> None:
        super().__init__(None)
        self.pin = pin
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setReadOnly(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setStyleSheet("QTextEdit { background: #ffffff; color: #222222; font-size: 14px;"
                           "border: 1px solid #1a7fe8; padding: 4px; }"
                           "QToolButton { background: #ffffff; border: none; padding: 3px; }"
                           "QToolButton:hover { background: #e3e9f1; }")
        self.setViewportMargins(0, 0, 28, 0)  # 右侧留给复制按钮
        self.edit_btn = QToolButton(self)
        self.edit_btn.setIcon(icon("pen", max(pin.devicePixelRatioF(), 1.0)))
        self.edit_btn.setIconSize(QSize(SIZE - 2, SIZE - 2))
        self.edit_btn.setToolTip("修改原文和译文")
        self.edit_btn.setCursor(Qt.CursorShape.ArrowCursor)
        self.edit_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.edit_btn.clicked.connect(lambda: pin.edit_requested.emit(pin))
        self.copy_btn = QToolButton(self)
        self.copy_btn.setIcon(icon("copy", max(pin.devicePixelRatioF(), 1.0)))
        self.copy_btn.setIconSize(QSize(SIZE - 2, SIZE - 2))
        self.copy_btn.setToolTip("复制全部")
        self.copy_btn.setCursor(Qt.CursorShape.ArrowCursor)
        self.copy_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.copy_btn.clicked.connect(self.copy_all)

    def copy_all(self) -> None:
        QGuiApplication.clipboard().setText(self.toPlainText())
        QToolTip.showText(self.copy_btn.mapToGlobal(QPoint(0, self.copy_btn.height())), "已复制")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.copy_btn.adjustSize()
        self.copy_btn.move(self.width() - self.copy_btn.width() - 4, 4)
        self.edit_btn.adjustSize()
        self.edit_btn.move(self.copy_btn.x(), self.copy_btn.geometry().bottom() + 2)

    def set_text(self, text: str) -> None:
        if text == self.toPlainText():
            return  # 保留用户的选区和滚动位置
        self.setPlainText(text)
        fmt = QTextBlockFormat()
        fmt.setBottomMargin(6)
        cursor = QTextCursor(self.document())
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.mergeBlockFormat(fmt)

    def follow(self) -> None:
        rect = self.pin.geometry()
        screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        width = min(max(rect.width(), 260), 460)
        doc = self.document().clone()
        doc.setTextWidth(width - 62)  # 边框、内边距、滚动条和复制按钮
        height = min(max(int(doc.size().height()) + 16, 64), int(area.height() * 0.7))
        size = QSize(width, height)
        self.setGeometry(QRect(beside(rect, size, area), size))

    def event(self, event) -> bool:
        # Tab 会先被当作切换焦点，所以在这里统一转给贴图处理
        if event.type() == QEvent.Type.KeyPress and event.key() in FORWARDED:
            self.pin.keyPressEvent(event)
            return True
        if (event.type() == QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Copy)
                and not self.textCursor().hasSelection()):
            self.copy_all()
            return True
        return super().event(event)

    def contextMenuEvent(self, event) -> None:
        self.pin.open_menu(event.globalPos())


class PinWindow(QWidget):
    qr_requested = Signal(object)
    edit_requested = Signal(object)
    join_requested = Signal()
    table_requested = Signal(object)
    annotate_requested = Signal(object)
    view_changed = Signal(bool)  # True 表示译文显示在旁边
    translate_requested = Signal(object)
    cancel_requested = Signal(object)
    ocr_requested = Signal(object)
    save_requested = Signal(QImage)
    beauty_requested = Signal(QImage)
    closed = Signal(object)

    def __init__(self, image: QImage, pos: QPoint | None = None, side: bool = False) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.image = image
        self.shaped = see_through(image)  # 四角透明的图：窗口也透明，不画方形边框
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, self.shaped)
        self.translated: QImage | None = None
        self.blocks = []
        self.show_translation = False
        self.side = side
        self.show_text = False  # 面板显示识别出的原文，优先于译文
        self.panel: SidePanel | None = None
        self.status = ""
        self._spin = 0  # 转圈的角度
        self._over_stop = False  # 鼠标在取消按钮上
        self._spinner = QTimer(self)
        self._spinner.timeout.connect(self._turn_spinner)
        self.scale = 1.0
        self.turn = QTransform()  # 识别之后又旋转、翻转了多少
        self.click_through = False
        self._drag: QPoint | None = None
        self._native: tuple[int, int] | None = None  # 拖动时鼠标抓住的位置，物理像素
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.timeout.connect(self._follow_screen)
        self.tucked = False  # 被“隐藏所有贴图”藏起来了
        self.locked = False  # 锁定后不能移动、缩放和误关
        self._thumb: tuple[QPoint, QPoint] | None = None  # 缩略图状态：(原来的位置, 变成缩略图时的位置)
        self._grip = ""  # 正在拖动的边：l r t b 的组合
        self._hint = ""  # 缩放时短暂显示的百分比
        self._hint_timer = QTimer(self)
        self._hint_timer.setSingleShot(True)
        self._hint_timer.timeout.connect(self._clear_hint)
        self.setMouseTracking(True)
        self._cursor = QPoint()  # 拖动时鼠标的位置
        self._dpr = max(image.devicePixelRatio(), 1.0)  # 当前屏幕的缩放比例，决定占多少逻辑尺寸
        self.resize(self._size())
        if pos is None:
            area = (QGuiApplication.screenAt(self.cursor().pos())
                    or QGuiApplication.primaryScreen()).availableGeometry()
            pos = area.center() - self.rect().center()
        self.move(pos)

    def _exact(self) -> QSizeF:
        """按原始像素显示时的准确逻辑尺寸：图片 1 个像素对应屏幕 1 个像素，换屏幕也一样大。"""
        k = self.scale / self._dpr
        return QSizeF(self.image.width() * k, self.image.height() * k)

    def _size(self) -> QSize:
        """窗口只能是整数大小，向上取整；图片仍按准确尺寸画，不会被拉伸。"""
        if self._thumb:
            return self._thumb_size()
        s = self._exact()
        return QSize(max(16, ceil(round(s.width(), 3))), max(16, ceil(round(s.height(), 3))))

    def _thumb_size(self) -> QSize:
        """长边 110，太细长的截掉一部分，保证看得见、点得到。"""
        w, h = self.image.width(), self.image.height()
        k = min(110 / max(w, h), 1 / self._dpr)
        return QSize(max(48, round(w * k)), max(48, round(h * k)))

    def set_thumb(self, on: bool) -> None:
        if on == bool(self._thumb):
            return
        if on:
            center = self.geometry().center()
            before = self.pos()
            self._thumb = (before, before)
            self.resize(self._size())
            cursor = self.cursor().pos()
            at = (cursor if QRect(before, QPoint(2 * center.x() - before.x(), 2 * center.y() - before.y())
                                  ).contains(cursor) else center) - self.rect().center()
            self.move(at)
            self._thumb = (before, at)
        else:
            before, at = self._thumb
            moved = self.pos() - at  # 缩略图被拖到别处时，展开后也跟过去
            self._thumb = None
            self.resize(self._size())
            self.move(before + moved)
        self._sync_panel()
        self.update()

    def set_locked(self, on: bool) -> None:
        self.locked = on
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._hint = "已锁定（L 解锁）" if on else "已解锁"
        self._hint_timer.start(1500)
        self.update()

    def nativeEvent(self, kind, message):
        # 拖到缩放比例不同的屏幕时，系统默认会把窗口按比例放大或缩小
        if sys.platform == "win32" and winmove.answer_dpi_size(
                int(message), (ceil(self._size().width() * self._dpr), ceil(self._size().height() * self._dpr))):
            return True, 1
        return False, 0

    def event(self, event) -> bool:
        done = super().event(event)
        if event.type() in SCREEN_EVENTS and self.isVisible() and self._misfit():
            self._settle.start()  # 等系统把窗口换到新屏幕后再调整，否则会被它的默认处理覆盖
        return done

    def _misfit(self) -> bool:
        return abs(self.devicePixelRatioF() - self._dpr) > 0.01 or self.size() != self._size()

    def _follow_screen(self) -> None:
        if not self.isVisible() or not self._misfit():
            return
        ratio, self._dpr = self._dpr / self.devicePixelRatioF(), self.devicePixelRatioF()
        self.resize(self._size())
        if self._drag is not None and self._native is None:  # 鼠标仍然抓着图片上的同一点
            self._drag = QPoint(round(self._drag.x() * ratio), round(self._drag.y() * ratio))
            self.move(self._cursor - self._drag)
        self.update()

    @property
    def shown(self) -> QImage:
        cover = self.show_translation and self.translated and not self.side
        return self.translated if cover else self.image

    def fit(self) -> None:
        """图片比屏幕大时缩小到放得下，并居中。"""
        area = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        self.scale = min(1.0, area.width() * 0.9 / self.width(), area.height() * 0.9 / self.height())
        self.resize(self._size())
        self.move(area.center() - self.rect().center())

    @property
    def busy(self) -> bool:
        return self.status.endswith("…")

    def stopped(self) -> None:
        """识别或翻译已经取消。"""
        self._hint = "已取消"
        self._hint_timer.start(1500)
        self.set_status("")

    def _chip(self) -> tuple[str, QRect, QRect]:
        """左上角的提示：文字、整体位置、取消按钮的位置。贴图太窄时只留转圈和叉。"""
        text = self.status.rstrip("…") if self.busy else self.status or self._hint
        fm, high, gap = self.fontMetrics(), 28, 6
        wide = fm.horizontalAdvance(text)
        if not self.busy:
            return text, QRect(gap, gap, wide + 24, high), QRect()
        stop = 30 + fm.horizontalAdvance("取消")
        left = 34 + wide + 10
        if gap * 2 + left + stop > self.width():
            text, left, stop = "", 32, 28
        return text, QRect(gap, gap, left + stop, high), QRect(gap + left, gap, stop, high)

    def _paint_chip(self, p: QPainter) -> None:
        text, box, stop = self._chip()
        if not text and not self.busy:
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(box), 14, 14)
        p.fillPath(shape, QColor(38, 43, 51, 245))
        p.setPen(QPen(QColor(255, 255, 255, 70), 1))
        p.drawPath(shape)
        left = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        if not self.busy:
            p.setPen(QColor("#ffffff"))
            p.drawText(box.adjusted(12, 0, 0, 0), int(left), text)
            return
        ring = QRectF(box.x() + 11, box.center().y() - 6, 13, 13)
        p.setPen(QPen(QColor(255, 255, 255, 60), 2))
        p.drawEllipse(ring)
        p.setPen(QPen(QColor("#4da3ff"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(ring, -self._spin * 16, 100 * 16)
        p.setPen(QColor("#ffffff"))
        p.drawText(box.adjusted(34, 0, 0, 0), int(left), text)
        if self._over_stop:
            p.save()
            p.setClipRect(stop)
            p.fillPath(shape, QColor(255, 255, 255, 38))
            p.restore()
        p.fillRect(QRectF(stop.x(), box.y() + 8, 1, box.height() - 16), QColor(255, 255, 255, 60))
        color = "#ffffff" if self._over_stop else "#c9ced6"
        icon("cancel", max(self._dpr, 1.0), color).paint(p, QRect(stop.x() + 7, box.y() + 7, 14, 14))
        if text:
            p.setPen(QColor(color))
            p.drawText(stop.adjusted(23, 0, 0, 0), int(left), "取消")

    def _turn_spinner(self) -> None:
        self._spin = (self._spin + 12) % 360
        self.update(self._chip()[1].adjusted(-1, -1, 1, 1))

    def _on_stop(self, pos: QPoint) -> bool:
        return self.busy and self._chip()[2].contains(pos)

    def set_status(self, text: str) -> None:
        self.status = text
        if self.busy:
            self._spinner.start(33)
        else:
            self._spinner.stop()
            self._over_stop = False
        self.update()

    def set_translation(self, blocks, image: QImage | None) -> None:
        self.blocks, self.translated, self.turn = blocks, image, QTransform()
        self.show_translation = image is not None
        if image is not None:
            self.show_text = False
        self._sync_panel()
        self.set_status("" if image else ("没有需要翻译的内容" if blocks else "没有识别到文字"))

    def state(self) -> dict:
        """关闭前的样子，用于恢复。"""
        self.set_thumb(False)
        return {"image": self.image, "translated": self.translated, "blocks": self.blocks, "turn": self.turn, "side": self.side,
                "show_translation": self.show_translation, "show_text": self.show_text,
                "scale": self.scale, "opacity": self.windowOpacity(), "pos": self.pos()}

    def apply_state(self, s: dict) -> None:
        for key in ("image", "translated", "blocks", "turn", "side", "show_translation", "show_text", "scale"):
            setattr(self, key, s[key])
        self.setWindowOpacity(s["opacity"])
        self.resize(self._size())
        self.move(s["pos"])
        self._sync_panel()
        self.update()

    def transform(self, change: QTransform) -> None:
        """旋转或翻转，译文图一起变，中心位置不动。"""
        if self.busy:
            return  # 正在识别，转了以后位置对不上
        center = self.geometry().center()
        self.turn = self.turn * change
        self.image = turned(self.image, change)
        if self.translated:
            self.translated = turned(self.translated, change)
        self.resize(self._size())
        self.move(center - self.rect().center())
        self.update()

    def replace_image(self, image: QImage) -> None:
        """标注完成后换成新图，之前的识别和翻译结果作废。"""
        self.image, self.translated, self.blocks = image, None, []
        self.show_translation = self.show_text = False
        self._sync_panel()
        self.resize(self._size())
        self.set_status("")

    @property
    def editable(self) -> bool:
        """有识别出的文字，并且知道它们在图上的位置（二维码内容没有位置）。"""
        return any(b.lines and b.rect != (0, 0, 1, 1) for b in self.blocks)

    def refresh_blocks(self, redraw: bool = True, show: bool = False) -> None:
        """原文或译文被修改后，更新贴图和旁边的文字。show 表示切换到译文。"""
        if redraw:
            back, _ = self.turn.inverted()
            done = any(b.translation for b in self.blocks)
            self.translated = (turned(render_translation(turned(self.image, back), self.blocks), self.turn)
                               if done else None)
            self.show_translation = self.translated is not None and (self.show_translation or show)
            if show and done:
                self.show_text = False
        self._sync_panel()
        self.update()

    def set_codes(self, texts: list[str]) -> None:
        if texts:
            self.set_text([Block([Line(t, 0, 0, 1, 1)]) for t in texts])
        else:
            self.set_status("没有识别到二维码或条码")

    def set_text(self, blocks) -> None:
        self.blocks, self.turn = blocks, QTransform()
        self.show_text = bool(blocks)
        self._sync_panel()
        self.set_status("" if blocks else "没有识别到文字")

    def toggle_text(self) -> None:
        self.show_text = not self.show_text and bool(self.blocks)
        self._sync_panel()

    def toggle(self) -> None:
        if not self.translated:
            self.toggle_text()
        else:
            if self.side and self.show_text:  # 面板从原文换成译文
                self.show_text, self.show_translation = False, True
            else:
                self.show_translation = not self.show_translation
            self._sync_panel()
            self.update()

    def set_side(self, on: bool) -> None:
        """切换译文位置，同时让译文显示出来。"""
        self.side = on
        self.show_text = False
        self.show_translation = self.translated is not None
        self._sync_panel()
        self.update()
        self.view_changed.emit(on)

    def set_tucked(self, on: bool) -> None:
        """暂时藏起来，内容、位置和大小都不变。"""
        self.tucked = on
        self.setVisible(not on)
        self._sync_panel()
        if not on:
            self._settle.start()  # 藏着的时候屏幕缩放可能变了

    def _sync_panel(self) -> None:
        if self._thumb or self.tucked:
            if self.panel:
                self.panel.hide()
            return
        beside_translation = self.side and self.show_translation and self.translated
        if self.show_text or beside_translation:
            if self.panel is None:
                self.panel = SidePanel(self)
            self.panel.set_text("\n".join(
                b.text if self.show_text else b.translation or b.text for b in self.blocks))
            self.panel.setWindowFlag(Qt.WindowType.WindowTransparentForInput, self.click_through)
            self.panel.edit_btn.setVisible(self.editable)
            self.panel.follow()
            self.panel.show()
        elif self.panel:
            self.panel.hide()

    def moveEvent(self, _event) -> None:
        if self.panel and self.panel.isVisible():
            self.panel.follow()

    def resizeEvent(self, _event) -> None:
        if self.panel and self.panel.isVisible():
            self.panel.follow()

    def set_click_through(self, on: bool) -> None:
        self.click_through = on
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, on)
        self.setVisible(not self.tucked)
        self._sync_panel()

    def zoom(self, factor: float, anchor: QPoint) -> None:
        if self.locked or self._thumb:
            return
        old = self.size()
        self.scale = min(max(self.scale * factor, 0.1), 8.0)
        self._show_scale()
        new = self._size()
        # 以鼠标所在点为中心缩放
        dx = round(anchor.x() * (1 - new.width() / old.width()))
        dy = round(anchor.y() * (1 - new.height() / old.height()))
        self.setGeometry(QRect(self.pos() + QPoint(dx, dy), new))
        self.update()

    def _show_scale(self) -> None:
        self._hint = f"{round(self.scale * 100)}%"
        self._hint_timer.start(1000)
        self.update()

    def _clear_hint(self) -> None:
        self._hint = ""
        self.update()

    def _edge(self, pos: QPoint) -> str:
        """鼠标在哪条边或哪个角上。很小的贴图边缘范围也小，留出中间用来拖动。"""
        if self.locked or self._thumb:
            return ""
        w, h = self.width(), self.height()
        near_x, near_y = min(8, w // 5), min(8, h // 5)
        x = "l" if pos.x() < near_x else "r" if pos.x() >= w - near_x else ""
        y = "t" if pos.y() < near_y else "b" if pos.y() >= h - near_y else ""
        return x + y

    def _stretch(self, at: QPoint) -> None:
        """拖动边框缩放，保持宽高比，对面的边不动。"""
        g, k = self.geometry(), self._dpr
        sizes = []
        if "l" in self._grip or "r" in self._grip:
            width = at.x() - g.left() if "r" in self._grip else g.right() + 1 - at.x()
            sizes.append(width * k / self.image.width())
        if "t" in self._grip or "b" in self._grip:
            height = at.y() - g.top() if "b" in self._grip else g.bottom() + 1 - at.y()
            sizes.append(height * k / self.image.height())
        self.scale = min(max(max(sizes), 0.1), 8.0)
        self._show_scale()
        new = self._size()
        left = g.right() + 1 - new.width() if "l" in self._grip else g.left()
        top = g.bottom() + 1 - new.height() if "t" in self._grip else g.top()
        self.setGeometry(QRect(QPoint(left, top), new))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        original = abs(self.scale - 1) < 1e-6  # 原始大小时逐像素照搬，不做平滑，文字最清楚
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.scale < 3 and not original)
        img = self.shown
        if not self.shaped:
            p.fillRect(self.rect(), QColor("#1a7fe8"))  # 取整多出来的不到 1 像素，和边框同色
        if self._thumb:
            k = min(img.width() / self.width(), img.height() / self.height())
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(QRectF(self.rect()), img, QRectF(0, 0, self.width() * k, self.height() * k))
        else:
            p.drawImage(QRectF(QPointF(0, 0), self._exact()), img, QRectF(img.rect()))
        if self.locked:
            p.fillRect(QRect(self.width() - 22, 2, 20, 20), QColor(255, 255, 255, 210))
            icon("lock", max(self._dpr, 1.0), "#1a7fe8").paint(p, QRect(self.width() - 20, 4, 16, 16))
        if not self.shaped:
            p.setPen(QPen(QColor("#1a7fe8"), 1))
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        self._paint_chip(p)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._on_stop(event.position().toPoint()):
            self.cancel_requested.emit(self)
        elif event.button() == Qt.MouseButton.LeftButton and not self.locked:
            self._grip = self._edge(event.position().toPoint())
            if not self._grip:
                self._drag = event.globalPosition().toPoint() - self.pos()
                self._native = winmove.grab(int(self.winId()))

    def leaveEvent(self, event) -> None:
        if self._over_stop:
            self._over_stop = False
            self.update()
        super().leaveEvent(event)

    def mouseMoveEvent(self, event) -> None:
        over = self._on_stop(event.position().toPoint())
        if over != self._over_stop:
            self._over_stop = over
            self.update()
        if self._grip:
            self._stretch(event.globalPosition().toPoint())
        elif self._drag is None and self._on_stop(event.position().toPoint()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        elif self._drag is None:
            self.setCursor(CURSORS.get(self._edge(event.position().toPoint()), Qt.CursorShape.ArrowCursor))
        else:
            self._cursor = event.globalPosition().toPoint()
            if self._native is not None:
                winmove.follow_cursor(int(self.winId()), self._native)
                return
            self.move(self._cursor - self._drag)

    def mouseReleaseEvent(self, _event) -> None:
        self._drag, self._native, self._grip = None, None, ""
        if self._misfit():
            self._settle.start()

    def mouseDoubleClickEvent(self, event) -> None:
        if self._thumb:
            self.set_thumb(False)
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.set_thumb(True)
        else:
            self.try_close()

    def try_close(self) -> None:
        """双击或按 Esc 关闭；锁定时只提示。"""
        if self.locked:
            self.set_locked(True)
        else:
            self.close()

    def wheelEvent(self, event) -> None:
        # 触控板和高精度滚轮每次只滚一小点，按比例缩放；为 0 的事件要忽略，否则会被当成缩小
        steps = (event.angleDelta().y() or event.angleDelta().x()) / 120
        if not steps:
            return
        steps = min(max(steps, -5), 5)
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.setWindowOpacity(min(1.0, max(0.2, self.windowOpacity() + 0.1 * steps)))
        else:
            self.zoom(1.1 ** steps, event.position().toPoint())

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self.busy:
            self.cancel_requested.emit(self)  # 先取消，再按一次才关闭
        elif event.key() == Qt.Key.Key_Escape:
            self.try_close()
        elif event.key() == Qt.Key.Key_L:
            self.set_locked(not self.locked)
        elif event.key() == Qt.Key.Key_R:
            self.set_thumb(not self._thumb)
        elif event.key() == Qt.Key.Key_Space:
            self.toggle()
        elif event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
            self.zoom(1 / 1.1 if event.key() == Qt.Key.Key_Minus else 1.1, self.rect().center())
        elif event.key() == Qt.Key.Key_0:
            self.zoom(1 / self.scale, self.rect().center())
        elif event.key() in TURNS and not self.locked and not self._thumb:
            self.transform(TURNS[event.key()][1])
        elif event.key() == Qt.Key.Key_Tab:
            if self.translated:
                self.set_side(not self.side)
        elif event.matches(QKeySequence.StandardKey.Copy):
            QGuiApplication.clipboard().setImage(self.shown)
        elif event.matches(QKeySequence.StandardKey.Save):
            self.save_requested.emit(self.shown)

    def contextMenuEvent(self, event) -> None:
        self.open_menu(event.globalPos())

    def open_menu(self, at: QPoint) -> None:
        self.build_menu().popup(at)  # 不用 exec，避免在等待菜单的过程中销毁贴图

    def build_menu(self) -> Menu:
        clip = QGuiApplication.clipboard()
        m = Menu(self)
        m.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if self.busy:
            m.add("cancel", "取消翻译" if "翻译" in self.status else "取消识别", lambda: self.cancel_requested.emit(self), "Esc")
            m.addSeparator()
        if self.translated:
            showing = self.show_translation and not (self.side and self.show_text)
            if self.side:
                label = "隐藏译文" if showing else "显示译文"
            else:
                label = "显示原文" if showing else "显示译文"
            m.add("eye", label, self.toggle, "空格")
            m.add("cover" if self.side else "side", "译文盖在原图上" if self.side else "译文显示在旁边",
                  lambda: self.set_side(not self.side), "Tab")
        else:
            m.add("translate", "翻译", lambda: self.translate_requested.emit(self))
        if self.blocks:
            m.add("ocr", "隐藏原文文字" if self.show_text else "显示原文文字", self.toggle_text)
        else:
            m.add("ocr", "提取文字", lambda: self.ocr_requested.emit(self))
        if self.editable:
            m.add("pen", "修改原文和译文…", lambda: self.edit_requested.emit(self))
        m.add("table", "识别表格", lambda: self.table_requested.emit(self))
        m.add("qr", "识别二维码", lambda: self.qr_requested.emit(self))
        for link in [b.text for b in self.blocks if re.fullmatch(r"https?://\S+", b.text)][:3]:
            short = link if len(link) <= 48 else link[:45] + "…"
            m.add("link", f"打开链接 {short.replace('&', '&&')}", lambda u=link: QDesktopServices.openUrl(QUrl(u)))
        m.addSeparator()
        free = not self.locked and not self._thumb
        m.add("marker", "标注…", lambda: self.annotate_requested.emit(self))
        turn = m.submenu("restart", "旋转和翻转")
        turn.setEnabled(free)
        for key, (label, change) in TURNS.items():
            turn.addAction(label, lambda c=change: self.transform(c)).setData((chr(key.value), ""))
        size = m.submenu("magnify", "缩放", f"{round(self.scale * 100)}%")
        size.setEnabled(free)
        for percent in (50, 75, 100, 150, 200):
            size.addAction("原始大小" if percent == 100 else f"{percent}%",
                           lambda k=percent / 100: self.zoom(k / self.scale, self.rect().center())
                           ).setData(("0" if percent == 100 else "", ""))
        m.add("join", "拼接全部贴图…", self.join_requested.emit)
        m.addSeparator()
        m.add("copy", "复制图片", lambda: clip.setImage(self.shown), "Ctrl+C")
        if self.blocks:
            m.add("copy", "复制原文", lambda: clip.setText("\n".join(b.text for b in self.blocks)))
        if self.translated:
            m.add("copy", "复制译文", lambda: clip.setText("\n".join(b.translation or b.text for b in self.blocks)))
        m.add("beauty", "美化后复制", lambda: self.beauty_requested.emit(self.shown))
        m.add("save", "保存图片…", lambda: self.save_requested.emit(self.shown), "Ctrl+S")
        m.addSeparator()
        m.add("expand" if self._thumb else "thumb", "还原大小" if self._thumb else "缩略图",
              lambda: self.set_thumb(not self._thumb), "R")
        m.add("unlock" if self.locked else "lock", "解锁" if self.locked else "锁定",
              lambda: self.set_locked(not self.locked), "L")
        m.add("mouse", "鼠标穿透", lambda: self.set_click_through(True), "从托盘取消")
        m.addSeparator()
        m.add("cancel", "关闭", self.close, "" if self.locked else "Esc", RED)
        return m

    def closeEvent(self, event) -> None:
        hold(self)
        if self.panel:
            hold(self.panel)
            self.panel.close()
            self.panel.deleteLater()
            self.panel = None
        self.closed.emit(self)
        super().closeEvent(event)
