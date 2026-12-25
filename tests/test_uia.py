import threading
import time

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_ui import shot, wait

from miaosnap import capture
from miaosnap.capture import CaptureSession, Overlay
from miaosnap.config import Config
from miaosnap.settings import SettingsDialog
from miaosnap.uia import Node, Probe, descend
from miaosnap.windetect import Window, localize

pytestmark = pytest.mark.usefixtures("app")

# 网页：外壳 > 页面 > 主体 > 表格 > 行 > 单元格 > 文字，另有一个浮层
TREE = ("root", QRect(0, 0, 1200, 900), [
    ("tabs", QRect(0, 0, 1200, 80), []),
    ("view", QRect(0, 80, 1200, 820), [("doc", QRect(0, 80, 1200, 820), [
        ("body", QRect(0, 80, 1200, 820), [
            ("side", QRect(0, 80, 200, 820), []),
            ("main", QRect(200, 80, 1000, 820), [
                ("table", QRect(220, 200, 900, 300), [
                    ("row", QRect(220, 230 + 30 * i, 900, 30), [
                        ("cell", QRect(220 + 100 * c, 230 + 30 * i, 100, 30), [
                            ("text", QRect(226 + 100 * c, 238 + 30 * i, 40, 14), [])]) for c in range(9)])
                    for i in range(9)]),
                ("popup", QRect(240, 220, 120, 60), [])])])])])])


class Fake:
    """假的系统接口；warm 之前页面是空的，模拟浏览器还没准备好内容。"""

    def __init__(self, warm=0):
        self.calls, self.warm = 0, warm
        self.threads = set()

    def root(self, hwnd):
        if hwnd == 13:
            raise OSError("窗口已关闭")
        return TREE

    def children(self, node):
        self.calls += 1
        self.threads.add(threading.current_thread().name)
        if node[0] == "doc" and self.calls <= self.warm:
            return []
        return [(k[1], k) for k in node[2]]


def test_descend():
    f = Fake()
    root = Node(TREE[1], TREE)
    chain = descend(root, 640, 245, f.children, time.monotonic() + 1)
    assert chain[-3:] == [QRect(220, 230, 900, 30), QRect(620, 230, 100, 30), QRect(626, 238, 40, 14)]
    count = f.calls
    assert descend(root, 640, 245, f.children, time.monotonic() + 1) == chain and f.calls <= count + 1  # 不重复查
    assert descend(root, 250, 235, f.children, time.monotonic() + 1)[-1] == QRect(240, 220, 120, 60)  # 浮层优先
    assert descend(root, 5000, 5000, f.children, time.monotonic() + 1) == []
    assert descend(Node(TREE[1], TREE), 640, 245, f.children, 0) == []  # 超时


def collect(probe):
    got = []
    probe.found.connect(lambda hwnd, rects: got.append((hwnd, rects)))
    return got


def test_probe_waits_for_slow_page(monkeypatch):
    monkeypatch.setattr(Probe, "PAUSE", 0.02)
    f = Fake(warm=8)
    p = Probe(lambda: f)
    got = collect(p)
    p.ask(7, 640, 245)
    wait(lambda: got and len(got[-1][1]) > 6)
    assert f.threads == {"uia"} and got[-1][1][-1] == QRect(626, 238, 40, 14)
    p.ask(13, 1, 1)  # 出错后仍能继续
    p.begin()
    n = len(got)
    p.ask(7, 100, 300)
    wait(lambda: len(got) > n)
    assert got[-1][1][-1] == QRect(0, 80, 200, 820)


@pytest.mark.parametrize("error", [ImportError("comtypes"), OSError("系统不支持")])
def test_probe_unavailable(error):
    def make():
        raise error

    p = Probe(make)
    p.ask(7, 1, 1)
    wait(lambda: p.broken)
    p.ask(7, 1, 1)


def test_overlay_uses_blocks():
    screen = QRect(0, 0, 800, 800)
    windows = localize([Window(QRect(0, 0, 1200, 900), [], 7)], QPoint(0, 0), 1.5, screen)
    assert windows[0].browser == 7
    o = Overlay(QApplication.primaryScreen(), shot(1.5), windows=windows)
    asked = []
    o.ask_blocks = lambda *a: asked.append(a)
    o.show()
    at = QPoint(427, 163)  # 物理像素约 (640, 245)
    QTest.mouseMove(o, at)
    o.track(at)
    assert asked[-1] == (7, 640, 244) and o.hover == windows[0].rect
    row, cell = QRect(220, 230, 900, 30), QRect(620, 230, 100, 30)
    o.add_blocks(7, [QRect(0, 80, 1200, 820), row])
    assert o.hover.height() == 20 and o.hover.width() == 600
    o.level, o.wheeled = 1, True  # 滚轮选了更大的一层
    bigger = o.hover
    o.add_blocks(7, [row, cell])
    assert o.hover == bigger
    o.add_blocks(99, [QRect(0, 0, 50, 50)])  # 别的窗口
    o.grab()
    QTest.mouseClick(o, capture.Qt.MouseButton.LeftButton, capture.Qt.KeyboardModifier.NoModifier, at)
    assert o.sel == bigger
    o.add_blocks(7, [QRect(630, 235, 30, 20)])  # 选好以后才到的结果不影响选区
    assert o.sel == bigger
    o.close()


def test_session_connects_probe(monkeypatch):
    p = Probe(Fake)
    monkeypatch.setattr(capture, "probe", lambda: p)
    monkeypatch.setattr(capture, "list_windows", lambda: [Window(QRect(0, 0, 1200, 900), [], 7)])
    s = CaptureSession()
    s.show()
    o = s.overlays[0]
    o.track(QPoint(640, 245))
    wait(lambda: o.hover is not None and o.hover.width() < 200)
    s.close()
    p.found.emit(7, [QRect(0, 0, 100, 100)])  # 关闭之后到的结果
    monkeypatch.setattr(CaptureSession, "web_blocks", False)
    s = CaptureSession()
    assert s.probe is None and s.overlays[0].ask_blocks is None
    s.close()


def test_setting(isolated_home):
    d = SettingsDialog(Config())
    assert d.result_config().web_blocks is True
    d.web_blocks.group.button(0).click()
    assert d.result_config().web_blocks is False
