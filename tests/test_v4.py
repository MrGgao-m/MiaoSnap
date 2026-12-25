import cv2
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_ui import LEFT, NONE, drag, shot, wait

from miaosnap.annotate import Shape, compose, next_number
from miaosnap.app import Controller
from miaosnap.barcode import decode
from miaosnap.capture import Overlay
from miaosnap.config import Config
from miaosnap.history import History
from miaosnap.ocr import Block, Line
from miaosnap.pin import PinWindow
from miaosnap.recorder import from_bgr
from miaosnap.render import to_bgr

pytestmark = pytest.mark.usefixtures("app")
CTRL, SHIFT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def overlay(monkeypatch):
    monkeypatch.setattr(Overlay, "styles", dict(Overlay.styles))
    o = Overlay(QApplication.primaryScreen(), shot(1.0, "white"))
    o.results = []
    o.finished.connect(lambda *a: o.results.append(a))
    o.show()
    drag(o, (50, 50), (600, 450))
    yield o
    o.close()


def test_numbers(overlay):
    overlay.set_tool("number")
    for x in (100, 200, 300):
        QTest.mouseClick(overlay, LEFT, NONE, QPoint(x, 100))
    assert [s.text for s in overlay.shapes] == ["1", "2", "3"]
    drag(overlay, (200, 100), (220, 180))  # 按住已有序号是拖动，不会新增
    assert len(overlay.shapes) == 3 and overlay.shapes[1].points[0] == QPointF(220, 180)
    overlay.undo()
    overlay.undo()
    assert next_number(overlay.shapes) == "3"
    QTest.mouseClick(overlay, LEFT, NONE, QPoint(700, 100))  # 选区外不放
    assert len(overlay.shapes) == 2
    overlay.finish("copy")
    assert overlay.results[0][1].pixelColor(50 - 9, 50).name() == "#e5343d"


def test_marker_keeps_text_and_does_not_darken_overlap():
    base = shot(1.0, "white")
    for x in range(100, 200):
        base.setPixelColor(x, 100, QColor("black"))
    m = Shape("marker", QColor("#ffff00"), 6, [QPointF(100, 100), QPointF(200, 100), QPointF(100, 100)])
    out = compose(base, QRect(50, 50, 200, 100), [m])
    assert out.pixelColor(100, 50).name() == "#000000" and out.pixelColor(100, 55).name() == "#ffff00"


def test_marker_shift_is_straight(overlay):
    from PySide6.QtGui import QMouseEvent
    overlay.set_tool("marker")
    assert overlay.color.name() == "#f7c325"
    QTest.mousePress(overlay, LEFT, SHIFT, QPoint(100, 100))
    for x, y in ((150, 130), (250, 90)):
        p = QPointF(x, y)
        QApplication.sendEvent(overlay, QMouseEvent(QMouseEvent.Type.MouseMove, p, p, LEFT, LEFT, SHIFT))
    QTest.mouseRelease(overlay, LEFT, SHIFT, QPoint(250, 90))
    assert overlay.shapes[0].points == [QPointF(100, 100), QPointF(250, 100)]


def test_spotlight_layers():
    base = shot(1.0, "white")
    shapes = [Shape("rect", QColor("#ff0000"), 4, [QPointF(200, 60), QPointF(240, 90)]),
              Shape("spotlight", QColor("red"), 4, [QPointF(60, 60), QPointF(120, 120)]),
              Shape("spotlight", QColor("red"), 4, [QPointF(100, 100), QPointF(160, 160)])]
    out = compose(base, QRect(50, 50, 250, 150), shapes)
    assert out.pixelColor(30, 30).name() == out.pixelColor(60, 60).name() == out.pixelColor(100, 100).name() == "#ffffff"
    assert out.pixelColor(240, 140).lightness() < 140  # 其余变暗
    assert out.pixelColor(150, 25).name() == "#ff0000"  # 其他标注不变暗


def test_clear_all_and_undo(overlay):
    overlay.set_tool("rect")
    drag(overlay, (100, 100), (200, 200))
    drag(overlay, (300, 100), (400, 200))
    QTest.keyClick(overlay, Qt.Key.Key_Z, CTRL | SHIFT)
    assert overlay.shapes == []
    QTest.keyClick(overlay, Qt.Key.Key_Z, CTRL)
    assert len(overlay.shapes) == 2


def test_history_restores_shot_selection_and_shapes():
    h = History()
    screen = QApplication.primaryScreen()
    rect = Shape("rect", QColor("red"), 4, [QPointF(10, 10), QPointF(50, 50)])
    h.add(shot(1.0, "#112233"), QRect(10, 10, 100, 80), [rect])
    h.add(shot(1.0, "#445566"), QRect(20, 20, 60, 60), [])
    h.add(QImage(10, 10, QImage.Format.Format_RGB32), QRect(0, 0, 5, 5), [])  # 尺寸不同，不出现
    wait(lambda: all(e.image is None for e in h.entries))
    o = Overlay(screen, shot(), history=h)
    o.show()
    QTest.keyClick(o, Qt.Key.Key_Period)
    assert o.past_index == -1
    QTest.keyClick(o, Qt.Key.Key_Comma)
    assert o.sel == QRect(20, 20, 60, 60) and o.shot.pixelColor(5, 5).name() == "#445566" and o.bar.isVisible()
    QTest.keyClick(o, Qt.Key.Key_Comma)
    QTest.keyClick(o, Qt.Key.Key_Comma)  # 到头不再动
    assert o.sel == QRect(10, 10, 100, 80) and len(o.shapes) == 1 and o.shot.pixelColor(5, 5).name() == "#112233"
    o.grab()
    o.clear_shapes()
    assert len(h.entries[2].shapes) == 1  # 修改不影响历史
    QTest.keyClick(o, Qt.Key.Key_Period)
    QTest.keyClick(o, Qt.Key.Key_Period)
    assert o.sel.isEmpty() and o.shot is o.live
    QTest.keyClick(o, Qt.Key.Key_R)
    assert o.sel == QRect(20, 20, 60, 60)
    o.close()
    for _ in range(30):
        h.add(shot(), QRect(0, 0, 9, 9), [])
    assert len(h.entries) == 20


def test_session_records_history(isolated_home):
    c = Controller(Config())
    try:
        c.capture()
        o = c.session.overlays[0]
        drag(o, (10, 10), (200, 150))
        o.finish("copy")
        assert len(c.history.entries) == 1 and c.history.entries[0].sel == QRect(QPoint(10, 10), QPoint(200, 150))
        c.capture()
        QTest.keyClick(c.session.overlays[0], Qt.Key.Key_Comma)
        assert c.session.overlays[0].sel.width() == 191
        c.session.close()
        c.clear_history()
        assert c.history.entries == []
    finally:
        c.tray.hide()


def test_quick_save_and_auto_save(isolated_home, tmp_path):
    folder = tmp_path / "图 片"
    c = Controller(Config(quick_dir=str(folder)))
    try:
        c.capture()
        o = c.session.overlays[0]
        drag(o, (10, 10), (200, 150))
        QTest.keyClick(o, Qt.Key.Key_S, CTRL | SHIFT)
        wait(lambda: folder.exists() and len(list(folder.glob("*.png"))) == 1)
        c.on_captured("copy", shot(), QRect())
        QTest.qWait(100)
        assert len(list(folder.iterdir())) == 1  # 自动保存默认关闭
        c.cfg.auto_save = True
        c.on_captured("copy", shot(), QRect())
        c.on_captured("copy", shot(), QRect())
        wait(lambda: len(list(folder.iterdir())) == 3)
        blocker = tmp_path / "file"
        blocker.write_text("x")
        c.cfg.quick_dir = str(blocker / "sub")
        messages = []
        c.notify = messages.append
        c.quick_save(shot())
        wait(lambda: messages)
        assert "保存失败" in messages[0]
    finally:
        c.tray.hide()


def test_restore_closed_pins(isolated_home):
    c = Controller(Config())
    try:
        img = shot().copy(0, 0, 200, 100)
        pin = c.add_pin(img, QPoint(40, 60))
        pin.zoom(2, QPoint(0, 0))
        other = QImage(img)
        pin.set_translation([Block([Line("a", 0, 0, 1, 1)], "甲")], other)
        c.add_pin(img, QPoint(1, 1))
        c.close_pins()
        assert len(c.closed_pins) == 2 and c.pins == []
        c.restore_closed()
        c.restore_closed()
        first = c.pins[1]
        assert first.pos() == QPoint(40, 60) and first.width() == 400 and first.shown is other
        messages = []
        c.notify = messages.append
        c.restore_closed()
        assert messages and len(c.pins) == 2
        c.close_pins()
    finally:
        c.tray.hide()


def test_rotate_and_flip():
    img = QImage(100, 40, QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    img.setPixelColor(0, 0, QColor("red"))
    img.setDevicePixelRatio(2)
    pin = PinWindow(img, QPoint(100, 100))
    center = pin.geometry().center()
    QTest.keyClick(pin, Qt.Key.Key_2)
    assert (pin.image.width(), pin.image.height()) == (40, 100) and pin.image.devicePixelRatio() == 2
    assert pin.image.pixelColor(39, 0).name() == "#ff0000" and pin.size().height() == 50
    assert (pin.geometry().center() - center).manhattanLength() <= 2
    QTest.keyClick(pin, Qt.Key.Key_1)
    assert pin.image.pixelColor(0, 0).name() == "#ff0000"
    QTest.keyClick(pin, Qt.Key.Key_3)
    assert pin.image.pixelColor(99, 0).name() == "#ff0000"
    QTest.keyClick(pin, Qt.Key.Key_4)
    assert pin.image.pixelColor(99, 39).name() == "#ff0000"
    pin.close()


@pytest.mark.parametrize("scale", [0.5, 1.0, 1.5])
def test_annotate_pin_at_current_size(isolated_home, scale):
    c = Controller(Config())
    try:
        img = QImage(400, 200, QImage.Format.Format_RGB32)
        img.fill(QColor("#445566"))
        img.setPixelColor(399, 199, QColor("#00ff00"))
        pin = c.add_pin(img, QPoint(30, 40))
        pin.zoom(scale, QPoint(0, 0))
        size, where = pin.size(), pin.pos()
        c.annotate_pin(pin)
        o = c.annotator
        assert o.sel == QRect(where, size)  # 和贴图现在的位置、大小完全一样
        assert o.bar.isVisible() and not o.bar.mark.isVisible()
        c.capture()
        assert c.session is None  # 标注时不会再开截图
        drag(o, (o.sel.center().x(), o.sel.center().y()), (300, 300))
        QTest.keyClick(o, Qt.Key.Key_Right)
        QTest.keyClick(o, Qt.Key.Key_Comma)
        assert o.sel == QRect(where, size)  # 选区固定
        o.set_tool("rect")
        corner = o.sel.topLeft()
        drag(o, (corner.x() + 20, corner.y() + 20), (corner.x() + 80, corner.y() + 60))
        QTest.keyClick(o, Qt.Key.Key_Return)
        assert c.annotator is None and pin.size() == size and pin.pos() == where
        assert pin.image.size() == img.size()  # 原图清晰度不变
        assert pin.image.pixelColor(round(20 / scale), round(40 / scale)).name() == "#e5343d"
        assert pin.image.pixelColor(round(50 / scale), round(40 / scale)).name() == "#445566"
        assert pin.image.pixelColor(399, 199).name() == "#00ff00"
        c.annotate_pin(pin)
        QTest.keyClick(c.annotator, Qt.Key.Key_Escape)
        assert c.annotator is None and pin.size() == size
        c.close_pins()
    finally:
        c.tray.hide()


def test_annotate_pin_larger_than_screen(isolated_home):
    c = Controller(Config())
    try:
        img = QImage(5000, 1000, QImage.Format.Format_RGB32)
        img.fill(QColor("#445566"))
        pin = c.add_pin(img, QPoint(0, 0))
        c.annotate_pin(pin)
        o = c.annotator
        assert o.sel.width() == QApplication.primaryScreen().size().width()
        k = 5000 / o.sel.width()
        o.set_tool("mosaic")
        drag(o, (o.sel.x() + 10, o.sel.y() + 10), (o.sel.x() + 100, o.sel.y() + 60))
        o.set_tool("rect")
        drag(o, (o.sel.x() + 200, o.sel.y() + 20), (o.sel.x() + 300, o.sel.y() + 80))
        QTest.keyClick(o, Qt.Key.Key_Return)
        assert pin.image.size() == img.size()
        assert pin.image.pixelColor(round(200 * k), round(50 * k)).name() == "#e5343d"
        c.close_pins()
    finally:
        c.tray.hide()


def test_mosaic_hides_original_when_annotating_small():
    """缩小后打的码，画回原图也必须遮住原图的细节。"""
    from miaosnap.annotate import bake
    img = QImage(400, 200, QImage.Format.Format_RGB32)
    for y in range(200):
        for x in range(400):
            img.setPixelColor(x, y, QColor("white" if x // 2 % 2 else "black"))
    out = bake(img, QRectF(30, 40, 100, 50), [Shape("mosaic", QColor(), 4, [QPointF(40, 50), QPointF(90, 80)])])
    row = {out.pixelColor(x, 100).lightness() for x in range(48, 232)}
    assert max(row) - min(row) < 40  # 条纹已经看不出来
    assert out.pixelColor(20, 100) == img.pixelColor(20, 100)


def qr(text, scale=5):
    code = cv2.QRCodeEncoder.create().encode(text)
    code = cv2.resize(code, None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(code, cv2.COLOR_GRAY2BGR)


def test_decode_codes():
    a, b = qr("https://example.com/a?x=1"), qr("hello")
    page = np.full((400, 800, 3), 255, np.uint8)
    page[40:40 + a.shape[0], 40:40 + a.shape[1]] = a
    page[60:60 + b.shape[0], 450:450 + b.shape[1]] = b
    assert decode(page) == ["https://example.com/a?x=1", "hello"]
    assert decode(255 - page) == ["https://example.com/a?x=1", "hello"]  # 深色背景
    assert decode(qr("tight")) == ["tight"]
    assert decode(np.full((200, 200, 3), 255, np.uint8)) == []


def test_qr_flow(isolated_home):
    c = Controller(Config())
    try:
        c.on_captured("qr", from_bgr(qr("https://example.com/")), QRect(5, 5, 100, 100))
        pin = c.pins[0]
        wait(lambda: pin.panel is not None)
        assert pin.panel.toPlainText() == "https://example.com/"
        assert any(a.text().startswith("打开链接") for a in pin.build_menu().actions())
        c.on_captured("qr", shot().copy(0, 0, 100, 100), QRect(5, 5, 100, 100))
        wait(lambda: "没有识别到" in c.pins[1].status)
        c.close_pins()
    finally:
        c.tray.hide()


def test_settings_general_page(tmp_path):
    from miaosnap.settings import SettingsDialog
    cfg = Config(quick_dir=str(tmp_path))
    d = SettingsDialog(cfg)
    assert d.result_config() == cfg and d.pages.count() == 6 and d.autostart_choice() is None
    d.auto_save.group.button(1).click()
    assert d.result_config().auto_save is True
    d.hotkeys["hotkey_restore"].value = "F1"
    assert "重复" in d.problem()[1]


def test_autostart_command(monkeypatch):
    from miaosnap import autostart
    line = autostart.command()
    assert line.count('"') == 4 and line.rstrip('"').endswith("entry.py")


def scroll(pin, y, x=0):
    from PySide6.QtGui import QWheelEvent
    pos = QPointF(pin.rect().center())
    QApplication.sendEvent(pin, QWheelEvent(pos, pin.mapToGlobal(pos), QPoint(), QPoint(x, y), Qt.MouseButton.NoButton,
                                            NONE, Qt.ScrollPhase.NoScrollPhase, False))


@pytest.fixture
def pin():
    img = QImage(400, 200, QImage.Format.Format_RGB32)
    img.fill(QColor("#445566"))
    p = PinWindow(img, QPoint(100, 100))
    p.show()
    yield p
    p.close()


def test_wheel_zoom(pin):
    scroll(pin, 120)
    assert pin.width() == 440 and pin._hint == "110%"
    scroll(pin, 0)  # 触控板会夹杂滚动量为 0 的事件
    assert pin.width() == 440
    for _ in range(8):
        scroll(pin, -15)  # 高精度滚轮：8 次合起来等于一格
    assert pin.width() == 400
    scroll(pin, -120)
    assert pin.width() == 364
    QTest.keyClick(pin, Qt.Key.Key_0)
    assert pin.width() == 400
    QTest.keyClick(pin, Qt.Key.Key_Plus)
    assert pin.width() == 440
    QTest.keyClick(pin, Qt.Key.Key_Minus)
    assert pin.width() == 400
    menu = next(a.menu() for a in pin.build_menu().actions() if a.text().startswith("缩放"))
    menu.actions()[-1].trigger()
    assert pin.width() == 800


def pull(pin, start, end):
    """从贴图上的 start 拖到桌面上移动了 end 的位置。"""
    from PySide6.QtGui import QMouseEvent
    at = pin.pos() + QPoint(*start)

    def send(kind, point, button, held):
        QApplication.sendEvent(pin, QMouseEvent(kind, QPointF(point - pin.pos()), QPointF(point), button, held, NONE))

    send(QMouseEvent.Type.MouseButtonPress, at, LEFT, LEFT)
    for i in range(1, 6):
        send(QMouseEvent.Type.MouseMove, at + QPoint(*end) * i / 5, Qt.MouseButton.NoButton, LEFT)
    send(QMouseEvent.Type.MouseButtonRelease, at + QPoint(*end), LEFT, Qt.MouseButton.NoButton)


def test_resize_by_dragging_edges(pin):
    pull(pin, (399, 100), (100, 0))  # 右边
    assert pin.pos() == QPoint(100, 100) and abs(pin.width() - 500) <= 2 and abs(pin.height() - 250) <= 2
    right, bottom = pin.geometry().right(), pin.geometry().bottom()
    pull(pin, (1, 1), (100, 50))  # 左上角，右下角不动
    assert abs(pin.width() - 400) <= 3 and pin.geometry().right() == right and pin.geometry().bottom() == bottom
    size = pin.size()
    pull(pin, (200, 100), (30, 40))  # 中间仍然是移动
    assert pin.size() == size
    pull(pin, (1, 100), (5000, 0))  # 拖过头不会翻转或消失
    assert pin.width() == 40


def test_windows_is_told_to_keep_pixel_size(pin, monkeypatch):
    import ctypes
    from ctypes import wintypes

    from miaosnap import winmove
    size = wintypes.SIZE(900, 450)  # 系统按比例算出来的
    msg = wintypes.MSG()
    msg.message, msg.lParam = winmove.WM_GETDPISCALEDSIZE, ctypes.addressof(size)
    pin.zoom(0.5, QPoint(0, 0))
    monkeypatch.setattr("sys.platform", "win32")
    assert pin.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg)) == (True, 1)
    assert (size.cx, size.cy) == (200, 100)
    msg.message = 0x0003
    assert pin.nativeEvent(b"windows_generic_MSG", ctypes.addressof(msg)) == (False, 0)


def test_native_drag(pin, monkeypatch):
    from miaosnap import winmove
    calls = []
    monkeypatch.setattr(winmove, "grab", lambda hwnd: (7, 9))
    monkeypatch.setattr(winmove, "follow_cursor", lambda hwnd, offset: calls.append(offset))
    pull(pin, (200, 100), (30, 40))
    assert calls and set(calls) == {(7, 9)} and pin._native is None


@pytest.fixture
def light(overlay, monkeypatch):
    monkeypatch.setattr(Overlay, "last_form", {"spotlight": "rect", "mosaic": "rect"})
    overlay.set_tool("spotlight")
    assert overlay.forms.isVisible() and not overlay.options.isVisible()
    return overlay


def lit(o, x, y):
    return compose(o.shot, o.sel, o.shapes).pixelColor(x - o.sel.x(), y - o.sel.y()).name() == "#ffffff"


def test_spotlight_ellipse_and_switch(light):
    o = light
    o.forms.buttons["ellipse"].click()
    drag(o, (100, 100), (300, 200))
    assert o.shapes[0].form == "ellipse" and lit(o, 200, 150) and not lit(o, 105, 105)
    assert o.forms.isVisible() and o.forms.buttons["ellipse"].isChecked()
    o.forms.buttons["rect"].click()  # 画完仍选中，换形状直接作用于它
    assert lit(o, 105, 105) and len(o.shapes) == 1
    o.undo()
    assert o.shapes[0].form == "ellipse"
    o.set_tool("rect")
    assert not o.forms.isVisible()


def draw_loop(o, points):
    from PySide6.QtGui import QMouseEvent
    QTest.mousePress(o, LEFT, NONE, QPoint(*points[0]))
    for x, y in points[1:]:
        p = QPointF(x, y)
        QApplication.sendEvent(o, QMouseEvent(QMouseEvent.Type.MouseMove, p, p, LEFT, LEFT, NONE))
    QTest.mouseRelease(o, LEFT, NONE, QPoint(*points[-1]))


def test_spotlight_free(light):
    o = light
    o.forms.buttons["free"].click()
    draw_loop(o, [(100, 100), (300, 100), (300, 300)])  # 三角形，自动闭合
    assert o.shapes[0].form == "free" and lit(o, 280, 150) and not lit(o, 120, 280)
    o.grab()
    drag(o, (200, 100), (220, 130))  # 按住边线可以移动
    assert len(o.shapes) == 1 and lit(o, 300, 180) and not lit(o, 200, 105)
    o.forms.buttons["ellipse"].click()
    assert o.shapes[0].box == QRectF(120, 130, 200, 200)
    o.forms.buttons["free"].click()  # 不能变回圈选，但接下来画的是
    assert o.shapes[0].form == "ellipse" and o.tool == "spotlight" and o.forms.buttons["free"].isChecked()
    draw_loop(o, [(400, 100), (402, 101)])  # 太小的不算
    assert len(o.shapes) == 1


def test_spotlight_free_is_fast_enough():
    import math
    import time
    ring = [QPointF(400 + (200 + 30 * math.sin(k / 7)) * math.cos(k / 60), 300 + 200 * math.sin(k / 60))
            for k in range(377)]
    base = shot(1.0, "white")
    shapes = [Shape("spotlight", QColor(), 4, ring, form="free"),
              Shape("spotlight", QColor(), 4, [QPointF(50, 50), QPointF(300, 300)], form="ellipse")]
    t = time.perf_counter()
    for _ in range(5):
        compose(base, QRect(0, 0, 800, 600), shapes)
    assert (time.perf_counter() - t) / 5 < 0.06


def test_spotlight_shift_is_round(light):
    from PySide6.QtGui import QMouseEvent
    o = light
    o.forms.buttons["ellipse"].click()
    QTest.mousePress(o, LEFT, SHIFT, QPoint(100, 100))
    p = QPointF(250, 160)
    QApplication.sendEvent(o, QMouseEvent(QMouseEvent.Type.MouseMove, p, p, LEFT, LEFT, SHIFT))
    QTest.mouseRelease(o, LEFT, SHIFT, QPoint(250, 160))
    assert o.shapes[0].box == QRectF(100, 100, 150, 150)
