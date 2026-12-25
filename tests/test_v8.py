import numpy as np
import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, Qt, QUrl
from PySide6.QtGui import QColor, QImage, QTransform
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_ui import LEFT, NONE, drag, shot, wait

from miaosnap.annotate import Shape, compose, erase
from miaosnap.app import Controller
from miaosnap.capture import Overlay
from miaosnap.config import Config
from miaosnap.joiner import Joiner, join
from miaosnap.ocr import Block, Line
from miaosnap.pin import PinWindow
from miaosnap.translate import TranslateError
from miaosnap.worker import retranslate

pytestmark = pytest.mark.usefixtures("app")
RIGHT = Qt.MouseButton.RightButton
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def o(monkeypatch):
    monkeypatch.setattr(Overlay, "styles", {k: ("#ff0000", 4) for k in Overlay.styles})
    monkeypatch.setattr(Overlay, "eraser", 6)
    monkeypatch.setattr(Overlay, "last_form", {"spotlight": "rect", "mosaic": "rect"})
    w = Overlay(QApplication.primaryScreen(), shot(1.0, "white"))
    w.results = []
    w.finished.connect(lambda *a: w.results.append(a))
    w.show()
    drag(w, (5, 5), (700, 500))
    yield w
    w.close()


def click(w, x, y, mod=NONE):
    QTest.mouseMove(w, QPoint(x, y))
    QTest.mouseClick(w, LEFT, mod, QPoint(x, y), delay=0)


def points(s):
    return [(round(p.x()), round(p.y())) for p in s.points]


def red(w, x, y):
    c = compose(w.shot, w.sel, w.shapes).pixelColor(x - w.sel.x(), y - w.sel.y())
    return c.red() > 200 and c.green() < 90


# ---- 折线 ----
@pytest.mark.parametrize("end", ["right", "enter", "tool", "double"])
def test_polyline(o, end):
    o.set_tool("line")
    for at in ((100, 100), (200, 100), (200, 200)):
        click(o, *at)
    QTest.mouseMove(o, QPoint(400, 400))
    assert o.lining and o.shapes == []
    if end == "right":
        QTest.mouseClick(o, RIGHT, NONE, QPoint(400, 400))
    elif end == "enter":
        QTest.keyClick(o, Qt.Key.Key_Return)
    elif end == "tool":
        o.set_tool("rect")
    else:
        QTest.mouseDClick(o, LEFT, NONE, QPoint(200, 200))
    assert not o.lining and points(o.shapes[0]) == [(100, 100), (200, 100), (200, 200)]
    assert o.results == [] and o.isVisible() and not o.sel.isEmpty()
    assert red(o, 150, 100) and red(o, 200, 150) and not red(o, 300, 300)


def test_polyline_undo_escape_drag_shift(o):
    o.set_tool("line")
    click(o, 100, 100)
    click(o, 200, 100)
    o.set_width(9)
    o.undo()
    assert len(o.current.points) == 2 and o.current.width == 9
    o.undo()
    assert o.current is None and o.shapes == []
    click(o, 100, 100)
    QTest.keyClick(o, Qt.Key.Key_Escape)
    assert o.current is None and o.tool == "line"
    drag(o, (100, 300), (300, 300))  # 拖动直接画直线
    assert not o.lining and points(o.shapes[0]) == [(100, 300), (300, 300)]
    click(o, 400, 100)
    click(o, 500, 108, SHIFT)
    QTest.keyClick(o, Qt.Key.Key_Return)
    assert points(o.shapes[1]) == [(400, 100), (500, 100)]
    click(o, 600, 100)  # 只点了一下就结束，不留下东西
    QTest.keyClick(o, Qt.Key.Key_Return)
    assert len(o.shapes) == 2 and o.results == []
    click(o, 600, 200)
    click(o, 650, 200)
    o.finish("copy")  # 直接完成时，画到一半的也保留
    assert len(o.shapes) == 3 and len(o.results) == 1


@pytest.mark.parametrize("kind", ["line", "pen", "marker"])
def test_dragging_moves_every_point(o, kind):
    path = [(100, 100), (160, 40), (220, 160), (300, 60)]
    o._add_shape(Shape(kind, QColor("red"), 4, [QPointF(*p) for p in path]))
    o._select(None)
    assert o._shape_at(QPointF(200, 60)) is None  # 离线条很远的地方不算点中
    drag(o, (130, 70), (170, 120))
    assert points(o.shapes[0]) == [(x + 40, y + 50) for x, y in path]


# ---- 橡皮擦 ----
def test_erase_geometry():
    line = Shape("line", QColor("red"), 4, [QPointF(0, 50), QPointF(200, 50)])
    left, right = erase(line, QPointF(100, 0), QPointF(100, 100), 20)
    assert 85 <= left.points[-1].x() <= 88 and 112 <= right.points[0].x() <= 115
    assert erase(line, QPointF(0, 90), QPointF(200, 90), 20) is None
    assert erase(line, QPointF(-5, 50), QPointF(205, 50), 20) == []
    assert erase(Shape("mosaic", QColor(), 4, [QPointF(0, 0), QPointF(90, 90)]), QPointF(5, 5), QPointF(80, 80), 20) is None


def test_eraser_in_overlay(o):
    o.set_tool("line")
    drag(o, (100, 100), (400, 100))
    o.set_tool("mosaic")
    drag(o, (200, 60), (240, 140))
    o.set_tool("eraser")
    assert o.forms.slider.isVisible() and not o.options.isVisible() and o.eraser_size == 24
    drag(o, (300, 60), (300, 140))
    assert [s.kind for s in o.shapes] == ["line", "line", "mosaic"]
    assert red(o, 150, 100) and red(o, 380, 100) and not red(o, 300, 100)
    drag(o, (190, 70), (250, 130))  # 擦过马赛克，马赛克还在
    assert any(s.kind == "mosaic" for s in o.shapes)
    o.grab()
    o.undo()
    o.undo()  # 每擦一次算一步
    assert len(o.shapes) == 2 and red(o, 300, 100)
    click(o, 220, 125)  # 单击删除其他图形
    assert [s.kind for s in o.shapes] == ["line"]
    o.undo()
    assert len(o.shapes) == 2
    before = len(o.past)
    drag(o, (500, 300), (600, 400))  # 什么都没擦到，不产生撤销步骤
    assert len(o.past) == before
    o.forms.slider.setValue(10)
    assert Overlay.eraser == 10
    o.set_tool("rect")
    assert o.pen_width == 4
    o.set_tool("eraser")
    assert o.pen_width == 10


# ---- 拼接 ----
def solid(w, h, color, dpr=1.0):
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(QColor(color))
    img.setDevicePixelRatio(dpr)
    return img


def test_join():
    a, b = np.zeros((40, 100, 3), np.uint8), np.full((30, 50, 3), 90, np.uint8)
    v = join([a, b], False, False, 10)
    assert v.shape == (80, 100, 3) and (v[:40] == 0).all() and (v[40:50] == 255).all()
    assert (v[50:, :50] == 90).all() and (v[50:, 50:] == 255).all()
    assert join([a, b], False, True, 0).shape == (100, 100, 3)
    h = join([a, b], True, True, 0)
    assert h.shape == (40, 167, 3) and (h[:, 100:] == 90).all()
    with pytest.raises(ValueError):
        join([np.zeros((20000, 4000, 3), np.uint8)] * 2, False, False, 0)


def test_joiner_window(tmp_path):
    w = Joiner([solid(100, 40, "red"), solid(60, 30, "blue", 1.5)])
    w.show()
    got = []
    w.finished.connect(lambda *a: got.append(a))
    assert w.result.shape == (70, 100, 3) and w.dpr == 1.5
    w.list.model().moveRow(w.list.rootIndex(), 0, w.list.rootIndex(), 2)  # 拖动排序
    assert tuple(w.result[0, 0]) == (255, 0, 0)
    w.way.group.button(1).click()
    assert w.result.shape == (40, 160, 3)
    clear = solid(20, 20, "transparent")
    clear.save(str(tmp_path / "图片.png"))
    (tmp_path / "坏的.png").write_text("x")
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(tmp_path / n)) for n in ("图片.png", "坏的.png")])
    QApplication.clipboard().setMimeData(data)
    w.paste()
    assert w.list.count() == 3 and "1 个文件" in w.status.text() and (w.result[:20, 160:] == 255).all()
    w.grab()
    w.list.item(2).setSelected(True)
    QTest.keyClick(w, Qt.Key.Key_Delete)
    assert w.list.count() == 2
    w.finish("save")
    assert w.isVisible() and got[0][1].width() == 160
    w.list.selectAll()
    w.remove()
    assert w.result is None and not w.outputs[0].isEnabled()
    w.grab()
    w.close()


def test_controller_join(isolated_home):
    c = Controller(Config(watermark_on=True, watermark_text="水印"))
    try:
        for i, color in enumerate(("red", "blue")):
            c.add_pin(solid(100, 50, color), QPoint(10 + i * 120, 10))
        c.pins[0].join_requested.emit()
        first = c.joiner
        c.open_joiner()
        assert c.joiner is first
        first.finish("pin")
        assert c.joiner is None and len(c.pins) == 3 and c.pins[2].image.height() == 100
        assert c.pins[2].image.pixelColor(50, 25) == QColor("red")  # 没有重复加水印
        c.close_pins()
    finally:
        c.tray.hide()


# ---- 修改原文 ----
class Fake:
    fail = False

    def __init__(self):
        self.calls = []

    def translate(self, texts, target):
        self.calls.append((list(texts), target))
        if self.fail:
            raise TranslateError("接口超时")
        return [f"译{len(t)}" for t in texts]


def blocks():
    return [Block([Line("Hello world", 10, 10, 150, 30)], "你好"),
            Block([Line("Good mornimg", 10, 60, 150, 80)], "好莫宁"), Block([Line("123", 10, 110, 60, 130)])]


def test_retranslate_keeps_direction():
    b, t = blocks(), Fake()
    b[1].edited = "Good morning"
    assert retranslate(b, [1], t, "auto") == ["译12"] and t.calls == [(["Good morning"], "zh")]
    assert b[1].translation == "好莫宁" and retranslate(b, [2], t, "auto") == [""]


@pytest.fixture
def ctl(isolated_home):
    c = Controller(Config())
    c.translator = Fake()
    pin = c.add_pin(solid(300, 150, "white"), QPoint(20, 20))
    b = blocks()
    pin.set_translation(b, solid(300, 150, "white"))
    pin.set_side(True)
    yield c, pin
    c.close_pins()
    c.tray.hide()


def test_edit_and_retranslate(ctl):
    c, pin = ctl
    assert pin.panel.edit_btn.isVisible()
    pin.panel.edit_btn.click()
    w = c.source_editors[pin]
    c.edit_source(pin)
    assert len(c.source_editors) == 1
    w.table.item(1, 0).setText("Good\nmorning")
    assert pin.blocks[1].text == "Good morning" and w.dirty == {1} and "1 段" in w.go.text()
    w.grab()
    w.start()
    w.start()  # 连点只翻译一次
    wait(lambda: not w.busy)
    assert c.translator.calls == [(["Good morning"], "zh")]
    assert pin.blocks[1].translation == "译12" and w.table.item(1, 1).text() == "译12" and not w.dirty
    assert "译12" in pin.panel.toPlainText() and pin.blocks[0].translation == "你好"
    w.table.item(0, 1).setText("您好，世界")  # 直接改译文
    assert "您好，世界" in pin.panel.toPlainText() and len(c.translator.calls) == 1
    c.translator.fail = True
    w.table.item(1, 0).setText("Good night")
    w.start()
    wait(lambda: not w.busy)
    assert "超时" in w.status.text() and w.dirty == {1} and pin.blocks[1].translation == "译12"
    pin.close()
    assert c.source_editors == {}


def test_typing_in_cell_commits(ctl):
    c, pin = ctl
    c.edit_source(pin)
    w = c.source_editors[pin]
    w.table.editItem(w.table.item(1, 0))
    w.cells.editor.setPlainText("Good evening")
    w.start()  # 编辑框还开着，也要先保存再翻译
    wait(lambda: not w.busy)
    assert c.translator.calls == [(["Good evening"], "zh")]
    w.table.editItem(w.table.item(0, 0))
    edit = w.cells.editor
    edit.setPlainText("Hi")
    QTest.keyClick(edit, Qt.Key.Key_Return)
    assert pin.blocks[0].text == "Hi" and w.isVisible()
    pin.replace_image(solid(300, 150, "white"))  # 标注后文字作废
    c.edit_source(pin)
    assert c.source_editors == {}


def test_rendering_follows_rotation(ctl):
    c, pin = ctl
    pin.set_side(False)
    for b in pin.blocks:
        b.translation = ""
    pin.blocks[0].translation = "你好"
    pin.refresh_blocks(show=True)
    straight = pin.translated.copy()
    assert straight != pin.image.convertToFormat(straight.format())
    pin.transform(QTransform().rotate(90))
    pin.transform(QTransform().scale(-1, 1))
    pin.refresh_blocks()
    want = straight.transformed(QTransform().rotate(90)).transformed(QTransform().scale(-1, 1))
    assert (pin.translated.width(), pin.translated.height()) == (150, 300)
    assert pin.translated.convertToFormat(want.format()) == want
    pin.blocks[0].translation = ""
    pin.refresh_blocks()
    assert pin.translated is None and not pin.show_translation


def test_not_editable_without_positions():
    p = PinWindow(solid(100, 100, "white"), QPoint(0, 0))
    p.set_codes(["https://example.com"])
    assert not p.editable and "修改原文和译文…" not in [a.text() for a in p.build_menu().actions()]
    p.close()
    assert QRect is not None


@pytest.mark.parametrize("where", ["pin", "panel"])
@pytest.mark.parametrize("label", ["关闭", "复制图片", "缩略图"])
def test_context_menu_does_not_crash(label, where, tmp_path):
    """以前在贴图上右键点“关闭”会让整个程序崩溃，只在真实事件循环里才出现。"""
    import os
    import subprocess
    import sys
    from pathlib import Path
    here = Path(__file__).parent
    run = subprocess.run([sys.executable, str(here / "menu_close.py"), label, where], cwd=here.parent, timeout=30,
                         capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONPATH": str(here.parent), "PYTHONIOENCODING": "utf-8",
                              "MIAOSNAP_HOME": str(tmp_path)})
    assert run.returncode == 0 and "alive" in run.stdout, run.stderr[-600:]


def test_closed_pins_are_released():
    """为了防止崩溃而保留的引用，在销毁后要放掉，不能一直占内存。"""
    from PySide6.QtCore import QEvent
    from miaosnap import pin as module
    for _ in range(3):
        p = PinWindow(solid(100, 100, "white"), QPoint(0, 0))
        p.show()
        p.set_text(blocks())
        QTest.keyClick(p.panel, Qt.Key.Key_Escape)  # 在文字面板里按 Esc 关闭
        assert not p.isVisible() and p.panel is None
    del p
    for _ in range(3):
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()
    assert module._closing == set()


def test_menu_shows_keys_and_icons(isolated_home):
    p = PinWindow(solid(300, 150, "white"), QPoint(0, 0))
    p.set_translation(blocks(), solid(300, 150, "white"))
    m = p.build_menu()
    keys = {a.text(): a.data()[0] for a in m.actions() if a.data()}
    assert keys["关闭"] == "Esc" and keys["缩略图"] == "R" and keys["缩放"] == "100%"
    assert all(not a.icon().isNull() for a in m.actions() if not a.isSeparator())
    turn = next(a.menu() for a in m.actions() if a.text() == "旋转和翻转")
    assert [a.data()[0] for a in turn.actions()] == ["1", "2", "3", "4"]
    m.popup(QPoint(0, 0))
    for a in m.actions():  # 文字和快捷键不能重叠，点击范围要占满整行
        if not a.isSeparator():
            need = m.fontMetrics().horizontalAdvance(a.text() + (a.data() or ("",))[0]) + 58
            box = m.actionGeometry(a)
            assert box.width() >= need and m.width() - box.width() <= 16 and box.height() >= 30, a.text()
    m.setActiveAction(m.actions()[0])
    m.grab()
    m.close()
    c = Controller(Config(hotkey_capture="F6"))
    c.tray.hide()
    assert c.menu.actions()[0].data()[0] == "F6"
    c.cfg.hotkey_capture = "F7"
    c.bind_hotkeys()  # 改了设置后跟着变
    assert c.menu.actions()[0].data()[0] == "F7"
    p.close()
