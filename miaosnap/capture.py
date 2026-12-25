"""截图遮罩：每个屏幕一个窗口，负责选区、标注和工具栏。"""
from __future__ import annotations

import math

from dataclasses import replace

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QImage, QKeySequence, QPainter, QPainterPath, QPen, QRegion, QScreen
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QToolButton, QWidget
from shiboken6 import isValid

from .beauty import Beauty
from .annotate import Shape, Watermark, compose, draw_shapes, erase, next_number, physical, place_lens, text_font
from .config import log, timed
from .history import History
from .icons import SIZE, icon
from .keys import key_name, parse_keys
from .palette import BeautyPanel, FormBar, MAX_WIDTH, OptionBar, Palette, RedactPanel, SWATCHES, SizePanel
from .redact import find_private, read
from .regions import find_regions
from .render import to_bgr
from .uia import probe
from .windetect import MIN_SIDE, Window, candidates, list_windows, localize, to_local
from .worker import submit

ACCENT = QColor("#1a7fe8")
TOOLS = [("rect", "矩形（按住 Shift 画正方形）"), ("ellipse", "椭圆（按住 Shift 画正圆）"),
          ("arrow", "箭头"),
          ("line", "折线（逐点单击，双击或右键结束；直接拖动画直线）"), ("pen", "画笔"), ("marker", "荧光笔（按住 Shift 画直线）"),
         ("text", "文字"), ("number", "序号（点击放置，自动递增）"), ("mosaic", "马赛克"),
         ("spotlight", "聚光灯（突出框选部分，其余变暗）"), ("magnify", "放大镜（框选要放大的地方，按住 Shift 画正圆或正方形）"),
         ("eraser", "橡皮擦（拖动擦掉线条的一部分，单击删除其他图形）")]
EXTRAS = [("watermark", "水印"), ("redact", "自动打码（可选择要遮的内容）"),
          ("beauty", "美化（圆角、阴影、背景）")]
LINES = ("rect", "ellipse", "arrow", "line", "spotlight", "magnify")  # 选着工具也能直接拖动已选中的这几种图形
STYLED = ("rect", "ellipse", "arrow", "line", "pen", "marker", "text", "number", "magnify")  # 有颜色和粗细的工具
ACTIONS = [("translate", "翻译"), ("ocr", "提取文字"), ("table", "识别表格（可导出 Excel）"), ("qr", "识别二维码和条码"),
           ("pin", "贴图（钉在屏幕上）"), ("long", "长截图（自动滚动）"), ("record", "录制屏幕"),
           ("save", "保存（Ctrl+S，快速保存 Ctrl+Shift+S）"), ("copy", "复制（Enter）")]
STYLE = """
#bar { background: #ffffff; border: 1px solid #c9ced6; border-radius: 4px; }
QToolButton { background: transparent; border: none; border-radius: 3px; padding: 5px; }
QToolButton:hover { background: #e3e9f1; }
QToolButton:checked { background: #1a7fe8; }
#line { background: #d5dae1; }
QToolTip { color: #222; background: #fff; border: 1px solid #c9ced6; padding: 3px; font-size: 12px; }
"""


def arrange(items: list[tuple[str, str]], layout: str) -> list[tuple[str, str, bool]]:
    """按用户的设置排列图标，返回 (名称, 提示, 是否直接显示)。设置里没有的新图标排在后面并显示。"""
    tips = dict(items)
    wanted = [(k.lstrip("-"), not k.startswith("-")) for k in layout.split(",") if k.lstrip("-") in tips]
    known = {k for k, _ in wanted}
    return [(k, tips[k], on) for k, on in [*dict(wanted).items(), *((k, True) for k in tips if k not in known)]]


def with_key(name: str, tip: str) -> str:
    key = Overlay.keys.get(name)
    return f"{tip}\n快捷键 {key}" if key else tip


class MoreBar(QWidget):
    """放不常用的图标，点工具栏上的“更多”时显示。"""

    def __init__(self, overlay: "Overlay") -> None:
        super().__init__(overlay)
        self.setObjectName("bar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(4, 3, 4, 3)
        self.row.setSpacing(1)
        self.hide()

    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        event.accept()


class Toolbar(QWidget):
    def __init__(self, overlay: "Overlay") -> None:
        super().__init__(overlay)
        self.setObjectName("bar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(STYLE)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(4, 3, 4, 3)
        self.row.setSpacing(1)
        self.dpr = max(overlay.shot.devicePixelRatio(), 1.0)
        self.tools = {}
        self.extra = MoreBar(overlay)
        self.tucked: set[str] = set()  # 收进“更多”里的图标
        for key, tip, shown in arrange(TOOLS + EXTRAS, Overlay.layout_marks):
            place = None if shown else self.extra
            if key == "watermark":
                self.mark = self._add(key, "", overlay.toggle_watermark, True, place=place)
                self.mark.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                self.mark.customContextMenuRequested.connect(lambda _: overlay.edit_watermark())
                self.mark.setVisible(not overlay.fixed)
            elif key == "beauty":
                self.beauty = self._add(key, tip, overlay.toggle_beauty, True, place=place)
                self.beauty.setVisible(not overlay.fixed)
            elif key == "redact":
                self.redact = self._add(key, tip, overlay.auto_redact, place=place)
            else:
                self.tools[key] = self._add(key, tip, lambda _=False, k=key: overlay.set_tool(k), True, place=place)
        self._line()
        self._add("undo", "撤销（Ctrl+Z）", overlay.undo)
        self._add("redo", "重做（Ctrl+Y）", overlay.redo)
        self._line()
        actions = [("done", "完成（Enter）", True)] if overlay.fixed else arrange(ACTIONS, Overlay.layout_actions)
        for key, tip, shown in actions:
            self._add(key, tip, lambda _=False, k=key: overlay.finish(k), place=None if shown else self.extra)
        self.more = self._add("more", "更多", overlay.toggle_more, True)
        self.more.setVisible(bool(self.tucked - ({"watermark", "beauty"} if overlay.fixed else set())))
        self._line()
        self._add("cancel", "取消（Esc）", overlay.cancelled.emit, color="#d9363e")
        self.hide()

    def _add(self, name: str, tip: str, slot, checkable: bool = False,
             color: str = "#333a45", place: MoreBar | None = None) -> QToolButton:
        b = QToolButton(place or self)
        b.setIcon(icon(name, self.dpr, color))
        b.setIconSize(QSize(SIZE, SIZE))
        b.setToolTip(with_key(name, tip))
        b.setAccessibleName(tip)
        b.setCheckable(checkable)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.clicked.connect(slot)
        (place or self).row.addWidget(b)
        if place:
            self.tucked.add(name)
            b.clicked.connect(place.hide)
        return b

    def _line(self) -> None:
        line = QWidget(self)
        line.setObjectName("line")
        line.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        line.setFixedSize(1, 18)
        self.row.addSpacing(3)
        self.row.addWidget(line)
        self.row.addSpacing(3)

    def show_state(self, tool: str, mark: Watermark) -> None:
        self.mark.setChecked(mark.on)
        self.beauty.setChecked(Overlay.beauty.on)
        self.mark.setToolTip(with_key("watermark", f"水印：{mark.label}（右键修改文字）" if mark.on or mark.text
                                      else "水印（点击输入文字）"))
        for key, button in self.tools.items():
            button.setChecked(key == tool)
        self.more.setChecked(self.extra.isVisible() or tool in self.tucked)

    # 点在工具栏空隙上时不要传给遮罩，否则会改动选区
    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        event.accept()


class TextEditor(QLineEdit):
    def keyPressEvent(self, event) -> None:
        super().keyPressEvent(event)
        # QLineEdit 会把回车继续传给父窗口，那会触发遮罩的“复制并退出”
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event.accept()


class Overlay(QWidget):
    finished = Signal(str, QImage, QRect)  # 动作、图片、选区在桌面上的逻辑坐标
    cancelled = Signal()
    mark_changed = Signal()
    activated = Signal(object)  # 用户开始在这个屏幕上操作

    # 每个工具各自的 (颜色, 粗细)，程序运行期间下次截图沿用
    eraser = 6  # 橡皮擦的粗细档位
    keys = parse_keys("")  # 选工具的单键快捷键
    layout_marks = layout_actions = ""  # 工具栏图标的顺序，带减号的收进“更多”
    last_form = {"spotlight": "rect", "mosaic": "rect", "magnify": "rect"}  # 形状，下次截图沿用
    ocr = None  # 以下几项自动打码用，由主程序设置
    redact_off: set[str] = set()  # 不需要打码的种类
    redact_words = ""  # 用户另外指定的内容
    save_redact = None
    beauty = Beauty()
    save_beauty = None
    sizes: list[tuple[int, int]] = []  # 常用尺寸，图片像素
    save_sizes = None
    save_area = None  # 记住固定区域，返回要显示的说明
    styles = {kind: ("#f7c325" if kind == "marker" else SWATCHES[0], 4) for kind in STYLED}

    def __init__(self, screen: QScreen, shot: QImage, quick: str = "",
                 mark: Watermark | None = None, windows: list[Window] | None = None,
                 history: History | None = None, fixed: QRect | None = None) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setGeometry(screen.geometry())
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.shot, self.quick = shot, quick
        self.mark = mark or Watermark()
        self.mark_editor: QLineEdit | None = None
        self.sel = QRect()
        self.tool = ""
        self.color, self.pen_width = QColor(SWATCHES[0]), 4
        self.shapes: list[Shape] = []
        self.past: list[list[Shape]] = []
        self.future: list[list[Shape]] = []
        self.active: int | None = None  # 选中的图形，改颜色和粗细时作用于它
        self.restyling = False  # 连续调整样式只记一步撤销
        self.current: Shape | None = None
        self.editor: QLineEdit | None = None
        self.drag = ""  # new | move | 由 l r t b 组成的边
        self.windows = windows or []
        self.chain: list[QRect] = []  # 鼠标下可选的区域，从小到大
        self.level = 0
        self.wheeled = False  # 用滚轮选过层级
        self.fine = False  # 用滚轮选了表格里面更小的一层，移到别的格子时保持
        self.tables: list[QRect] = []  # 从画面里找到的表格
        self.boxes: list[QRect] = []  # 从画面里找到的单元格、面板等
        self.ask_blocks = None  # 查询网页区块的函数 (窗口, x, y)，桌面物理像素
        self.home = screen
        self.screen_origin = screen.geometry().topLeft()
        self.clicked: QRect | None = None  # 按下鼠标时高亮的区域
        self.moving: list[QPointF] = []  # 拖动图形时它原来的点
        self.moved = False
        self.origin = QPoint()
        self.start_sel = QRect()
        self.cursor_pos: QPoint | None = None
        self.live = shot  # 刚抓的画面，翻看历史后可以回来
        self.past_shots = history.matching(shot) if history else []
        self.past_index = -1  # -1 表示当前画面
        self.fixed = fixed is not None  # 给贴图做标注：选区固定，只能完成或取消
        self.bar = Toolbar(self)
        self.palette_box = Palette(self)
        self.palette_box.picked.connect(self.set_color)
        self.options = OptionBar(self, self.bar.dpr)
        self.options.picked.connect(self.set_color)
        self.options.width_picked.connect(self.set_width)
        self.options.more_clicked.connect(self.toggle_palette)
        self.forms = FormBar(self, self.bar.dpr)
        self.forms.picked.connect(self.set_form)
        self.forms.width_picked.connect(self.set_width)
        self.redact_lines = None  # (截图, 选区, 识别出的文字)
        self.redact_box = RedactPanel(self, Overlay.redact_off, Overlay.redact_words)
        self.redact_box.changed.connect(self._redact_changed)
        self.beauty_box = BeautyPanel(self, Overlay.beauty, self.bar.dpr)
        self.beauty_box.changed.connect(self._beauty_changed)
        self.beauty_box.turned_off.connect(self.stop_beauty)
        self.beauty_frame: tuple | None = None  # 画在选区周围的效果，(依据, 图片)
        self.size_box = SizePanel(self, Overlay.sizes)
        self.size_box.applied.connect(self.set_size)
        self.size_box.ratio_picked.connect(self.set_ratio)
        self.size_box.saved_changed.connect(self._sizes_changed)
        self.size_box.area_wanted.connect(self.remember_area)
        self.size_rect = QRect()  # 尺寸标签的位置，点它打开尺寸面板
        self.ratio: float | None = None  # 选区锁定的宽高比
        self.exact: tuple[QSize, QSize] | None = None  # (选区大小, 指定的实际像素)
        self.message = ""  # 短暂显示的提示
        self.message_timer = QTimer(self)
        self.message_timer.setSingleShot(True)
        self.message_timer.timeout.connect(lambda: self.say(""))
        self.scanning = False
        self._sync_bar()
        if self.fixed:
            self.sel = QRect(fixed)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.fixed:
            self._place_bar()

    # ---- 工具栏动作 ----
    def set_tool(self, key: str) -> None:
        self.commit_text()
        self.tool = "" if self.tool == key else key
        self.palette_box.hide()
        self.hide_boxes()
        if self.tool == "eraser":
            self.pen_width = Overlay.eraser
        self._select(None)

    @property
    def style_kind(self) -> str:
        """颜色和粗细当前作用于哪种图形：优先是选中的图形，其次是当前工具。"""
        kind = self.shapes[self.active].kind if self.active is not None else self.tool
        return kind if kind in STYLED else ""

    def _save_style(self) -> None:
        if self.style_kind:
            Overlay.styles[self.style_kind] = (self.color.name(), self.pen_width)
        elif self.tool == "eraser":
            Overlay.eraser = self.pen_width

    def toggle_palette(self) -> None:
        box = self.palette_box
        if box.isVisible():
            box.hide()
            return
        box.set_color(self.color)
        x = self.options.geometry().right() - box.width()
        y = self.options.geometry().bottom() + 5
        if y + box.height() > self.height():
            y = min(self.options.y(), self.bar.y()) - box.height() - 4
        box.move(max(0, min(x, self.width() - box.width())), max(0, y))
        box.show()
        box.raise_()

    def set_color(self, color: QColor) -> None:
        self.color = color
        self._save_style()
        if self.editor:
            self.editor.setStyleSheet(self._editor_style())
        self._restyle(color=QColor(color))
        self._sync_bar()

    def set_width(self, width: int) -> None:
        self.pen_width = min(max(width, 1), MAX_WIDTH)
        self._save_style()
        if self.editor:
            self.editor.setFont(text_font(self.pen_width))
            self.editor.resize(self.editor.width(), self.editor.sizeHint().height())
        self._restyle(width=self.pen_width)
        self._sync_bar()

    def set_form(self, form: str) -> None:
        """换聚光灯或马赛克的形状。选中的图形一起变；矩形不能变成圈选或涂抹，只影响之后画的。"""
        shape = self.shapes[self.active] if self.active is not None else None
        kind = shape.kind if shape is not None else self.tool
        if kind not in Overlay.last_form:
            return
        Overlay.last_form = {**Overlay.last_form, kind: form}
        if shape is not None and shape.form != form:
            if kind == "magnify":
                self._restyle(form=form)
                self.restyling = False
            elif form in ("free", "brush"):
                self.tool = kind
                self._select(None)
            else:
                box = shape.region().boundingRect()
                self._restyle(form=form, points=[box.topLeft(), box.bottomRight()])
                self.restyling = False
        self._sync_bar()

    def _restyle(self, **changes) -> None:
        if self.lining:  # 折线画到一半时也能改
            self.current = replace(self.current, **changes)
            self.update()
            return
        if self.active is None or self.editor:
            return
        if not self.restyling:
            self._remember()
            self.restyling = True
        self.shapes[self.active] = replace(self.shapes[self.active], **changes)
        self.update()

    def _select(self, index: int | None) -> None:
        self.active, self.restyling = index, False
        if index is not None:
            shape = self.shapes[index]
            self.color, self.pen_width = QColor(shape.color), shape.width
        elif self.style_kind:
            name, self.pen_width = Overlay.styles[self.style_kind]
            self.color = QColor(name)
        self._sync_bar()
        self.update()

    def _shape_at(self, pos: QPointF) -> int | None:
        return next((i for i in reversed(range(len(self.shapes))) if self.shapes[i].hit(pos)), None)

    def _editor_style(self) -> str:
        return (f"color: {self.color.name()}; background: transparent;"
                "border: 1px dashed #1a7fe8; padding: 0;")

    def _sync_bar(self) -> None:
        self.bar.show_state(self.tool, self.mark)
        self._sync_options()

    def _sync_options(self) -> None:
        """把选项条放到对应工具图标的下方，放不下就放到工具栏上方。"""
        kind = self.style_kind
        chosen = self.shapes[self.active] if self.active is not None else None
        shaped = chosen.kind if chosen else self.tool
        if shaped in Overlay.last_form and not self.bar.isHidden() and not self.mark_editor:
            self.forms.show_form(shaped, chosen.form if chosen else Overlay.last_form[shaped], self.pen_width)
            self._put_beside(self.forms, shaped)
        elif shaped == "eraser" and not self.bar.isHidden() and not self.mark_editor:
            self.forms.show_form("eraser", "", self.pen_width)
            self._put_beside(self.forms, "eraser")
        else:
            self.forms.hide()
        if not kind or self.bar.isHidden() or self.mark_editor:
            self.options.hide()
            self.palette_box.hide()
            return
        self.options.show_style(kind, self.color, self.pen_width)
        self._put_beside(self.options, kind)
        if self.forms.isVisible():  # 放大镜既有形状又有颜色和倍数，两条并排
            gap, total = 6, self.forms.width() + 6 + self.options.width()
            x = max(0, min(self.forms.x(), self.width() - total))
            self.forms.move(x, self.forms.y())
            self.options.move(x + self.forms.width() + gap, self.options.y())

    def _anchor(self, kind: str) -> QToolButton:
        bar = self.bar
        if kind in bar.tucked or kind == "more":
            return bar.more
        return getattr(bar, kind) if kind in ("redact", "beauty") else bar.tools[kind]

    def toggle_more(self) -> None:
        extra = self.bar.extra
        if extra.isVisible():
            extra.hide()
        else:
            self.hide_boxes()
            self.palette_box.hide()
            self.options.hide()
            self.forms.hide()
            extra.adjustSize()
            self._put_beside(extra, "more")
        self.bar.show_state(self.tool, self.mark)

    def _put_beside(self, box: QWidget, kind: str) -> None:
        w, h = box.width(), box.height()
        x = self.bar.x() + self._anchor(kind).geometry().center().x() - 24
        y = self.bar.y() + self.bar.height() + 4
        if y + h > self.height():
            y = self.bar.y() - h - 4
        box.move(max(0, min(x, self.width() - w)), y)
        box.show()
        box.raise_()

    # ---- 水印 ----
    def toggle_watermark(self) -> None:
        self.commit_text()
        if self.mark_editor:
            self.close_mark_editor(save=True, allow_empty=True)
        elif self.mark.on or self.mark.text:
            self._set_mark(not self.mark.on, self.mark.text)
        else:
            self.edit_watermark()
        self._sync_bar()

    def edit_watermark(self) -> None:
        self.commit_text()
        if self.mark_editor:
            return
        self.palette_box.hide()
        edit = TextEditor(self.mark.text, self)
        edit.setPlaceholderText("水印文字，留空则只显示日期时间" if self.mark.stamp
                                else "输入水印文字，回车确定")
        edit.setMaxLength(60)
        edit.setStyleSheet("background: #fff; color: #222; border: 1px solid #1a7fe8;"
                           "border-radius: 3px; padding: 5px; font-size: 13px;")
        edit.resize(260, edit.sizeHint().height())
        y = self.bar.y() + self.bar.height() + 4
        if y + edit.height() > self.height():
            y = self.bar.y() - edit.height() - 4
        edit.move(self.bar.x(), y)
        edit.returnPressed.connect(
            lambda: self.close_mark_editor(save=True, allow_empty=True))
        edit.show()
        edit.selectAll()
        edit.setFocus()
        self.mark_editor = edit
        self._sync_options()

    def close_mark_editor(self, save: bool, allow_empty: bool = False) -> None:
        """allow_empty：用户明确确认时才接受空文字，点到别处不算。"""
        edit, self.mark_editor = self.mark_editor, None
        if edit is None:
            return
        text = edit.text().strip()
        edit.hide()
        edit.deleteLater()
        if save and (text or allow_empty):
            self._set_mark(bool(text or self.mark.stamp), text)
        self._sync_bar()
        self.setFocus()

    def _set_mark(self, on: bool, text: str) -> None:
        if (on, text) != (self.mark.on, self.mark.text):
            self.mark.on, self.mark.text = on, text
            self.mark_changed.emit()
        self.update()

    def undo(self) -> None:
        if self.lining:  # 退回折线的上一个点
            del self.current.points[-2]
            if len(self.current.points) < 2:
                self.current = None
            self.update()
            return
        self.commit_text()
        if self.past:
            self.future.append(self.shapes)
            self.shapes = self.past.pop()
            self._select(None)

    def redo(self) -> None:
        if self.future:
            self.past.append(self.shapes)
            self.shapes = self.future.pop()
            self._select(None)

    def _remember(self) -> None:
        self.past.append(list(self.shapes))
        self.future.clear()

    def finish(self, action: str) -> None:
        self.commit_text()
        self.close_mark_editor(save=True)
        if self.sel.width() < 2 or self.sel.height() < 2:
            return
        # 水印会干扰文字识别，翻译和提取文字时不加
        mark = None if action in ("translate", "ocr", "table", "qr", "long", "record", "done") else self.mark
        image = compose(self.shot, self.region, self.shapes, mark)
        place = self.sel.translated(self.geometry().topLeft())
        if Overlay.beauty.on and not self.fixed and action in ("copy", "save", "quicksave", "pin"):
            image = Overlay.beauty.apply(image)
            m = Overlay.beauty.margin
            place.adjust(-m, -m, m, m)  # 贴图多了边距，内容仍然在原来的位置
        self.finished.emit(action, image, place)

    # ---- 小面板 ----
    @property
    def boxes_open(self) -> bool:
        return any(b.isVisible() for b in (self.redact_box, self.beauty_box, self.size_box))

    def hide_boxes(self) -> None:
        for box in (self.redact_box, self.beauty_box, self.size_box):
            box.hide()

    # ---- 美化 ----
    def toggle_beauty(self) -> None:
        """点图标只打开或收起面板，关闭美化要在面板里点，避免想调整时误关。"""
        if self.beauty_box.isVisible():
            self.hide_boxes()
        else:
            self.edit_beauty()

    def stop_beauty(self) -> None:
        Overlay.beauty.on = False
        self.hide_boxes()
        self._place_bar()
        self._beauty_changed()

    def _paint_beauty(self, p: QPainter) -> None:
        """在选区周围直接画出背景、阴影和圆角，看到的就是最后的样子。"""
        region, k = self.region, self.shot.devicePixelRatio()
        size = physical(region, k).size()
        key = (size.width(), size.height(), Overlay.beauty.dump())
        if self.beauty_frame is None or self.beauty_frame[0] != key:
            blank = QImage(size, QImage.Format.Format_RGB32)
            blank.setDevicePixelRatio(k)
            self.beauty_frame = key, Overlay.beauty.apply(blank, hole=True)
        frame = self.beauty_frame[1]
        m = round(Overlay.beauty.margin * k) / k
        radius = min(Overlay.beauty.radius, min(region.width(), region.height()) / 2)
        if radius:  # 被圆角切掉的四个角不属于结果，和选区外面一样变暗
            corners, kept = QPainterPath(), QPainterPath()
            corners.addRect(region)
            kept.addRoundedRect(region, radius, radius)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.fillPath(corners.subtracted(kept), QColor(0, 0, 0, 110))
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.drawImage(QPointF(region.x() - m, region.y() - m), frame)

    def edit_beauty(self) -> None:
        """打开美化面板，同时开启美化。"""
        self.commit_text()
        self.tool = ""
        self._select(None)
        self.hide_boxes()
        self.bar.extra.hide()
        Overlay.beauty.on = True
        self._place_bar()
        self._put_beside(self.beauty_box, "beauty")
        self._beauty_changed()

    def _beauty_changed(self) -> None:
        if self.beauty_box.isVisible():
            self.beauty_box.show_sample(compose(self.shot, self.region, self.shapes, self.mark))
        if Overlay.save_beauty:
            Overlay.save_beauty(Overlay.beauty)
        self._sync_bar()

    # ---- 精确选区 ----
    @property
    def region(self) -> QRectF:
        """要截取的范围。指定了实际像素时可能不是整数个逻辑像素。"""
        if self.exact is None or self.exact[0] != self.sel.size():
            return QRectF(self.sel)
        k, size = self.shot.devicePixelRatio(), self.exact[1]
        x = min(round(self.sel.x() * k), self.shot.width() - size.width())
        y = min(round(self.sel.y() * k), self.shot.height() - size.height())
        return QRectF(x / k, y / k, size.width() / k, size.height() / k)

    def toggle_size_box(self) -> None:
        if self.size_box.isVisible():
            self.hide_boxes()
            self.setFocus()
            return
        self.hide_boxes()
        box = self.size_box
        size = physical(self.region, self.shot.devicePixelRatio())
        box.show_size(size.width(), size.height())
        x = min(self.size_rect.x(), self.width() - box.width() - 4)
        y = min(self.size_rect.bottom() + 5, self.height() - box.height() - 4)
        box.move(max(x, 0), max(y, 0))
        box.show()
        box.raise_()
        box.w_edit.setFocus()
        box.w_edit.selectAll()

    def set_size(self, width: int, height: int) -> None:
        """把选区设为指定的实际像素，左上角不动；超出屏幕时往回挪，比屏幕大时取屏幕大小。"""
        k = self.shot.devicePixelRatio()
        width, height = min(width, self.shot.width()), min(height, self.shot.height())
        w, h = max(1, round(width / k)), max(1, round(height / k))
        x, y = min(self.sel.x(), self.width() - w), min(self.sel.y(), self.height() - h)
        self.sel = QRect(max(x, 0), max(y, 0), w, h)
        self.exact = (self.sel.size(), QSize(width, height))
        self.size_box.show_size(width, height)
        self._place_bar()
        self.update()

    def set_ratio(self, ratio: float | None) -> None:
        self.ratio = ratio
        if ratio:
            size = physical(self.region, self.shot.devicePixelRatio())
            w = min(size.width(), self.shot.width(), self.shot.height() * ratio)
            self.set_size(max(1, round(w)), max(1, round(w / ratio)))

    def _sizes_changed(self, sizes: list) -> None:
        Overlay.sizes = sizes
        if Overlay.save_sizes:
            Overlay.save_sizes(sizes)

    def remember_area(self) -> None:
        if Overlay.save_area and not self.sel.isEmpty():
            size = self.shot.width(), self.shot.height()
            area = physical(self.region, self.shot.devicePixelRatio()).intersected(self.shot.rect())
            text = Overlay.save_area(self.home, size, area)
            self.hide_boxes()
            self.setFocus()
            self.say(text, 8)

    def select_pixels(self, area: QRect) -> None:
        """选中图片上的一块，单位是实际像素。"""
        k = self.shot.devicePixelRatio()
        self.sel = QRect(round(area.x() / k), round(area.y() / k),
                         max(1, round(area.width() / k)), max(1, round(area.height() / k)))
        self.exact = (self.sel.size(), area.size())
        self._place_bar()
        self.update()

    # ---- 自动打码 ----
    def say(self, text: str, seconds: float = 0) -> None:
        self.message = text
        self.message_timer.stop()
        if seconds:
            self.message_timer.start(int(seconds * 1000))
        self.update()

    def auto_redact(self) -> None:
        """识别选区并打码，同时打开选项面板。再点一次收起面板。"""
        if self.sel.isEmpty() or Overlay.ocr is None:
            return
        if self.redact_box.isVisible():
            self.hide_boxes()
            return
        self.commit_text()
        self.tool = ""
        self._select(None)
        self.hide_boxes()
        self._put_beside(self.redact_box, "redact")
        self._apply_redact()

    def _redact_changed(self) -> None:
        Overlay.redact_off, Overlay.redact_words = self.redact_box.off, self.redact_box.words.text()
        if Overlay.save_redact:
            Overlay.save_redact(Overlay.redact_off, Overlay.redact_words)
        self._apply_redact()

    def _apply_redact(self) -> None:
        """按现在的选项打码。文字只识别一次，改选项时直接重新查找。"""
        if self.redact_lines and self.redact_lines[0] is self.shot and self.redact_lines[1] == self.sel:
            self._cover_private(self.redact_lines[2])
            return
        if self.scanning:
            return  # 识别完成后会用最新的选项
        self.scanning = True
        self.say("正在查找…")
        shot, sel = self.shot, QRect(self.sel)
        ocr, bgr = Overlay.ocr, to_bgr(compose(shot, sel, []))

        def done(lines) -> None:
            if not isValid(self):
                return  # 截图已经结束
            self.scanning = False
            if self.shot is not shot or self.sel != sel:
                self.say("选区变了，请再点一次自动打码" if not self.sel.isEmpty() else "", 6)
                return
            self.redact_lines = (shot, sel, lines)
            self._cover_private(lines)

        def failed(message: str) -> None:
            if isValid(self):
                self.scanning = False
                self.say(message, 6)

        submit(lambda: read(ocr, bgr), done, failed)

    def _cover_private(self, lines) -> None:
        """换掉上一次自动打的码；找到的每一处都是普通马赛克，可以单独移动、删除或撤销。"""
        dpr = self.shot.devicePixelRatio()
        origin = physical(QRectF(self.sel), dpr).intersected(self.shot.rect()).topLeft()
        found = []
        for x0, y0, x1, y1 in find_private(lines, self.redact_box.off, self.redact_box.words.text()):
            box = QRectF(QPointF((origin.x() + x0) / dpr, (origin.y() + y0) / dpr),
                         QPointF((origin.x() + x1) / dpr, (origin.y() + y1) / dpr)).intersected(QRectF(self.sel))
            if not box.isEmpty():
                found.append(Shape("mosaic", QColor(self.color), self.pen_width,
                                   [box.topLeft(), box.bottomRight()], coarse=True))
        others = [s for s in self.shapes if not s.coarse]
        if found or len(others) != len(self.shapes):
            self._remember()
            self.shapes = others + found
        self._select(None)
        self.say(f"已打码 {len(found)} 处，请检查有没有遗漏" if found else "没有找到要打码的内容，请自行检查", 6)

    # ---- 截图历史 ----
    def step_history(self, step: int) -> None:
        """step 为 1 看更早的一张，-1 看更新的一张。"""
        index = min(max(self.past_index + step, -1), len(self.past_shots) - 1)
        if index == self.past_index or self.fixed:
            return
        self._reset()
        self.past_index = index
        if index < 0:
            self.shot = self.live
            return
        entry = self.past_shots[index]
        self.shot, self.sel, self.shapes = entry.load(), QRect(entry.sel), list(entry.shapes)
        self.chain = []
        if self.quick:
            return
        self._place_bar()
        self.update()

    def reuse_selection(self) -> None:
        if self.past_shots and not self.fixed:
            self.sel = QRect(self.past_shots[0].sel)
            self.finish(self.quick) if self.quick else self._place_bar()
            self.update()

    def clear_shapes(self) -> None:
        if self.shapes:
            self._remember()
            self.shapes = []
            self._select(None)

    # ---- 文字标注 ----
    def _open_editor(self, pos: QPoint) -> None:
        edit = TextEditor(self)
        edit.setFont(text_font(self.pen_width))
        edit.setStyleSheet(self._editor_style())
        edit.setTextMargins(0, 0, 0, 0)
        edit.move(pos)
        edit.resize(max(80, self.sel.right() - pos.x()), edit.sizeHint().height())
        edit.returnPressed.connect(self.commit_text)
        edit.show()
        edit.setFocus()
        self.editor = edit

    # ---- 折线和橡皮擦 ----
    @property
    def lining(self) -> bool:
        """折线正画到一半。最后一个点跟着鼠标走，还没有确定。"""
        return self.current is not None and self.current.kind == "line"

    def _line_point(self, event) -> QPointF:
        """折线的下一个点，按住 Shift 时只取 45° 的倍数。"""
        pos, points = event.position(), self.current.points
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and len(points) > 1:
            d = pos - points[-2]
            step = math.pi / 4
            angle, length = round(math.atan2(d.y(), d.x()) / step) * step, math.hypot(d.x(), d.y())
            pos = points[-2] + QPointF(math.cos(angle), math.sin(angle)) * length
        return pos

    def end_line(self) -> None:
        shape, self.current = self.current, None
        points = [p for i, p in enumerate(shape.points[:-1]) if not i or p != shape.points[i - 1]]
        self._add_shape(replace(shape, points=points))

    def _rub(self, to: QPointF) -> None:
        """橡皮从上一个位置擦到 to。一次按下到松开算一步撤销。"""
        out, changed = [], False
        for shape in self.shapes:
            left = erase(shape, self.rub_at, to, self.eraser_size)
            changed = changed or left is not None
            out += [shape] if left is None else left
        self.rub_at = to
        if changed:
            if not self.moved:
                self._remember()
                self.moved = True
            self.shapes = out

    @property
    def eraser_size(self) -> float:
        return 6 + self.pen_width * 3

    def commit_text(self) -> None:
        if self.lining:
            self.end_line()
        edit, self.editor = self.editor, None
        if edit is None:
            return
        shape = Shape("text", QColor(self.color), self.pen_width,
                      [QPointF(edit.pos())], edit.text())
        edit.hide()
        edit.deleteLater()
        self._add_shape(shape)
        self.setFocus()

    def _add_shape(self, shape: Shape) -> None:
        if not shape.is_trivial():
            self._remember()
            self.shapes.append(shape)
            self._select(len(self.shapes) - 1)  # 画完即选中，可以接着调颜色和粗细
        self.update()

    def delete_active(self) -> None:
        if self.active is not None:
            self._remember()
            del self.shapes[self.active]
            self._select(None)

    # ---- 窗口识别 ----
    @property
    def hover(self) -> QRect | None:
        if not self.chain or not self.sel.isEmpty() or self.drag:
            return None
        return self.chain[min(self.level, len(self.chain) - 1)]

    def track(self, pos: QPoint) -> None:
        """鼠标移动后更新可选区域。没有识别到任何窗口时不提供自动选择。"""
        self.cursor_pos = pos
        self._refresh_chain()
        top = next((w for w in self.windows if w.rect.contains(pos)), None) if self.past_index < 0 else None
        if self.ask_blocks and top and top.browser:
            k = self.shot.devicePixelRatio()
            at = self.screen_origin + QPoint(round(pos.x() * k), round(pos.y() * k))
            self.ask_blocks(top.browser, at.x(), at.y())

    def _refresh_chain(self) -> None:
        pos = self.cursor_pos
        usable = (self.windows or self.tables) and self.past_index < 0 and pos is not None
        chain = candidates(self.windows, pos, self.rect(), self.tables, self.boxes) if usable else []
        if chain != self.chain:
            # 用滚轮选过的一层，在新查到别的区块时不能被换掉
            picked = self.chain[self.level] if self.wheeled and self.level < len(self.chain) else None
            self.chain = chain
            if picked in chain and not (self.fine and picked not in self.tables):
                self.level = chain.index(picked)
            else:
                self.level = 0 if self.fine else self._table_level()
                self.wheeled = False

    def _table_level(self) -> int:
        """默认选整张表格，不在表格上时选最小的一层。"""
        return next((i for i, r in enumerate(self.chain) if r in self.tables), 0)

    def find_tables(self) -> None:
        """在后台从画面里找表格。"""
        shot, k = self.shot, self.shot.devicePixelRatio()

        def work():
            with timed("识别画面里的表格"):
                return find_regions(to_bgr(shot), k)

        submit(work, lambda found: isValid(self) and self.set_regions(*found), lambda _: None)

    def set_regions(self, tables: list[QRect], boxes: list[QRect]) -> None:
        k = self.shot.devicePixelRatio()
        self.tables, self.boxes = ([to_local(r, QPoint(), k, self.rect()) for r in group] for group in (tables, boxes))
        log.info("画面里找到 %d 个表格，%d 个格子", len(tables), len(boxes))
        if self.cursor_pos is not None and self.sel.isEmpty() and not self.drag:
            self._refresh_chain()
            self.update()

    def add_blocks(self, browser: int, rects: list[QRect]) -> None:
        """后台查到了鼠标下的网页区块。"""
        for w in self.windows:
            if w.browser != browser:
                continue
            for r in rects:
                local = to_local(r, self.screen_origin, self.shot.devicePixelRatio(), w.rect)
                if min(local.width(), local.height()) >= MIN_SIDE and local not in w.children:
                    w.children.append(local)
        if self.cursor_pos is not None and self.sel.isEmpty() and not self.drag:
            self._refresh_chain()
            self.update()

    def leaveEvent(self, _event) -> None:
        self.cursor_pos, self.chain = None, []
        self.update()

    # ---- 鼠标 ----
    def _grab_shape(self, index: int, pos: QPointF) -> None:
        """选中图形并准备拖动。"""
        self._select(index)
        self.drag, self.moved = "shape", False
        shape = self.shapes[index]
        self.only_lens = shape.lens.contains(pos) and not shape.box.contains(pos)  # 放大图可以单独挪
        self.moving = list(self.shapes[index].points)
        self.origin = pos.toPoint()

    def _hit(self, pos: QPoint) -> str:
        if self.sel.isEmpty():
            return "new"
        m, s = 6, self.sel
        if not s.adjusted(-m, -m, m, m).contains(pos):
            return "new"
        edge = "l" if abs(pos.x() - s.left()) <= m else "r" if abs(pos.x() - s.right()) <= m else ""
        edge += "t" if abs(pos.y() - s.top()) <= m else "b" if abs(pos.y() - s.bottom()) <= m else ""
        return edge or "move"

    def _update_cursor(self, pos: QPoint) -> None:
        shapes = Qt.CursorShape
        if self.size_rect.contains(pos) and not self.sel.isEmpty() and not self.fixed and not self.tool:
            self.setCursor(shapes.PointingHandCursor)
            return
        if self.tool:
            self.setCursor(shapes.CrossCursor)
            return
        hit = self._hit(pos)
        self.setCursor({"new": shapes.CrossCursor, "move": shapes.SizeAllCursor,
                        "l": shapes.SizeHorCursor, "r": shapes.SizeHorCursor,
                        "t": shapes.SizeVerCursor, "b": shapes.SizeVerCursor,
                        "lt": shapes.SizeFDiagCursor, "rb": shapes.SizeFDiagCursor,
                        "rt": shapes.SizeBDiagCursor, "lb": shapes.SizeBDiagCursor}[hit])

    def mousePressEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self.lining and event.button() == Qt.MouseButton.RightButton:
            self.end_line()
            return
        if event.button() == Qt.MouseButton.RightButton:
            if self.sel.isEmpty() or self.fixed:
                self.cancelled.emit()
            else:  # 右键先放弃当前选区，再按一次退出
                self._reset()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self.activated.emit(self)
        self.palette_box.hide()
        self.bar.extra.hide()
        if self.boxes_open:
            self.hide_boxes()
            self.setFocus()
        if self.mark_editor:
            self.close_mark_editor(save=True)
            return
        if self.size_rect.contains(pos) and not self.sel.isEmpty() and not self.fixed and not self.quick and (
                not self.tool or not self.sel.contains(pos)) and not self.lining:
            self.commit_text()
            self.toggle_size_box()
            return
        if self.tool and not self.sel.isEmpty():
            if self.editor:
                self.commit_text()
            elif self.lining:
                self.current.points[-1] = self._line_point(event)
                self.current.points.append(event.position())
                self.update()
            elif self.tool == "eraser":
                self.drag, self.moved = "erase", False
                self.origin, self.rub_at = pos, event.position()
                self._rub(event.position())
                self.update()
            elif self.tool == "text":
                found = self._shape_at(event.position())
                if found is not None and self.shapes[found].kind == "text":
                    self._grab_shape(found, event.position())
                elif self.sel.contains(pos):
                    self._select(None)
                    self._open_editor(pos)
            elif self.tool == "number":
                found = self._shape_at(event.position())
                if found is not None and self.shapes[found].kind == "number":
                    self._grab_shape(found, event.position())
                elif self.sel.contains(pos):
                    self._select(None)
                    self._add_shape(Shape("number", QColor(self.color), self.pen_width,
                                          [event.position()], next_number(self.shapes)))
            elif (self.tool in LINES and self.active is not None
                    and self.shapes[self.active].kind in LINES
                    and self.shapes[self.active].hit(event.position())):
                self._grab_shape(self.active, event.position())
            else:
                self._select(None)  # 新图形用当前工具自己的颜色和粗细
                self.current = Shape(self.tool, QColor(self.color), self.pen_width, [event.position()],
                                     form=Overlay.last_form.get(self.tool, "rect"))
                if self.tool == "line":
                    self.current.points.append(event.position())
            return
        found = self._shape_at(event.position())
        if found is not None and self.sel.contains(pos):
            self._grab_shape(found, event.position())
            return
        self._select(None)
        if self.fixed:
            return
        if self.sel.isEmpty():
            self.track(pos)  # 遮罩弹出后没移动鼠标就单击，也能选中
        self.clicked = self.hover
        self.drag = self._hit(pos)
        if self.drag == "new":
            self._reset()
            self.drag = "new"
        self.origin, self.start_sel = pos, QRect(self.sel)
        self.bar.hide()
        self.bar.extra.hide()
        self._sync_options()

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        if self.sel.isEmpty() and not self.drag:
            self.track(pos)
        self.cursor_pos = pos
        if self.drag == "shape":
            delta = pos - self.origin
            if self.moved or delta.manhattanLength() > 2:
                if not self.moved:
                    self._remember()
                    self.moved = True
                self.shapes[self.active] = replace(
                    self.shapes[self.active], points=[q if self.only_lens and i < 2 else q + QPointF(delta)
                                                    for i, q in enumerate(self.moving)])
        elif self.drag == "erase":
            self._rub(event.position())
        elif self.lining:
            self.current.points[-1] = self._line_point(event)
        elif self.current:
            straight = self.current.kind == "marker" and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            if straight:
                self.current.points[1:] = [QPointF(event.position().x(), self.current.points[0].y())]
            elif self.current.form in ("free", "brush"):
                if (event.position() - self.current.points[-1]).manhattanLength() >= 4:  # 点太密会拖慢绘制
                    self.current.points.append(event.position())
            elif self.current.kind in ("pen", "marker"):
                self.current.points.append(event.position())
            else:
                end = event.position()
                if (self.current.kind in ("rect", "ellipse", "spotlight", "mosaic", "magnify")
                        and event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                    a = self.current.points[0]
                    dx, dy = end.x() - a.x(), end.y() - a.y()
                    side = max(abs(dx), abs(dy))
                    end = QPointF(a.x() + (side if dx >= 0 else -side),
                                  a.y() + (side if dy >= 0 else -side))
                self.current.points[1:] = [end]
        elif self.drag == "new":
            if self.ratio:
                self.sel = keep_ratio(self.origin, pos, self.ratio, self.rect())
            else:
                self.sel = span(self.origin, pos).intersected(self.rect())
        elif self.drag == "move":
            s = self.start_sel.translated(pos - self.origin)
            s.moveLeft(min(max(s.left(), 0), self.width() - s.width()))
            s.moveTop(min(max(s.top(), 0), self.height() - s.height()))
            self.sel = s
        elif self.drag:
            a, b = self.start_sel.topLeft(), self.start_sel.bottomRight()
            if self.ratio:
                fixed = QPoint(b.x() if "l" in self.drag else a.x(), b.y() if "t" in self.drag else a.y())
                self.sel = keep_ratio(fixed, pos, self.ratio, self.rect(), self.drag)
                self.update()
                return
            if "l" in self.drag:
                a.setX(pos.x())
            if "r" in self.drag:
                b.setX(pos.x())
            if "t" in self.drag:
                a.setY(pos.y())
            if "b" in self.drag:
                b.setY(pos.y())
            self.sel = span(a, b).intersected(self.rect())
        else:
            self._update_cursor(pos)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.lining:
            first, last = self.current.points[0], self.current.points[-1]
            if len(self.current.points) == 2 and (last - first).manhattanLength() > 8:
                self.current.points.append(last)  # 按住拖动，直接画一条直线
                self.end_line()
            return
        if self.drag == "erase":
            self.drag = ""
            found = self._shape_at(event.position())
            if not self.moved and found is not None and (event.position().toPoint() - self.origin).manhattanLength() < 4:
                self._remember()
                self.shapes = [s for i, s in enumerate(self.shapes) if i != found]
            self.update()
            return
        if self.current:
            shape, self.current = self.current, None
            if shape.is_trivial():  # 原地点一下是选中已有图形
                self._select(self._shape_at(event.position()))
            else:
                if shape.kind == "magnify":
                    shape = place_lens(shape, QRectF(self.sel))
                self._add_shape(shape)
            return
        if self.drag == "shape":
            self.drag = ""
            return
        if not self.drag:
            return
        self.drag = ""
        if self.sel.width() < 4 or self.sel.height() < 4:
            picked, self.clicked = self.clicked, None
            self._reset()
            if picked is None:
                return
            self.sel = QRect(picked)  # 单击选中自动识别的窗口或控件
            self.update()
        if self.quick:
            self.finish(self.quick)
        else:
            self._place_bar()

    def mouseDoubleClickEvent(self, event) -> None:
        if self.lining and event.button() == Qt.MouseButton.LeftButton:
            self.end_line()
            return
        if self.tool in ("eraser", "number", "line"):  # 连续快速点击，每一下都算数
            self.mousePressEvent(event)
            return
        if (event.button() == Qt.MouseButton.LeftButton and not self.tool
                and self.sel.contains(event.position().toPoint())):
            self.finish("done" if self.fixed else "copy")

    def wheelEvent(self, event) -> None:
        if self.hover and event.angleDelta().y():
            step = 1 if event.angleDelta().y() > 0 else -1
            self.level = min(max(self.level + step, 0), len(self.chain) - 1)
            self.wheeled, self.fine = True, self.level < self._table_level()
            self.update()
            return
        if (self.tool or self.active is not None) and event.angleDelta().y():
            self.set_width(self.pen_width + (1 if event.angleDelta().y() > 0 else -1))

    def _reset(self) -> None:
        self.close_mark_editor(save=False)
        if self.editor:
            self.editor.deleteLater()
            self.editor = None
        self.palette_box.hide()
        self.hide_boxes()
        self.bar.extra.hide()
        self.sel, self.drag, self.tool, self.current = QRect(), "", "", None
        self.shapes, self.past, self.future = [], [], []
        self.active, self.restyling = None, False
        self.bar.hide()
        self._sync_bar()
        self.update()

    def _place_bar(self) -> None:
        self.bar.adjustSize()
        w, h = self.bar.width(), self.bar.height()
        x = min(max(self.sel.right() - w, 4), max(4, self.width() - w - 4))
        gap = 8 + (Overlay.beauty.margin if Overlay.beauty.on and not self.fixed else 0)  # 不挡住美化的背景
        y = self.sel.bottom() + gap
        if y + h > self.height():
            y = self.sel.top() - h - gap
        if y < 0:
            y = self.sel.bottom() - h - 8
        self.bar.move(x, y)
        self.bar.show()
        self.bar.raise_()
        self._sync_options()

    # ---- 键盘 ----
    def keyPressEvent(self, event) -> None:
        key = event.key()
        steps = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                 Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        control = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if self.bar.extra.isVisible() and key == Qt.Key.Key_Escape:
            self.bar.extra.hide()
            self._sync_bar()
            return
        if self.boxes_open and key == Qt.Key.Key_Escape:
            self.hide_boxes()
            self.setFocus()
            return
        if self.palette_box.isVisible() and key == Qt.Key.Key_Escape:
            self.palette_box.hide()
            self.setFocus()
            return
        if self.mark_editor:
            if key == Qt.Key.Key_Escape:
                self.close_mark_editor(save=False)
            return
        if key == Qt.Key.Key_Escape:
            if self.lining:
                self.current = None
                self.update()
            elif self.editor:
                self.editor.clear()
                self.commit_text()
            elif self.tool:
                self.set_tool(self.tool)
            else:
                self.cancelled.emit()
        elif self.editor:
            return
        elif self.lining and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.end_line()
        elif key == Qt.Key.Key_Z and control and shift:
            self.clear_shapes()
        elif event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
        elif event.matches(QKeySequence.StandardKey.Redo) or (
                key == Qt.Key.Key_Y and event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.redo()
        elif self.fixed and (key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                             or event.matches(QKeySequence.StandardKey.Copy)):
            self.finish("done")
        elif self.fixed and (key in steps or event.matches(QKeySequence.StandardKey.Save)):
            return
        elif key == Qt.Key.Key_S and control and shift:
            self.finish("quicksave")
        elif key in (Qt.Key.Key_Comma, Qt.Key.Key_Period) and not control:
            self.step_history(1 if key == Qt.Key.Key_Comma else -1)
        elif key == Qt.Key.Key_R and not control and self.sel.isEmpty():
            self.reuse_selection()
        elif event.matches(QKeySequence.StandardKey.Save):
            self.finish("save")
        elif event.matches(QKeySequence.StandardKey.Copy) or key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish("copy")
        elif key == Qt.Key.Key_C and self.sel.isEmpty() and self.cursor_pos:
            QGuiApplication.clipboard().setText(self._pixel(self.cursor_pos).name().upper())
            self.cancelled.emit()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_active()
        elif key_name(event):
            if not event.isAutoRepeat():
                self.press_tool(key_name(event))
        elif key in steps and not self.sel.isEmpty():
            dx, dy = steps[key]
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                new = self.sel.adjusted(0, 0, dx, dy)
                if self.ratio:
                    w = new.width() if dx else round(new.height() * self.ratio)
                    new.setSize(QSize(w, round(w / self.ratio)))
            else:
                new = self.sel.translated(dx, dy)
            if self.rect().contains(new) and new.width() > 3 and new.height() > 3:
                self.sel = new
                self._place_bar()
                self.update()

    def press_tool(self, key: str) -> None:
        """按快捷键相当于点工具栏上的图标，收进“更多”的也可以。"""
        name = next((n for n, k in Overlay.keys.items() if k == key), "")
        if not name or self.sel.isEmpty() or self.drag or self.quick or isinstance(self.focusWidget(), QLineEdit):
            return
        self.bar.extra.hide()
        if name in self.bar.tools:
            self.set_tool(name)
        elif name == "redact":
            self.auto_redact()
        elif self.fixed:  # 给贴图做标注时只有标注工具
            return
        elif name == "watermark":
            self.toggle_watermark()
        elif name == "beauty":
            self.toggle_beauty()
        else:
            self.finish(name)

    # ---- 绘制 ----
    def _pixel(self, pos: QPoint) -> QColor:
        dpr = self.shot.devicePixelRatio()
        x = min(int(pos.x() * dpr), self.shot.width() - 1)
        y = min(int(pos.y() * dpr), self.shot.height() - 1)
        return self.shot.pixelColor(max(x, 0), max(y, 0))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.drawImage(QRectF(self.rect()), self.shot, QRectF(self.shot.rect()))
        dim = QColor(0, 0, 0, 110)
        hover = self.hover
        if hover:
            p.setClipRegion(QRegion(self.rect()).subtracted(QRegion(hover)))
            p.fillRect(self.rect(), dim)
            p.setClipping(False)
            p.setPen(QPen(ACCENT, 2))
            p.drawRect(hover.adjusted(1, 1, -1, -1))
            size = physical(QRectF(hover), self.shot.devicePixelRatio())
            y = hover.top() - 24 if hover.top() >= 24 else hover.top() + 4
            self._label(p, QPoint(hover.left(), y), f"{size.width()} × {size.height()}")
        elif self.sel.isEmpty():
            p.fillRect(self.rect(), dim)
        else:
            s, w, h = self.sel, self.width(), self.height()
            bottom, right = s.top() + s.height(), s.left() + s.width()
            for r in (QRect(0, 0, w, s.top()), QRect(0, bottom, w, h - bottom),
                      QRect(0, s.top(), s.left(), s.height()),
                      QRect(right, s.top(), w - right, s.height())):
                p.fillRect(r, dim)
            p.save()
            p.setClipRect(s)
            draw_shapes(p, self.shot, self.shapes + ([self.current] if self.current else []), QRectF(s))
            if not self.quick and not self.fixed:
                self.mark.draw(p, QRectF(s))
            p.restore()
            resizing = self.drag not in ("", "shape", "erase", "move")  # 拖动大小时先不画，保持跟手
            if Overlay.beauty.on and not self.quick and not self.fixed and not resizing:
                self._paint_beauty(p)
            if self.tool == "eraser" and self.cursor_pos and s.contains(self.cursor_pos):
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.setBrush(QColor(255, 255, 255, 90))
                p.setPen(QPen(QColor("#5b626d"), 1))
                p.drawEllipse(QPointF(self.cursor_pos), self.eraser_size / 2, self.eraser_size / 2)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            if self.active is not None and not self.current:
                shape = self.shapes[self.active]
                m = 4 if shape.kind in ("text", "mosaic", "number") else shape.line_width / 2 + 4
                p.setPen(QPen(ACCENT, 1, Qt.PenStyle.DashLine))
                p.drawRect(shape.outline().boundingRect().adjusted(-m, -m, m, m))
            p.setPen(QPen(ACCENT, 1))
            if Overlay.beauty.on and Overlay.beauty.radius and not self.quick and not self.fixed and not resizing:
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                r = min(Overlay.beauty.radius, min(s.width(), s.height()) / 2)
                p.drawRoundedRect(QRectF(s).adjusted(-0.5, -0.5, 0.5, 0.5), r, r)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            else:
                p.drawRect(s.adjusted(-1, -1, 0, 0))
            size = physical(self.region, self.shot.devicePixelRatio())
            y = s.top() - 24 if s.top() >= 24 else s.top() + 4
            can = not self.fixed and not self.quick
            self.size_rect = self._label(p, QPoint(s.left(), y), f"{size.width()} × {size.height()}{'  ▾' if can else ''}")
        if self.message and not self.sel.isEmpty():
            self._label(p, QPoint(self.sel.left() + 8, max(self.sel.bottom() - 30, 4)), self.message)
        if self.past_index >= 0:
            self._label(p, QPoint(12, 12), f"历史截图 {self.past_index + 1} / {len(self.past_shots)}　逗号看更早的，句号看更新的")
        if self.cursor_pos and (self.sel.isEmpty() or self.drag) and self.drag not in ("shape", "erase"):
            self._magnifier(p, self.cursor_pos)

    def _label(self, p: QPainter, at: QPoint, text: str) -> QRect:
        box = QRect(at, p.fontMetrics().size(0, text)).adjusted(0, 0, 12, 4)
        p.fillRect(box, QColor(0, 0, 0, 180))
        p.setPen(Qt.GlobalColor.white)
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
        return box

    def _magnifier(self, p: QPainter, pos: QPoint) -> None:
        dpr, side, n = self.shot.devicePixelRatio(), 120, 15
        x = pos.x() + 18 if pos.x() + 18 + side < self.width() else pos.x() - 18 - side
        y = pos.y() + 18 if pos.y() + 44 + side < self.height() else pos.y() - 44 - side
        box = QRect(x, y, side, side)
        cx, cy = int(pos.x() * dpr), int(pos.y() * dpr)
        # copy() 越界部分自动补空，屏幕边缘也不会错位
        part = self.shot.copy(cx - n // 2, cy - n // 2, n, n)
        part.setDevicePixelRatio(1)
        p.fillRect(box, Qt.GlobalColor.black)
        p.drawImage(box, part)
        cell = side // n
        p.setPen(QPen(ACCENT, 1))
        p.drawRect(box)
        p.drawRect(box.left() + cell * (n // 2), box.top() + cell * (n // 2), cell, cell)
        self._label(p, box.bottomLeft() + QPoint(0, 2), f"{self._pixel(pos).name().upper()}  C 复制")


def span(a: QPoint, b: QPoint) -> QRect:
    """两个角点围成的矩形，不受拖动方向影响。"""
    return QRect(QPoint(min(a.x(), b.x()), min(a.y(), b.y())),
                 QPoint(max(a.x(), b.x()), max(a.y(), b.y())))


def keep_ratio(fixed: QPoint, pos: QPoint, ratio: float, bounds: QRect, grip: str = "lt") -> QRect:
    """fixed 这个角不动，拖到 pos 时保持宽高比的矩形，不超出 bounds。grip 只含一个方向时由这一边决定大小。"""
    dx, dy = pos.x() - fixed.x(), pos.y() - fixed.y()
    if grip in ("l", "r"):
        dy = 0
    elif grip in ("t", "b"):
        dx = 0
    w = max(abs(dx) + 1, (abs(dy) + 1) * ratio)
    right, down = dx >= 0 and grip != "l", dy >= 0 and grip != "t"
    room_w = bounds.right() - fixed.x() + 1 if right else fixed.x() - bounds.left() + 1
    room_h = bounds.bottom() - fixed.y() + 1 if down else fixed.y() - bounds.top() + 1
    w = min(w, room_w, room_h * ratio)
    size = QSize(max(1, round(w)), max(1, round(w / ratio)))
    return QRect(QPoint(fixed.x() if right else fixed.x() - size.width() + 1,
                        fixed.y() if down else fixed.y() - size.height() + 1), size)


class CaptureSession(QObject):
    """一次截图：同时盖住所有屏幕，任一屏幕完成或取消后全部关闭。"""
    finished = Signal(str, QImage, QRect)
    closed = Signal()
    mark_changed = Signal()
    web_blocks = True  # 识别表格和网页里的区块，可以在设置里关掉

    def __init__(self, quick: str = "", parent: QObject | None = None,
                 mark: Watermark | None = None, history: History | None = None) -> None:
        super().__init__(parent)
        self.history = history
        self.overlays: list[Overlay] = []
        windows = list_windows()
        self.probe = probe() if CaptureSession.web_blocks else None
        if self.probe:
            self.probe.begin()
            self.probe.found.connect(self._blocks_found)
        with timed("抓屏"):
            shots = [(s, s.grabWindow(0).toImage()) for s in QGuiApplication.screens()]
        for screen, shot in shots:
            if shot.isNull():
                log.warning("屏幕抓取失败：%s", screen.name())
                continue
            area = screen.geometry()
            local = localize(windows, area.topLeft(), shot.devicePixelRatio(),
                             QRect(0, 0, area.width(), area.height()))
            overlay = Overlay(screen, shot, quick, mark, local, history)
            overlay.mark_changed.connect(self.mark_changed)
            overlay.finished.connect(self._finish)
            overlay.cancelled.connect(self.close)
            overlay.activated.connect(self._activate)
            if self.probe:
                overlay.ask_blocks = self.probe.ask
            if CaptureSession.web_blocks:
                overlay.find_tables()
            self.overlays.append(overlay)

    def show(self) -> None:
        for o in self.overlays:
            o.show()
            o.raise_()
            if o.geometry().contains(QCursor.pos()):
                o.track(QCursor.pos() - o.geometry().topLeft())
        if self.overlays:
            self.overlays[0].activateWindow()
            self.overlays[0].setFocus()
        else:
            self.closed.emit()

    def _blocks_found(self, browser: int, rects: list[QRect]) -> None:
        for o in self.overlays:
            o.add_blocks(browser, rects)

    def _activate(self, current: Overlay) -> None:
        for o in self.overlays:
            if o is not current:
                o._reset()
        current.activateWindow()
        current.setFocus()

    def _finish(self, action: str, image: QImage, rect: QRect) -> None:
        source = self.sender()
        if self.history is not None and isinstance(source, Overlay) and action not in ("long", "record"):
            self.history.add(source.shot, source.sel, source.shapes)
        self.close()
        self.finished.emit(action, image, rect)

    def close(self) -> None:
        overlays, self.overlays = self.overlays, []
        if self.probe:
            self.probe.found.disconnect(self._blocks_found)
            self.probe = None
        for o in overlays:
            o.close()
        if overlays:
            self.closed.emit()
