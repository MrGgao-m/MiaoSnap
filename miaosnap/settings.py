"""设置窗口：左侧分类，右侧卡片。"""
from __future__ import annotations

import sys
import time
from dataclasses import replace

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QStackedWidget, QStyledItemDelegate, QToolButton,
                               QVBoxLayout, QWidget)

from . import __version__, autostart, providers
from .annotate import Watermark, make_stamp
from .areas import ACTIONS as AREA_ACTIONS, Area, load_areas
from .config import Config
from .hotkey import parse
from .icons import icon
from .install import ASK, installed
from .keys import DEFAULTS, dump_keys, key_name, parse_keys
from .translate import DEFAULT_PROMPT, LlmTranslator
from .worker import submit

FONT = 'font-family: "Microsoft YaHei UI", "Segoe UI";' if sys.platform == "win32" else ""
STYLE = """
QDialog, #page { background: #f5f6f8; }
QWidget { %s font-size: 13px; color: #1f2329; }
#side { background: #ffffff; border-right: 1px solid #e6e8ec; }
#brand { font-size: 16px; font-weight: 600; }
#muted { color: #8a919c; font-size: 12px; }
#title { font-size: 18px; font-weight: 600; }
#nav { text-align: left; border: none; border-radius: 6px; padding: 9px 12px; background: transparent; }
#nav:hover { background: #f2f4f7; }
#nav:checked { background: #e8f1fd; color: #1a7fe8; font-weight: 600; }
#card { background: #ffffff; border: 1px solid #e6e8ec; border-radius: 8px; }
#divider { background: #eef0f3; }
QLineEdit, QPlainTextEdit { background: #ffffff; border: 1px solid #d5dae1; border-radius: 5px; padding: 6px 9px;
            selection-background-color: #1a7fe8; }
QLineEdit:hover, QPlainTextEdit:hover { border-color: #a9b2bf; }
QLineEdit:focus, QPlainTextEdit:focus { border-color: #1a7fe8; }
#segments { background: #eef0f3; border-radius: 6px; }
#segment { border: none; border-radius: 5px; padding: 5px 13px; background: transparent; color: #4a4f57; }
#segment:hover { color: #1f2329; }
#segment:checked { background: #ffffff; color: #1a7fe8; font-weight: 600; }
#hotkey { background: #f5f6f8; border: 1px solid #d5dae1; border-radius: 5px; padding: 6px 12px; }
#choice { background: #ffffff; border: 1px solid #d5dae1; border-radius: 5px; padding: 6px 28px 6px 9px; text-align: left; }
#choice:hover, #choice:focus { border-color: #1a7fe8; }
#good { color: #1f8f4e; }
#bad { color: #d9363e; }
#hotkey:hover { border-color: #1a7fe8; }
#hotkey[recording="true"] { background: #e8f1fd; border-color: #1a7fe8; color: #1a7fe8; }
#plain { background: #ffffff; border: 1px solid #d5dae1; border-radius: 5px; padding: 7px 18px; }
#plain:hover { border-color: #1a7fe8; color: #1a7fe8; }
#danger { background: #ffffff; border: 1px solid #f0c4c6; border-radius: 5px; padding: 7px 18px; color: #d9363e; }
#danger:hover { background: #fdecec; border-color: #d9363e; }
#primary { background: #1a7fe8; border: 1px solid #1a7fe8; border-radius: 5px; padding: 7px 24px; color: #ffffff; }
#primary:hover { background: #3390f0; }
#scroll { background: transparent; }
QScrollBar:vertical { width: 8px; margin: 0; border: none; background: transparent; }
QScrollBar::handle:vertical { min-height: 36px; margin: 0 1px; border-radius: 3px; background: #cdd2d9; }
QScrollBar::handle:vertical:hover { background: #a9b2bf; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; border: none; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
#remove { border: none; border-radius: 5px; padding: 5px; background: transparent; }
#remove:hover { background: #fdecec; }
#error { color: #d9363e; }
#order { border: none; background: #ffffff; outline: none; }
#order::item { padding: 4px 4px; border-radius: 5px; color: #1f2329; }
#order::item:hover { background: #f2f4f7; }
#order::item:selected { background: #e8f1fd; }
QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: #dfe3e8; }
QSlider::sub-page:horizontal { height: 4px; border-radius: 2px; background: #1a7fe8; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -6px 0; border-radius: 8px;
                             background: #ffffff; border: 1px solid #1a7fe8; }
""" % FONT


class Segmented(QFrame):
    """分段按钮，选项少时比下拉框直观。"""
    changed = Signal()

    def __init__(self, value: str, options: list[tuple[str, str]]) -> None:
        super().__init__()
        self.setObjectName("segments")
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self.group = QButtonGroup(self)
        self.values = [v for v, _ in options]
        for i, (_, label) in enumerate(options):
            b = QToolButton()
            b.setObjectName("segment")
            b.setText(label)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.group.addButton(b, i)
            row.addWidget(b)
        self.group.button(self.values.index(value) if value in self.values else 0).setChecked(True)
        self.group.idClicked.connect(lambda _: self.changed.emit())

    def value(self) -> str:
        return self.values[self.group.checkedId()]


class Choice(QPushButton):
    """下拉选择，选项较多时用。"""
    changed = Signal(str)

    def __init__(self, value: str, options: list[tuple[str, str]]) -> None:
        super().__init__()
        self.setObjectName("choice")
        self.setAutoDefault(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.options = dict(options)
        self.current = value if value in self.options else options[0][0]
        self.setText(self.options[self.current])
        self.clicked.connect(self.open)

    def value(self) -> str:
        return self.current

    def choose(self, value: str) -> None:
        if value != self.current:
            self.current = value
            self.setText(self.options[value])
            self.changed.emit(value)

    def build(self):
        from .menu import Menu  # menu 用到这里的字体，不能在开头导入
        menu = Menu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        for value, label in self.options.items():
            menu.add("done" if value == self.current else "", label, lambda v=value: self.choose(v), color="#1a7fe8")
        return menu

    def open(self) -> None:
        self.build().popup(self.mapToGlobal(self.rect().bottomLeft()) + QPoint(0, 3))

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#8a919c"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        x, y = self.width() - 16, self.height() / 2
        p.drawPolyline(QPolygonF([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)]))


class HotkeyButton(QPushButton):
    """点一下，再按下想要的组合键。"""
    changed = Signal()
    SPECIAL = {Qt.Key.Key_Print: "PrintScreen", Qt.Key.Key_Space: "Space",
               Qt.Key.Key_Insert: "Insert", Qt.Key.Key_Home: "Home", Qt.Key.Key_End: "End"}

    def __init__(self, value: str) -> None:
        super().__init__()
        self.setObjectName("hotkey")
        self.setAutoDefault(False)
        self.setMinimumWidth(150)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("点击后按下新的快捷键，Backspace 清除，Esc 放弃")
        self.value, self.recording = value.strip(), False
        self.clicked.connect(lambda: self._record(True))
        self._record(False)

    def _record(self, on: bool) -> None:
        self.recording = on
        self.setText("请按下快捷键…" if on else self.value.replace("+", " + ") or "未设置")
        self.setProperty("recording", on)
        self.style().unpolish(self)
        self.style().polish(self)
        if on:
            self.setFocus()

    def _set(self, value: str) -> None:
        self.value = value
        self._record(False)
        self.changed.emit()

    def _name(self, event) -> str:
        key, native = event.key(), event.nativeVirtualKey()
        if key in self.SPECIAL:
            return self.SPECIAL[key]
        if Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24:
            return f"F{key - Qt.Key.Key_F1 + 1}"
        # 按住 Shift 时数字键的 key() 是符号，Windows 上用原始键码
        code = native if sys.platform == "win32" else key
        return chr(code) if 0x30 <= code <= 0x39 or 0x41 <= code <= 0x5A else ""

    def keyPressEvent(self, event) -> None:
        if not self.recording:
            super().keyPressEvent(event)
            return
        event.accept()
        if event.key() == Qt.Key.Key_Escape:
            self._record(False)
        elif event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self._set("")
        else:
            self._try(event)

    def keyReleaseEvent(self, event) -> None:
        # Windows 上 PrintScreen 可能只有松开事件
        if self.recording and event.key() == Qt.Key.Key_Print:
            self._try(event)
        elif not self.recording:
            super().keyReleaseEvent(event)

    def _try(self, event) -> None:
        name = self._name(event)
        if not name:
            return  # 只按了修饰键，继续等
        m = Qt.KeyboardModifier
        mods = [label for flag, label in ((m.ControlModifier, "Ctrl"), (m.AltModifier, "Alt"),
                                          (m.ShiftModifier, "Shift"), (m.MetaModifier, "Win"))
                if event.modifiers() & flag]
        value = "+".join([*mods, name])
        try:
            parse(value)
        except ValueError:
            self.setText("需要配合 Ctrl 或 Alt")
            return
        self._set(value)

    def focusOutEvent(self, event) -> None:
        if self.recording:
            self._record(False)
        super().focusOutEvent(event)


class MarkPreview(QWidget):
    """水印效果预览，左浅右深。"""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(130)
        self.mark = Watermark()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(area, 6, 6)
        p.setClipPath(clip)
        half = area.width() / 2
        for x, bg, line in ((0, "#ffffff", "#dfe3e8"), (half, "#22272e", "#444c56")):
            p.fillRect(QRectF(x, 0, half + 1, area.height()), QColor(bg))
            for i, ratio in enumerate((0.4, 0.75, 0.68, 0.72, 0.5)):
                p.fillRect(QRectF(x + 18, 18 + i * 20, (half - 36) * ratio, 8), QColor(line))
        self.mark.draw(p, area)
        p.setClipping(False)
        p.setPen(QColor("#e6e8ec"))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(area.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)


AREA_PAGE = 4  # 固定区域在左侧导航里的序号
KEY_ROLE = Qt.ItemDataRole.UserRole + 1


class KeyDelegate(QStyledItemDelegate):
    """在图标名称右边画出快捷键。"""

    def paint(self, p: QPainter, option, index) -> None:
        super().paint(p, option, index)
        key = index.data(KEY_ROLE)
        if not key:
            return
        box = QRectF(option.rect.right() - 32, option.rect.center().y() - 9.5, 24, 20)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor("#d5dae1"))
        p.setBrush(QColor("#f5f6f8"))
        p.drawRoundedRect(box, 4, 4)
        p.setPen(QColor("#4a4f57"))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), key)
        p.restore()


class OrderList(QListWidget):
    """工具栏图标列表。选中一项后按字母或数字，设为它的快捷键。"""
    key_picked = Signal(object, str)  # 列表项、按键，空表示清除

    def keyPressEvent(self, event) -> None:
        item = self.currentItem()
        clear = event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete)
        if item is not None and (clear or key_name(event)):
            self.key_picked.emit(item, "" if clear else key_name(event))
        else:
            super().keyPressEvent(event)


class Card(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(16, 4, 16, 4)
        self.box.setSpacing(0)

    def row(self, title: str, hint: str, control: QWidget, stretch: bool = False) -> QWidget:
        """返回整行，便于按条件显示或隐藏。"""
        holder = QWidget()
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        if self.box.count():
            divider = QFrame()
            divider.setObjectName("divider")
            divider.setFixedHeight(1)
            outer.addWidget(divider)
        line = QHBoxLayout()
        line.setContentsMargins(0, 11, 0, 11)
        line.setSpacing(16)
        text = QVBoxLayout()
        text.setSpacing(2)
        name = QLabel(title)
        if stretch:
            name.setMinimumWidth(60)  # 各行输入框左边对齐
        text.addWidget(name)
        if hint:
            label = QLabel(hint)
            label.setObjectName("muted")
            text.addWidget(label)
        line.addLayout(text)
        if not stretch:
            line.addStretch(1)
        line.addWidget(control, 1 if stretch else 0)
        outer.addLayout(line)
        self.box.addWidget(holder)
        return holder


class SettingsDialog(QDialog):
    def __init__(self, cfg: Config, parent=None) -> None:
        super().__init__(parent)
        self.cfg, self.leaving = cfg, False  # leaving：用户要卸载
        self.setWindowTitle("妙截设置")
        self.setStyleSheet(STYLE)
        self.resize(780, max(560, min(800, self.screen().availableSize().height() - 70)))
        self.edits: dict[str, QLineEdit] = {}
        self.hotkeys: dict[str, HotkeyButton] = {}

        self.pages = QStackedWidget()
        self.nav = QButtonGroup(self)
        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(176)
        menu = QVBoxLayout(side)
        menu.setContentsMargins(12, 20, 12, 14)
        menu.setSpacing(4)
        brand = QLabel("妙截")
        brand.setObjectName("brand")
        brand.setContentsMargins(12, 0, 0, 12)
        menu.addWidget(brand)
        for i, (name, label, page) in enumerate((("keyboard", "快捷键", self._hotkey_page()),
                                                 ("translate", "翻译", self._translate_page()),
                                                 ("watermark", "水印", self._mark_page()),
                                                 ("layout", "工具栏", self._toolbar_page()),
                                                 ("light_rect", "固定区域", self._area_page()),
                                                 ("save", "通用", self._general_page()))):
            b = QPushButton(label)
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setAutoDefault(False)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setIcon(icon(name, max(self.devicePixelRatioF(), 1.0), "#5b626d", "#1a7fe8"))
            b.setIconSize(QSize(18, 18))
            self.nav.addButton(b, i)
            menu.addWidget(b)
            self.pages.addWidget(page)
        menu.addStretch(1)
        version = QLabel(f"版本 {__version__}")
        version.setObjectName("muted")
        version.setContentsMargins(12, 0, 0, 0)
        menu.addWidget(version)
        self.nav.idClicked.connect(self.pages.setCurrentIndex)
        self.nav.button(0).setChecked(True)

        self.error = QLabel()
        self.error.setObjectName("error")
        cancel, save = QPushButton("取消"), QPushButton("保存")
        cancel.setObjectName("plain")
        cancel.setAutoDefault(False)
        save.setObjectName("primary")
        save.setDefault(True)
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.setContentsMargins(24, 0, 24, 18)
        footer.setSpacing(10)
        footer.addWidget(self.error, 1)
        footer.addWidget(cancel)
        footer.addWidget(save)

        right = QVBoxLayout()
        right.setSpacing(0)
        right.addWidget(self.pages, 1)
        right.addLayout(footer)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(side)
        root.addLayout(right, 1)
        self._sync()

    # ---- 页面 ----
    def _page(self, title: str, *widgets: QWidget) -> QWidget:
        page = QWidget()
        page.setObjectName("page")
        box = QVBoxLayout(page)
        box.setContentsMargins(24, 20, 24, 12)
        box.setSpacing(12)
        label = QLabel(title)
        label.setObjectName("title")
        box.addWidget(label)
        for w in widgets:
            box.addWidget(w)
        box.addStretch(1)
        return page

    def _edit(self, key: str, placeholder: str = "") -> QLineEdit:
        edit = QLineEdit(getattr(self.cfg, key))
        edit.setPlaceholderText(placeholder)
        edit.textChanged.connect(self._sync)
        self.edits[key] = edit
        return edit

    def _segments(self, value: str, *options: tuple[str, str]) -> Segmented:
        seg = Segmented(value, list(options))
        seg.changed.connect(self._sync)
        return seg

    def _hotkey_page(self) -> QWidget:
        card = Card()
        for key, title, hint in (("hotkey_capture", "截图", "框选后标注、复制、保存或贴图"),
                                 ("hotkey_translate", "截图翻译", "框选后直接翻译"),
                                 ("hotkey_delay", "延时截图", "倒计时后截图，适合下拉菜单和悬浮提示"),
                                 ("hotkey_pin", "贴图", "把剪贴板里的图片或文字钉在屏幕上"),
                                 ("hotkey_restore", "恢复贴图", "找回最近关闭的贴图"),
                                 ("hotkey_hide", "隐藏贴图", "全部藏起来，再按一次恢复")):
            button = HotkeyButton(getattr(self.cfg, key))
            button.changed.connect(self._sync)
            self.hotkeys[key] = button
            card.row(title, hint, button)
        note = QLabel("点击右侧按钮，再按下新的快捷键。Backspace 清除，Esc 放弃。")
        note.setObjectName("muted")
        return self._page("快捷键", card, note)

    def _area_page(self) -> QWidget:
        self.areas: list[tuple[Area, QLineEdit, HotkeyButton, Segmented, Card]] = []
        holder = QWidget()
        holder.setObjectName("page")
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 8, 0)
        box.setSpacing(10)
        for area in load_areas(self.cfg.areas):
            box.addWidget(self._area_card(area))
        box.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("scroll")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumHeight(390)
        scroll.setWidget(holder)
        self.area_note = QLabel()
        self.area_note.setObjectName("muted")
        self._area_hint()
        return self._page("固定区域", self.area_note, scroll)

    def _area_hint(self) -> None:
        how = "截图框好后点左上角的尺寸，再点“记住这个区域”。"
        self.area_note.setText(("按快捷键直接截取。添加：" if self.areas else "还没有固定区域。") + how)

    def _area_card(self, area: Area) -> Card:
        card = Card()
        name = QLineEdit(area.name)
        name.setMaxLength(20)
        name.setPlaceholderText("名称，保存文件时也会用")
        key = HotkeyButton(area.hotkey)
        action = Segmented(area.action, AREA_ACTIONS)
        remove = QToolButton()
        remove.setObjectName("remove")
        remove.setIcon(icon("trash", max(self.devicePixelRatioF(), 1.0), "#d9363e"))
        remove.setIconSize(QSize(18, 18))
        remove.setToolTip("删除这个区域")
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        entry = (area, name, key, action, card)
        remove.clicked.connect(lambda: self._drop_area(entry))
        name.textChanged.connect(self._sync)
        key.changed.connect(self._sync)
        action.changed.connect(self._sync)
        size = QLabel(f"{area.rect[2]} × {area.rect[3]}")
        size.setObjectName("muted")
        size.setToolTip(f"屏幕 {area.size[0]} × {area.size[1]}，左上角 ({area.rect[0]}, {area.rect[1]})")
        top, bottom = QHBoxLayout(), QHBoxLayout()
        top.setContentsMargins(0, 10, 0, 4)
        bottom.setContentsMargins(0, 4, 0, 10)
        for row in (top, bottom):
            row.setSpacing(10)
        top.addWidget(name, 1)
        top.addWidget(key)
        top.addWidget(remove)
        bottom.addWidget(size)
        bottom.addStretch(1)
        bottom.addWidget(action)
        card.box.addLayout(top)
        card.box.addLayout(bottom)
        self.areas.append(entry)
        return card

    def _drop_area(self, entry) -> None:
        self.areas.remove(entry)
        entry[-1].hide()
        entry[-1].deleteLater()
        self._area_hint()
        self._sync()

    def _area_values(self) -> list[dict]:
        return [replace(a, name=name.text().strip() or a.name, hotkey=key.value, action=action.value()).dump()
                for a, name, key, action, _ in self.areas]

    def _translate_page(self) -> QWidget:
        cfg = self.cfg
        general = Card()
        self.engine = self._segments(cfg.engine, ("offline", "离线模型"), ("llm", "大模型接口"))
        self.target = self._segments(cfg.target, ("auto", "自动"), ("zh", "中文"), ("en", "英文"))
        self.view = self._segments(cfg.translate_view, ("cover", "盖在原图上"), ("side", "显示在旁边"))
        general.row("翻译引擎", "离线时文字不出本机；接口方式会把文字发送到该接口", self.engine)
        general.row("翻译成", "自动：中文译成英文，其他译成中文", self.target)
        general.row("译文位置", "贴图上按 Tab 也可以切换", self.view)

        self.offline_card = Card()
        folder = self._folder("models_dir", "默认：程序目录下的 models", str(cfg.models_path))
        self.offline_card.row("模型目录", "", folder, True)

        self.llm_card = Card()
        self.saved = {k: dict(v) for k, v in cfg.llm_saved.items() if isinstance(v, dict)}
        self.provider = Choice(cfg.llm_provider, [(p.id, p.name) for p in providers.PROVIDERS])
        self.shown_provider = self.provider.value()
        self.provider.changed.connect(self._switch_provider)
        self.think = self._segments("on" if cfg.llm_think else "off", ("off", "不思考"), ("on", "思考"))
        self.think.setToolTip("翻译一般不需要思考，关掉会快很多。有的型号不能关闭；选“思考”时按模型自己的默认方式")
        self.llm_card.row("服务商", "", self._side_by_side(self.provider, self.think), True)
        self.llm_card.row("接口地址", "", self._edit("llm_base_url", "OpenAI 兼容，例如 http://内网地址:8000/v1"), True)
        self.llm_card.row("模型名", "", self._edit("llm_model"), True)
        self.llm_card.row("API Key", "", self._edit("llm_api_key"), True)
        self.edits["llm_api_key"].setEchoMode(QLineEdit.EchoMode.Password)
        self.test_job = None
        self.test_note = QLabel()
        self.test_note.setWordWrap(True)
        self.test_button = QPushButton("测试连接")
        self.test_button.setObjectName("plain")
        self.test_button.setAutoDefault(False)
        self.test_button.clicked.connect(self._test)
        self.finished.connect(self._stop_test)
        self.llm_card.row("连接", "", self._side_by_side(self.test_note, self.test_button), True)
        self.llm_card.row("提示词", "", self._prompt_box(), True)
        for key in ("llm_base_url", "llm_model", "llm_api_key"):
            self.edits[key].textEdited.connect(self._stop_test)  # 改过以后，之前的测试结果不算数
        self.think.changed.connect(self._stop_test)
        self._provider_hints()
        self._stop_test()

        holder = QWidget()
        holder.setObjectName("page")
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 8, 0)
        box.setSpacing(12)
        for card in (general, self.offline_card, self.llm_card):
            box.addWidget(card)
        box.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("scroll")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumHeight(390)
        scroll.setWidget(holder)
        page = self._page("翻译", scroll)
        page.layout().setStretch(1, 1)
        page.layout().setStretch(2, 0)
        return page

    @staticmethod
    def _side_by_side(wide: QWidget, narrow: QWidget) -> QWidget:
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(wide, 1)
        line.addWidget(narrow)
        return holder

    def _provider_hints(self) -> None:
        p = providers.get(self.provider.value())
        self.edits["llm_model"].setPlaceholderText(p.model if p.id == "custom" else f"例如 {p.model}，以服务商提供的名字为准")
        self.edits["llm_api_key"].setPlaceholderText("不用填" if p.id == "ollama" else "在服务商的控制台创建；明文保存在本机")

    def _switch_provider(self, new: str) -> None:
        """换服务商：记住刚才填的，填上那一家以前填过的。"""
        keys = {"url": "llm_base_url", "model": "llm_model", "key": "llm_api_key"}
        self.saved[self.shown_provider] = {k: self.edits[e].text().strip() for k, e in keys.items()}
        self.shown_provider = new
        old = self.saved.pop(new, {})
        for k, e in keys.items():
            value = old.get(k)
            self.edits[e].setText(value if isinstance(value, str) else providers.get(new).url if k == "url" else "")
        self._provider_hints()
        self._stop_test()
        self._sync()

    def _say_test(self, text: str, name: str = "muted") -> None:
        self.test_note.setText(text)
        self.test_note.setObjectName(name)
        self.test_note.style().unpolish(self.test_note)
        self.test_note.style().polish(self.test_note)

    def _stop_test(self, *_) -> None:
        if self.test_job:
            self.test_job.cancel()
            self.test_job = None
        self.test_button.setText("测试连接")
        self._say_test("会发送一个单词试译")

    def _test(self) -> None:
        if self.test_job:
            self._stop_test()
            return
        cfg, begin = self.result_config(), time.monotonic()
        if not cfg.llm_base_url or not cfg.llm_model:
            self._say_test("请先填写接口地址和模型名", "bad")
            return

        def finish(text: str, name: str) -> None:
            self._stop_test()
            self._say_test(text, name)

        self.test_job = submit(
            lambda: LlmTranslator(cfg).translate(["Save as"], "zh")[0],
            lambda got: finish(f"连接正常：Save as → {got[:20]}，用时 {time.monotonic() - begin:.1f} 秒", "good"),
            lambda message: finish(message, "bad"))
        self.test_button.setText("取消测试")
        self._say_test("正在测试…本机模型第一次加载会慢一些")

    def _prompt_box(self) -> QWidget:
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.prompt = QPlainTextEdit(self.cfg.llm_prompt or DEFAULT_PROMPT)
        self.prompt.setTabChangesFocus(True)
        self.prompt.setFixedHeight(104)
        self.prompt.textChanged.connect(self._sync)
        hint = QLabel("目标语言和返回格式由程序自动补上，不用写")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        self.prompt_reset = QPushButton("恢复默认")
        self.prompt_reset.setObjectName("plain")
        self.prompt_reset.setAutoDefault(False)
        self.prompt_reset.clicked.connect(lambda: self.prompt.setPlainText(DEFAULT_PROMPT))
        line = QHBoxLayout()
        line.addWidget(hint, 1)
        line.addWidget(self.prompt_reset)
        box.addWidget(self.prompt)
        box.addLayout(line)
        return holder

    def _mark_page(self) -> QWidget:
        cfg = self.cfg
        card = Card()
        text = self._edit("watermark_text", "例如：内部资料 张三")
        text.setMaxLength(60)
        self.mark_time = self._segments(cfg.watermark_time, ("datetime", "日期和时间"),
                                        ("date", "仅日期"), ("none", "不带"))
        self.mark_style = self._segments(cfg.watermark_style, ("tile", "斜向平铺"), ("corner", "右下角"))
        self.mark_opacity = QSlider(Qt.Orientation.Horizontal)
        self.mark_opacity.setRange(5, 80)
        self.mark_opacity.setMinimumHeight(24)
        self.mark_opacity.setValue(cfg.watermark_opacity)
        self.mark_opacity.valueChanged.connect(self._sync)
        self.opacity_label = QLabel()
        self.opacity_label.setFixedWidth(38)
        depth = QWidget()
        depth.setFixedWidth(230)
        line = QHBoxLayout(depth)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.mark_opacity, 1)
        line.addWidget(self.opacity_label)
        card.row("水印文字", "", text, True)
        card.row("时间", "跟在文字后面，取截图时的时间", self.mark_time)
        card.row("样式", "", self.mark_style)
        card.row("深浅", "", depth)
        self.preview = MarkPreview()
        note = QLabel("截图时点工具栏的水滴图标开启或关闭。")
        note.setObjectName("muted")
        return self._page("水印", self.preview, card, note)

    def _toolbar_page(self) -> QWidget:
        from .capture import ACTIONS, EXTRAS, TOOLS, arrange
        self.layouts = {}
        self.tool_keys = parse_keys(self.cfg.tool_keys)
        self.layout_keys = {"toolbar_marks": TOOLS + EXTRAS, "toolbar_actions": ACTIONS}
        both = QWidget()
        row = QHBoxLayout(both)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        for key, title in (("toolbar_marks", "标注工具"), ("toolbar_actions", "操作")):
            card = Card()
            box = OrderList()
            box.setItemDelegate(KeyDelegate(box))
            box.key_picked.connect(self._set_key)
            box.setObjectName("order")
            box.setDragDropMode(QListWidget.DragDropMode.InternalMove)
            box.setIconSize(QSize(18, 18))
            box.setMinimumHeight(340)
            self.layouts[key] = box
            self._fill_layout(key, arrange(self.layout_keys[key], getattr(self.cfg, key)))
            card.layout().addWidget(QLabel(title))
            card.layout().addWidget(box)
            row.addWidget(card)
        note = QLabel("拖动调整顺序；取消勾选的图标收进“更多”里，快捷键仍然有效。\n"
                      "改快捷键：点选一项，再按字母或数字键；Backspace 清除。")
        note.setObjectName("muted")
        reset = QPushButton("恢复默认")
        reset.setObjectName("plain")
        reset.setAutoDefault(False)
        reset.clicked.connect(self._reset_layout)
        foot = QWidget()
        line = QHBoxLayout(foot)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(note, 1)
        line.addWidget(reset)
        return self._page("工具栏", both, foot)

    def _reset_layout(self) -> None:
        self.tool_keys = dict(DEFAULTS)
        for key, items in self.layout_keys.items():
            self._fill_layout(key, [(name, tip, True) for name, tip in items])
        self._sync()

    def _set_key(self, item: QListWidgetItem, key: str) -> None:
        """一个按键只能给一个图标用，已经被占用时移过来。"""
        name, before = item.data(Qt.ItemDataRole.UserRole), ""
        for box in self.layouts.values():
            for other in (box.item(i) for i in range(box.count())):
                if key and other is not item and other.data(KEY_ROLE) == key:
                    before = other.text()
                    self.tool_keys[other.data(Qt.ItemDataRole.UserRole)] = ""
                    other.setData(KEY_ROLE, "")
        self.tool_keys[name] = key
        item.setData(KEY_ROLE, key)
        self._sync()
        if before:
            self.error.setText(f"{key} 原来是“{before}”的快捷键，已改给“{item.text()}”")

    def _fill_layout(self, key: str, items: list[tuple[str, str, bool]]) -> None:
        box = self.layouts[key]
        box.clear()
        for name, tip, shown in items:
            item = QListWidgetItem(icon(name, max(self.devicePixelRatioF(), 1.0)), tip.split("（")[0])
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setData(KEY_ROLE, self.tool_keys.get(name, ""))
            item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsDropEnabled)
            item.setCheckState(Qt.CheckState.Checked if shown else Qt.CheckState.Unchecked)
            box.addItem(item)

    def _layout_value(self, key: str) -> str:
        """和默认一样时存空值，以后默认顺序有调整也能跟上。"""
        box = self.layouts[key]
        items = [box.item(i) for i in range(box.count())]
        text = ",".join(("" if i.checkState() == Qt.CheckState.Checked else "-") + i.data(Qt.ItemDataRole.UserRole)
                        for i in items)
        return "" if text == ",".join(k for k, _ in self.layout_keys[key]) else text

    def _general_page(self) -> QWidget:
        cfg = self.cfg
        system, saving = Card(), Card()
        on_off = ("off", "关闭"), ("on", "开启")
        self.startup = self._segments("on" if autostart.enabled() else "off", *on_off)
        self.startup.setEnabled(autostart.supported())
        system.row("开机自动启动", "登录 Windows 后在托盘里等待", self.startup)
        self.delay = self._segments(str(cfg.delay_seconds), *((str(n), f"{n} 秒") for n in (2, 3, 5, 10)))
        system.row("延时截图", "按快捷键后等待多久", self.delay)
        self.web_blocks = self._segments("on" if cfg.web_blocks else "off", *on_off)
        system.row("自动识别区块", "截图时自动框出表格，以及浏览器里的按钮和段落", self.web_blocks)
        if installed():
            remove = QPushButton("卸载")
            remove.setObjectName("danger")
            remove.setAutoDefault(False)
            remove.clicked.connect(self._leave)
            system.row("卸载妙截", "删除程序和快捷方式，截图文件和设置会保留", remove)
        self.auto_save = self._segments("on" if cfg.auto_save else "off", *on_off)
        saving.row("自动保存", "复制和贴图时，自动在下面的文件夹里存一份", self.auto_save)
        saving.row("保存文件夹", "", self._folder("quick_dir", f"默认：{Config().quick_path}", str(cfg.quick_path)), True)
        note = QLabel("截图时按 Ctrl+Shift+S，可以不弹窗直接存到这个文件夹。\n"
                      "截图历史只保留在内存里，退出程序后自动清空。")
        note.setObjectName("muted")
        return self._page("通用", system, saving, note)

    def _leave(self) -> None:
        if QMessageBox.question(self, "卸载妙截", ASK) == QMessageBox.StandardButton.Yes:
            self.leaving = True
            self.reject()

    def autostart_choice(self) -> bool | None:
        return self.startup.value() == "on" if autostart.supported() else None

    def _folder(self, key: str, placeholder: str, current: str) -> QWidget:
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        edit = self._edit(key, placeholder)
        browse = QPushButton("浏览")
        browse.setObjectName("plain")
        browse.setAutoDefault(False)

        def choose() -> None:
            folder = QFileDialog.getExistingDirectory(self, "选择文件夹", current)
            if folder:
                edit.setText(folder)

        browse.clicked.connect(choose)
        line.addWidget(edit, 1)
        line.addWidget(browse)
        return holder

    # ---- 状态 ----
    def _sync(self) -> None:
        if not hasattr(self, "error"):
            return  # 还在创建界面
        cfg = self.result_config()
        self.offline_card.setVisible(cfg.engine != "llm")
        self.llm_card.setVisible(cfg.engine == "llm")
        self.prompt_reset.setEnabled(bool(cfg.llm_prompt))
        self.opacity_label.setText(f"{cfg.watermark_opacity}%")
        self.preview.mark = Watermark(True, cfg.watermark_text, cfg.watermark_style,
                                      cfg.watermark_opacity, make_stamp(cfg.watermark_time))
        self.preview.update()
        self.error.clear()

    def result_config(self) -> Config:
        values = {k: e.text().strip() for k, e in self.edits.items()}
        values.update({k: b.value for k, b in self.hotkeys.items()})
        prompt = self.prompt.toPlainText().strip()
        values.update(llm_provider=self.provider.value(), llm_saved=self.saved)
        values["llm_prompt"] = "" if prompt == DEFAULT_PROMPT else prompt  # 没改过就跟着新版本的默认走
        return replace(self.cfg, engine=self.engine.value(), target=self.target.value(),
                       translate_view=self.view.value(), auto_save=self.auto_save.value() == "on",
                       web_blocks=self.web_blocks.value() == "on", llm_think=self.think.value() == "on",
                       delay_seconds=int(self.delay.value()),
                       tool_keys=dump_keys(self.tool_keys), areas=self._area_values(),
                       **{k: self._layout_value(k) for k in self.layouts},
                        watermark_time=self.mark_time.value(),
                       watermark_style=self.mark_style.value(),
                       watermark_opacity=self.mark_opacity.value(), **values)

    def problem(self) -> tuple[int, str]:
        """返回 (所在页, 问题说明)，没有问题时说明为空。"""
        cfg = self.result_config()
        own = [key.value for _, _, key, _, _ in self.areas if key.value]
        keys = [b.value for b in self.hotkeys.values() if b.value] + own
        try:
            codes = [parse(k) for k in keys]
        except ValueError as e:
            return 0, str(e)
        if len(set(codes)) != len(codes):
            first = codes[:len(codes) - len(own)]
            return (0 if len(set(first)) != len(first) else AREA_PAGE), "快捷键不能重复"
        if cfg.engine == "llm" and not (cfg.llm_base_url and cfg.llm_model):
            return 1, "请填写接口地址和模型名"
        return 0, ""

    def accept(self) -> None:
        page, problem = self.problem()
        if problem:
            self.nav.button(page).setChecked(True)
            self.pages.setCurrentIndex(page)
            self.error.setText(problem)
        else:
            super().accept()
