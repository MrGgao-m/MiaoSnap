import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_ui import LEFT, NONE, drag, shot, wait
from test_v2_logic import page, view

from miaosnap.annotate import Watermark, stamp_image
from miaosnap.app import Controller
from miaosnap.capture import Overlay
from miaosnap.config import Config
from miaosnap.recorder import LongShot, from_bgr
from miaosnap.render import to_bgr
from miaosnap.windetect import Window

pytestmark = pytest.mark.usefixtures("app")


def wheel(w, delta):
    p = QPointF(200, 200)
    QApplication.sendEvent(w, QWheelEvent(p, p, QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                                          NONE, Qt.ScrollPhase.NoScrollPhase, False))


@pytest.fixture
def overlay():
    windows = [Window(QRect(100, 100, 400, 300), [QRect(150, 150, 200, 100)])]
    o = Overlay(QApplication.primaryScreen(), shot(), windows=windows)
    o.results = []
    o.finished.connect(lambda *a: o.results.append(a))
    o.show()
    yield o
    o.close()


def test_hover_click_and_wheel(overlay):
    QTest.mouseMove(overlay, QPoint(200, 200))
    assert overlay.hover == QRect(150, 150, 200, 100)
    overlay.grab()
    wheel(overlay, 120)
    assert overlay.hover == QRect(100, 100, 400, 300)
    wheel(overlay, 120)
    wheel(overlay, 120)
    assert overlay.hover == overlay.rect()
    wheel(overlay, -120)
    QTest.mouseClick(overlay, LEFT, NONE, QPoint(200, 200))
    assert overlay.sel == QRect(100, 100, 400, 300) and overlay.bar.isVisible() and overlay.hover is None
    QTest.mouseClick(overlay, LEFT, NONE, QPoint(700, 600))  # 点选区外先取消，不会误选
    assert overlay.sel.isEmpty()
    QTest.mouseMove(overlay, QPoint(200, 200))
    drag(overlay, (200, 200), (300, 260))  # 仍可手动框选
    assert overlay.sel == QRect(QPoint(200, 200), QPoint(300, 260))


def test_quick_click_selects_window():
    o = Overlay(QApplication.primaryScreen(), shot(), "translate", None, [Window(QRect(100, 100, 400, 300))])
    got = []
    o.finished.connect(lambda a, img, r: got.append((a, r)))
    o.show()
    QTest.mouseMove(o, QPoint(200, 200))
    QTest.mouseClick(o, LEFT, NONE, QPoint(200, 200))
    assert got == [("translate", QRect(100, 100, 400, 300))]
    o.close()


def test_drag_and_delete_shape(overlay):
    drag(overlay, (50, 50), (600, 450))
    overlay.set_tool("rect")
    drag(overlay, (100, 100), (200, 200))
    drag(overlay, (100, 150), (130, 170))  # 选着矩形工具，直接拖刚画的矩形
    assert len(overlay.shapes) == 1 and overlay.shapes[0].box.topLeft() == QPointF(130, 120)
    overlay.set_tool("pen")
    drag(overlay, (130, 200), (180, 200))  # 画笔工具下不会误拖
    assert len(overlay.shapes) == 2
    overlay.set_tool("pen")
    drag(overlay, (230, 150), (250, 150))
    assert overlay.shapes[0].box.topLeft() == QPointF(150, 120) and overlay.sel.left() == 50
    overlay.undo()
    assert overlay.shapes[0].box.topLeft() == QPointF(130, 120)
    QTest.mouseClick(overlay, LEFT, NONE, QPoint(130, 150))
    QTest.keyClick(overlay, Qt.Key.Key_Delete)
    assert [s.kind for s in overlay.shapes] == ["pen"]
    overlay.undo()
    assert len(overlay.shapes) == 2


def long_tool(ys, dpr=1.0):
    doc, state = page(), {"i": 0}

    def grab(_rect):
        i = min(state["i"], len(ys) - 1)
        state["i"] += 1
        return from_bgr(view(doc, ys[i]), dpr)

    return doc, LongShot(QRect(50, 50, 250, 300), grab=grab)


class FakePage:
    """带滚动动画的页面：每格 step 像素，分 3 帧滚完。"""

    def __init__(self, step, limit=2400, noise=False):
        self.doc, self.step, self.limit, self.noise = page(), step, limit, noise
        self.y = self.target = 0
        self.wheels = []

    def wheel(self, n, way="down"):
        self.wheels.append(n)
        self.target = min(max(round(self.target - n * self.step), 0), self.limit)

    def grab(self, _rect):
        gap = self.target - self.y
        self.y += gap if abs(gap) < 9 else int(gap / 2)
        frame = view(self.doc, self.y, header=40)
        if self.noise and self.y > 500:
            frame[:] = np.random.default_rng(len(self.wheels)).integers(0, 255, frame.shape)
        return from_bgr(frame)


def run_auto(fake, monkeypatch, ticks=600):
    monkeypatch.setattr(LongShot, "mouse_inside", lambda self: True)
    tool = LongShot(QRect(50, 50, 500, 600), grab=fake.grab, wheel=fake.wheel)
    tool.show()
    tool.timer.stop()
    used = 0
    while (tool.auto or used < 2) and used < ticks:
        tool.tick()
        used += 1
    return tool, used


@pytest.mark.parametrize("step", [40, 100, 300])
def test_auto_scroll_to_bottom(step, monkeypatch):
    fake = FakePage(step)
    tool, used = run_auto(fake, monkeypatch)
    assert "已到底部 3000 px" == tool.panel.label.text() and used < 400
    out = tool.stitcher.image
    assert (out[40:, :-14] == fake.doc[40:, :-14]).all()
    assert max(-n for n in fake.wheels) * step <= max(600 * 0.4, step)
    tool.close()


def test_auto_scroll_not_scrollable_and_stuck(monkeypatch):
    tool, _ = run_auto(FakePage(100, limit=0), monkeypatch)
    assert tool.panel.label.text().startswith("页面没有滚动")
    tool.close()
    tool, used = run_auto(FakePage(100, noise=True), monkeypatch)
    assert not tool.auto and used < 300 and tool.stitcher.length >= 1000
    assert tool.note == "对不上，请往回滚一点再继续"  # 不能误报已到底部
    good = tool.stitcher.length
    assert (tool.stitcher.image[40:good, :-14] == page()[40:good, :-14]).all()
    tool.close()


def test_jump_without_overlap_stops(monkeypatch):
    """没有滚动动画、一格超过一屏：停下说明，不来回试。"""
    fake = FakePage(900)
    turn = fake.wheel

    def wheel(n, way="down"):
        if abs(n) >= 1:
            turn(n)
            fake.y = fake.target
        else:
            fake.wheels.append(n)

    fake.wheel = wheel
    tool, used = run_auto(fake, monkeypatch)
    assert "对不上" in tool.note and tool.stitcher.length == 600 and used < 80
    assert all(n < 0 for n in fake.wheels)
    tool.close()


@pytest.mark.parametrize("least,step", [(0, 900), (1, 100), (1, 900)])
def test_auto_scroll_never_goes_back(least, step, monkeypatch):
    """每格滚动超过区域高度，或者程序不认小于一格的滚动。"""
    fake = FakePage(step)
    turn = fake.wheel
    fake.wheel = lambda n, way="down": turn(n) if abs(n) >= least else fake.wheels.append(n)
    tool, _ = run_auto(fake, monkeypatch)
    assert all(n < 0 for n in fake.wheels)
    good = tool.stitcher.length  # 滚动动画的中间画面也能用来衔接；接不上就停下说明，但不能拼错
    assert (tool.stitcher.image[40:good, :-14] == fake.doc[40:good, :-14]).all()
    assert (tool.note, good) == ("已到底部", 3000) or "对不上" in tool.note
    tool.close()


def test_auto_scroll_recovers_from_temporary_glitch(monkeypatch):
    fake = FakePage(100)
    clean, state = fake.grab, {"bad": 0}

    def grab(rect):  # 滚到中途时有一段时间画面不对，例如正在加载
        image = clean(rect)
        if fake.y > 900 and state["bad"] < 12:
            state["bad"] += 1
            image.fill(QColor("gray"))
        return image

    fake.grab = grab
    tool, _ = run_auto(fake, monkeypatch)
    assert tool.note == "已到底部"
    assert (tool.stitcher.image[40:, :-14] == fake.doc[40:, :-14]).all()
    tool.close()


def test_auto_scroll_pause_and_mouse_out(monkeypatch):
    fake = FakePage(100)
    inside = {"v": True}
    monkeypatch.setattr(LongShot, "mouse_inside", lambda self: inside["v"])
    tool = LongShot(QRect(50, 50, 500, 600), grab=fake.grab, wheel=fake.wheel)
    tool.show()
    tool.timer.stop()
    for _ in range(20):
        tool.tick()
    count = len(fake.wheels)
    assert count > 1
    inside["v"] = False
    for _ in range(20):
        tool.tick()
    assert len(fake.wheels) == count and "移回" in tool.panel.label.text()
    inside["v"] = True
    tool.auto_btn.click()
    for _ in range(20):
        tool.tick()
    assert len(fake.wheels) == count and "已暂停" in tool.panel.label.text()
    tool.auto_btn.click()
    for _ in range(20):
        tool.tick()
    assert len(fake.wheels) > count
    tool.close()


def test_long_shot():
    doc, tool = long_tool([0, 200, 1500, 400, 700, 1000], 2.0)
    got = []
    tool.finished.connect(lambda *a: got.append(a))
    tool.show()
    tool.timer.stop()
    assert not tool.panel.geometry().intersects(tool.region) and tool.frame.mask().contains(QPoint(1, 1))
    assert not tool.frame.mask().contains(tool.frame.rect().center())
    texts = []
    for _ in range(6):
        tool.tick()
        texts.append(tool.panel.label.text())
    assert "往回滚" in texts[2] and texts[3] == "已截取 1000 px" and texts[5] == "已截取 1600 px"
    tool.panel.grab()
    tool.finish("copy")
    action, image = got[0]
    assert action == "copy" and image.devicePixelRatio() == 2.0
    assert (to_bgr(image)[:, :-14] == doc[:1600, :-14]).all()
    tool.close()  # 重复关闭无副作用


def test_controller_long_shot_and_exclusive(monkeypatch):
    c = Controller(Config(watermark_on=True, watermark_text="水印", watermark_time="none"))
    try:
        messages = []
        monkeypatch.setattr(c, "notify", messages.append)
        c.on_captured("long", shot(), QRect(10, 10, 200, 200))
        tool = c.recorder
        c.on_captured("record", shot(), QRect(10, 10, 200, 200))
        assert c.recorder is tool and "先结束" in messages[0]
        wait(lambda: tool.stitcher is not None)
        tool.finish("pin")
        assert c.recorder is None and len(c.pins) == 1
        tall = from_bgr(np.full((5000, 400, 3), 255, np.uint8))
        c.on_long_shot("pin", tall)
        pin = c.pins[-1]
        assert QApplication.primaryScreen().availableGeometry().contains(pin.geometry())
        assert (to_bgr(pin.image) != 255).any()  # 带上了水印
        c.close_pins()
    finally:
        c.tray.hide()


def test_long_watermark_covers_whole_image_quickly():
    import time
    img = from_bgr(np.full((30000, 1500, 3), 255, np.uint8))
    start = time.time()
    out = to_bgr(stamp_image(img, Watermark(True, "内部资料")))
    assert time.time() - start < 5
    for y in range(0, 30000, 3000):
        assert (out[y:y + 300] != 255).any()
