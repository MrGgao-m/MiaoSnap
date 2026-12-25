import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_ui import LEFT, NONE, drag, shot

from miaosnap.annotate import Shape, compose, place_lens
from miaosnap.app import Controller
from miaosnap.capture import ACTIONS, EXTRAS, TOOLS, Overlay, arrange
from miaosnap.config import Config
from miaosnap.pin import PinWindow
from miaosnap.settings import SettingsDialog

pytestmark = pytest.mark.usefixtures("app")
SHIFT = Qt.KeyboardModifier.ShiftModifier
AREA = QRect(0, 0, 600, 400)


def dotted(dpr=1.0):
    """白底，(100,100) 处有一个 20×20 的红块。"""
    img = QImage(round(600 * dpr), round(400 * dpr), QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    img.setDevicePixelRatio(dpr)
    p = QPainter(img)
    p.fillRect(QRectF(100, 100, 20, 20), QColor("red"))
    p.end()
    return img


def lens(width=4):
    s = Shape("magnify", QColor("blue"), width, [QPointF(90, 90), QPointF(130, 130)])
    return place_lens(s, QRectF(AREA))


def near(c, name):
    d = QColor(name)
    return max(abs(c.red() - d.red()), abs(c.green() - d.green()), abs(c.blue() - d.blue())) < 12


@pytest.mark.parametrize("dpr", [1.0, 1.5])
def test_lens_shows_enlarged_content(dpr):
    s = lens()
    assert s.factor == 2 and s.lens.size() == s.box.size() * 2 and not s.lens.intersects(s.box)
    out = compose(dotted(dpr), AREA, [s])
    at = lambda q: out.pixelColor(round(q.x() * dpr), round(q.y() * dpr))
    c = s.lens.center()
    # 红块在放大图里占 40×40
    assert near(at(c + QPointF(17, 17)), "red") and near(at(c + QPointF(25, 0)), "white")


def test_lens_never_reveals_mosaic():
    mosaic = Shape("mosaic", QColor(), 4, [QPointF(80, 80), QPointF(140, 140)], coarse=True)
    for shapes in ([mosaic, lens()], [lens(), mosaic]):
        out = compose(dotted(), AREA, shapes)
        box = lens().lens.toRect().adjusted(4, 4, -4, -4)
        assert not any(near(out.pixelColor(x, y), "red") for x in range(box.left(), box.right(), 3)
                       for y in range(box.top(), box.bottom(), 3))
    s = lens()  # 直接在放大图上打码也要遮住
    out = compose(dotted(), AREA, [s, Shape("mosaic", QColor(), 4, [s.lens.topLeft(), s.lens.bottomRight()],
                                            coarse=True)])
    assert not near(out.pixelColor(s.lens.center().toPoint()), "red")


def test_lens_is_bright_under_spotlight():
    s = lens()
    out = compose(dotted(), AREA, [s, Shape("spotlight", QColor(), 4, [QPointF(300, 300), QPointF(350, 350)])])
    assert near(out.pixelColor((s.lens.center() + QPointF(25, 0)).toPoint()), "white")
    assert out.pixelColor(500, 50).lightness() < 150


@pytest.mark.parametrize("a,b", [((0, 0), (60, 60)), ((540, 340), (600, 400)), ((0, 0), (600, 400)), ((5, 5), (590, 30))])
def test_lens_stays_inside(a, b):
    s = place_lens(Shape("magnify", QColor(), 12, [QPointF(*a), QPointF(*b)]), QRectF(AREA))
    assert QRectF(AREA).adjusted(0, 0, 152, 102).contains(s.lens) and s.width >= 1


def test_lens_in_overlay(monkeypatch):
    monkeypatch.setattr(Overlay, "styles", {k: ("#e5343d", 4) for k in Overlay.styles})
    o = Overlay(QApplication.primaryScreen(), shot(1.0))
    o.show()
    try:
        drag(o, (5, 5), (700, 500))
        o.set_tool("magnify")
        drag(o, (100, 100), (150, 140))
        s = o.shapes[0]
        assert len(s.points) == 3 and o.options.isVisible()
        o.set_tool("magnify")  # 取消工具后拖动
        c = s.lens.center().toPoint()
        drag(o, (c.x(), c.y()), (c.x() + 60, c.y() + 80))
        moved = o.shapes[0]
        assert moved.box == s.box and moved.points[2] != s.points[2]  # 只挪放大图
        o.undo()
        assert o.shapes[0].points == s.points
        o.grab()
    finally:
        o.close()


def test_arrange():
    items = [("a", "A"), ("b", "B"), ("c", "C")]
    assert arrange(items, "") == [("a", "A", True), ("b", "B", True), ("c", "C", True)]
    assert arrange(items, "c,-a,没有的") == [("c", "C", True), ("a", "A", False), ("b", "B", True)]


@pytest.fixture
def tucked(monkeypatch):
    monkeypatch.setattr(Overlay, "layout_marks", "text,-ellipse,-redact,-watermark")
    monkeypatch.setattr(Overlay, "layout_actions", "copy,-qr")
    o = Overlay(QApplication.primaryScreen(), shot(1.0))
    o.show()
    drag(o, (5, 5), (700, 400))
    yield o
    o.close()


def test_more_menu(tucked):
    o, bar = tucked, tucked.bar
    assert bar.tucked == {"ellipse", "redact", "watermark", "qr"} and bar.more.isVisible()
    assert bar.tools["text"].x() < bar.tools["rect"].x() and not bar.extra.isVisible()
    bar.more.click()
    assert bar.extra.isVisible() and bar.tools["ellipse"].isVisible() and bar.more.isChecked()
    bar.tools["ellipse"].click()
    assert o.tool == "ellipse" and not bar.extra.isVisible() and bar.more.isChecked()
    assert o.options.isVisible()  # 选项条跟着“更多”按钮
    drag(o, (100, 100), (200, 200))
    assert o.shapes[0].kind == "ellipse"
    bar.more.click()
    QTest.keyClick(o, Qt.Key.Key_Escape)
    assert not bar.extra.isVisible() and o.isVisible()


def test_default_toolbar_has_no_more_button():
    o = Overlay(QApplication.primaryScreen(), shot(1.0))
    o.show()
    drag(o, (5, 5), (700, 400))
    assert o.bar.isVisible() and not o.bar.more.isVisible()
    o.close()


def test_toolbar_settings(isolated_home, monkeypatch):
    for name in ("layout_marks", "layout_actions", "save_redact", "redact_off", "redact_words", "ocr"):
        monkeypatch.setattr(Overlay, name, getattr(Overlay, name))
    d = SettingsDialog(Config())
    assert d.result_config().toolbar_marks == "" and d.layouts["toolbar_marks"].count() == len(TOOLS + EXTRAS)
    box = d.layouts["toolbar_actions"]
    first = box.item(0).data(Qt.ItemDataRole.UserRole)
    box.item(0).setCheckState(Qt.CheckState.Unchecked)
    box.insertItem(box.count() - 1, box.takeItem(0))
    cfg = d.result_config()
    assert "-" + first in cfg.toolbar_actions.split(",") and cfg.toolbar_marks == ""
    cfg.save()
    again = SettingsDialog(Config.load())
    assert again.result_config().toolbar_actions == cfg.toolbar_actions
    again._fill_layout("toolbar_actions", arrange(ACTIONS, ""))
    assert again.result_config().toolbar_actions == ""
    c = Controller(cfg)
    c.tray.hide()
    assert Overlay.layout_actions == cfg.toolbar_actions


@pytest.fixture
def pin():
    p = PinWindow(dotted(), QPoint(100, 80))
    p.show()
    yield p
    try:
        p.set_locked(False)
        p.close()
    except RuntimeError:
        pass


def test_lock(pin):
    QTest.keyClick(pin, Qt.Key.Key_L)
    where, size = pin.pos(), pin.size()
    drag(pin, (200, 200), (260, 240))
    drag(pin, (pin.width() - 2, 200), (pin.width() + 60, 200))
    pin.zoom(1.5, QPoint(10, 10))
    QTest.keyClick(pin, Qt.Key.Key_Escape)
    QTest.mouseDClick(pin, LEFT, NONE, QPoint(200, 200))
    assert pin.isVisible() and pin.pos() == where and pin.size() == size and "锁定" in pin._hint
    pin.grab()
    names = [a.text() for a in pin.build_menu().actions()]
    assert "解锁" in names and any(n.startswith("关闭") for n in names)
    QTest.keyClick(pin, Qt.Key.Key_L)
    pin.zoom(1.5, QPoint(10, 10))
    assert pin.size() != size


def test_thumb(pin):
    where, size = pin.pos(), pin.size()
    QTest.mouseDClick(pin, LEFT, SHIFT, QPoint(200, 200))
    assert max(pin.width(), pin.height()) == 110 and pin.scale == 1.0
    small = pin.size()
    pin.zoom(2, QPoint(5, 5))
    assert pin.size() == small
    assert pin.grab().toImage().pixelColor(5, 5) == QColor("white")
    pin.move(pin.pos() + QPoint(30, 20))
    QTest.mouseDClick(pin, LEFT, NONE, QPoint(20, 20))
    assert pin.size() == size and pin.pos() == where + QPoint(30, 20)
    QTest.keyClick(pin, Qt.Key.Key_R)
    assert pin.size() == small
    assert pin.state()["image"].width() == 600 and pin.size() == size


def test_thumb_of_long_image():
    img = QImage(300, 9000, QImage.Format.Format_RGB32)
    img.fill(QColor("green"))
    p = PinWindow(img, QPoint(0, 0))
    p.show()
    p.set_thumb(True)
    assert p.width() >= 48 and p.height() == 110
    p.grab()
    p.close()


def test_close_all_keeps_locked(isolated_home):
    c = Controller(Config())
    try:
        c.on_captured("pin", shot().copy(0, 0, 100, 100), QRect(5, 5, 100, 100))
        c.on_captured("pin", shot().copy(0, 0, 100, 100), QRect(150, 5, 100, 100))
        c.pins[0].set_locked(True)
        keep = c.pins[0]
        c.close_pins()
        QApplication.processEvents()
        assert c.pins == [keep]
        keep.set_locked(False)
        c.close_pins()
        assert c.pins == []
    finally:
        c.tray.hide()


def test_lens_baked_on_shrunken_pin():
    from miaosnap.annotate import bake
    shown = QRectF(50, 40, 300, 200)  # 原图 600×400，显示为一半
    s = place_lens(Shape("magnify", QColor("blue"), 4, [QPointF(95, 85), QPointF(115, 105)]), shown)
    out = bake(dotted(), shown, [s])
    c = (s.lens.center() - shown.topLeft()) * 2
    assert out.width() == 600 and near(out.pixelColor((c + QPointF(17, 17)).toPoint()), "red")


def test_round_lens(monkeypatch):
    from dataclasses import replace
    s = replace(lens(), form="ellipse")
    out = compose(dotted(), AREA, [s])
    c = s.lens.center()
    assert near(out.pixelColor((c + QPointF(10, 10)).toPoint()), "red")
    square = compose(dotted(), AREA, [lens(), Shape("spotlight", QColor(), 4, [QPointF(300, 300), QPointF(350, 350)])])
    round_ = compose(dotted(), AREA, [s, Shape("spotlight", QColor(), 4, [QPointF(300, 300), QPointF(350, 350)])])
    corner = (s.lens.topLeft() + QPointF(5, 5)).toPoint()  # 圆形的角落不属于放大图
    assert near(square.pixelColor(corner), "white") and round_.pixelColor(corner).lightness() < 150
    assert not s.hit(QPointF(corner)) and s.hit(c)
    mosaic = Shape("mosaic", QColor(), 4, [QPointF(80, 80), QPointF(140, 140)], coarse=True)
    hidden = compose(dotted(), AREA, [s, mosaic])
    assert not near(hidden.pixelColor((c + QPointF(10, 10)).toPoint()), "red")

    monkeypatch.setattr(Overlay, "styles", {k: ("#e5343d", 4) for k in Overlay.styles})
    monkeypatch.setattr(Overlay, "last_form", {"spotlight": "rect", "mosaic": "rect", "magnify": "rect"})
    o = Overlay(QApplication.primaryScreen(), shot(1.0))
    o.show()
    try:
        drag(o, (5, 5), (700, 500))
        o.set_tool("magnify")
        assert o.forms.isVisible() and o.options.isVisible()
        assert not o.forms.geometry().intersects(o.options.geometry())
        assert o.rect().contains(o.forms.geometry()) and o.rect().contains(o.options.geometry())
        o.forms.buttons["ellipse"].click()
        QTest.mousePress(o, LEFT, NONE, QPoint(100, 100))
        QTest.mouseMove(o, QPoint(160, 130))
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QMouseEvent
        QApplication.sendEvent(o, QMouseEvent(QEvent.Type.MouseMove, QPointF(160, 130), QPointF(160, 130),
                                              Qt.MouseButton.NoButton, LEFT, SHIFT))
        QTest.mouseRelease(o, LEFT, NONE, QPoint(160, 130))
        made = o.shapes[0]
        assert made.form == "ellipse" and made.box.width() == made.box.height() == 60
        o.forms.buttons["rect"].click()  # 画完仍可换形状，放大图位置不变
        assert o.shapes[0].form == "rect" and o.shapes[0].points == made.points
        o.undo()
        assert o.shapes[0].form == "ellipse"
        o.grab()
    finally:
        o.close()
