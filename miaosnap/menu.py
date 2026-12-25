"""统一样式的弹出菜单：圆角、图标、快捷键靠右显示。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QAction, QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QWidget

from .icons import icon
from .settings import FONT

RED = "#d9363e"
STYLE = """
QMenu { %s font-size: 13px; background: transparent; border: none; padding: 7px; }
QMenu::item { background: transparent; }
QMenu::separator { height: 9px; }
""" % FONT


class Menu(QMenu):
    ICON, GAP, ARROW = 18, 10, 14

    def __init__(self, parent: QWidget | None = None, title: str = "") -> None:
        super().__init__(title, parent)
        self.setStyleSheet(STYLE)
        # 圆角以外的部分要透明，系统自带的方形阴影也要去掉
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.aboutToShow.connect(self._fit)

    def add(self, name: str, text: str, slot, key: str = "", color: str = "#4a5260") -> QAction:
        """name 为图标，key 是显示在右侧的快捷键（只显示，不绑定）。"""
        action = self.addAction(text, slot)
        if name:
            action.setIcon(icon(name, max(self.devicePixelRatioF(), 2.0), color))
        action.setData((key, color))
        return action

    def submenu(self, name: str, text: str, note: str = "") -> "Menu":
        """note 是显示在右侧的说明，例如当前的缩放比例。"""
        menu = Menu(self, text)
        self.addMenu(menu)
        menu.menuAction().setIcon(icon(name, max(self.devicePixelRatioF(), 2.0), "#4a5260"))
        menu.menuAction().setData((note, "#4a5260"))
        return menu

    @staticmethod
    def _parts(action: QAction) -> tuple[str, str]:
        return action.data() or ("", "#4a5260")

    def _fit(self) -> None:
        """按图标、文字、快捷键和箭头算出行宽。交给样式表设置，点击范围才和画出来的一致。"""
        fm = self.fontMetrics()
        shown = [a for a in self.actions() if a.isVisible() and not a.isSeparator()]
        text = max((fm.horizontalAdvance(a.text().replace("&&", "&")) for a in shown), default=0)
        keys = max((fm.horizontalAdvance(self._parts(a)[0]) for a in shown), default=0)
        width = 20 + text + (26 + keys if keys else 8)
        width += self.ARROW if any(a.menu() for a in shown) else 0
        width += self.ICON + self.GAP if any(not a.icon().isNull() for a in shown) else 0
        self.setStyleSheet(STYLE + f"QMenu::item {{ min-width: {max(width, 130)}px; min-height: 30px; padding: 0; }}")

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#d5dae1"), 1))
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        for action in self.actions():
            if action.isVisible():
                self._paint(p, action, self.actionGeometry(action))

    def _paint(self, p: QPainter, action: QAction, rect: QRect) -> None:
        middle = rect.center().y() + 0.5
        if action.isSeparator():
            p.setPen(QPen(QColor("#eceef2"), 1))
            p.drawLine(QPointF(rect.left() + 8, middle), QPointF(rect.right() - 8, middle))
            return
        key, color = self._parts(action)
        danger = color == RED
        on = action is self.activeAction() and action.isEnabled()
        if on:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#fdecec" if danger else "#e8f1fd"))
            p.drawRoundedRect(QRectF(rect), 6, 6)
        x = rect.left() + 10
        if not action.icon().isNull():
            p.setOpacity(1 if action.isEnabled() else 0.35)
            action.icon().paint(p, QRect(x, round(middle - self.ICON / 2), self.ICON, self.ICON))
            p.setOpacity(1)
        if any(not a.icon().isNull() for a in self.actions()):  # 没有图标的行，文字也对齐
            x += self.ICON + self.GAP
        ink = "#b6bcc6" if not action.isEnabled() else RED if danger else "#1a7fe8" if on else "#1f2329"
        flags = int(Qt.AlignmentFlag.AlignVCenter)
        p.setPen(QColor(ink))
        p.drawText(QRect(x, rect.top(), rect.right() - x, rect.height()), flags | int(Qt.AlignmentFlag.AlignLeft),
                   action.text().replace("&&", "&"))
        right = rect.right() - 10
        if action.menu():
            p.setPen(QPen(QColor("#9aa2ae" if action.isEnabled() else "#d5dae1"), 1.6, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(QPolygonF([QPointF(right - 4, middle - 4), QPointF(right, middle), QPointF(right - 4, middle + 4)]))
            right -= self.ARROW
        if key:
            p.setPen(QColor("#9aa2ae" if action.isEnabled() else "#c9ced6"))
            p.drawText(QRect(rect.left(), rect.top(), right - rect.left(), rect.height()),
                       flags | int(Qt.AlignmentFlag.AlignRight), key)

