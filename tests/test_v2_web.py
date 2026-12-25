"""浏览器页面特有的情况。"""
import cv2
import numpy as np
import pytest
from PySide6.QtCore import QRect
from test_v2_logic import page

from miaosnap.recorder import LongShot, from_bgr

pytestmark = pytest.mark.usefixtures("app")
W, H = 800, 700


def article():
    """文字夹着大图的网页。返回 (图片未加载的页面, 完整页面, 图片位置)。"""
    full = page(3600, W, seed=4)
    rng = np.random.default_rng(3)
    boxes = []
    for y in range(500, 3300, 700):
        small = rng.integers(0, 255, (9, 12, 3), np.uint8)
        full[y:y + 330, 40:640] = cv2.resize(small, (600, 330), interpolation=cv2.INTER_CUBIC)
        boxes.append((y, y + 330))
    empty = full.copy()
    for a, b in boxes:
        empty[a:b, 40:640] = 238
    return empty, full, boxes


class Web:
    def __init__(self, *features, step=120):
        self.f, self.step = features, step
        self.empty, self.full, self.boxes = article()
        self.now = self.empty.copy() if "lazy" in features else self.full.copy()
        self.seen = {}
        self.y = 0.0
        self.target = self.tick = 0
        self.wheels = []

    def wheel(self, n, way="down"):
        self.wheels.append(n)
        self.target = min(max(round(self.target - n * self.step), 0), len(self.full) - H)

    def grab(self, _rect=None):
        self.tick += 1
        gap = self.target - self.y
        self.y = float(self.target) if abs(gap) < 6 else self.y + gap * 0.4
        y = self.y if "fraction" in self.f else round(self.y)
        for i, (a, b) in enumerate(self.boxes):  # 进入视野约半秒后加载出来
            if a < y + H and i not in self.seen:
                self.seen[i] = self.tick
            if "lazy" in self.f and self.tick - self.seen.get(i, 10**9) == 8:
                self.now[a:b] = self.full[a:b]
        base = int(y)
        f = self.now[base:base + H].astype(np.float32)
        if y > base:
            f = f * (1 - y + base) + self.now[base + 1:base + 1 + H].astype(np.float32) * (y - base)
        f = f.round().astype(np.uint8)
        if "sticky" in self.f and y > 250:  # 滚动一段后出现的吸顶导航
            f[:64] = (90, 40, 20)
            cv2.putText(f, "Home  Products  About", (30, 40), 0, 0.7, (255, 255, 255), 1)
        if "float" in self.f:  # 右下角悬浮按钮
            cv2.circle(f, (W - 90, H - 90), 32, (230, 120, 20), -1)
        if "carousel" in self.f:  # 固定位置的轮播，占一半高度
            c = (self.tick // 12) % 3
            f[180:520, 660:760] = [(200, 60, 60), (60, 200, 60), (60, 60, 200)][c]
        return from_bgr(f)


@pytest.mark.parametrize("features", [
    ("plain",), ("sticky",), ("lazy",), ("float",), ("fraction",), ("carousel",),
    ("sticky", "lazy", "float")], ids="+".join)
def test_web_page(features, monkeypatch):
    monkeypatch.setattr(LongShot, "mouse_inside", lambda self: True)
    web = Web(*features)
    tool = LongShot(QRect(50, 50, W, H), grab=web.grab, wheel=web.wheel)
    tool.show()
    tool.timer.stop()
    n = 0
    while (tool.auto or n < 2) and n < 400:
        tool.tick()
        n += 1
    ups = sum(1 for w in web.wheels if w > 0)
    assert (tool.note, ups) == ("已到底部", 0)
    assert abs(tool.stitcher.length - 3600) <= (4 if "fraction" in features else 0)
    if "fraction" not in features:
        out = tool.stitcher.image
        area = slice(0, 640)
        wrong = (np.abs(out[:3500, area].astype(int) - web.full[:3500, area]).max(axis=(1, 2)) > 3).sum()
        assert wrong == 0, f"{wrong} 行与原页面不同"
        if "float" in features:  # 悬浮按钮只留最后一个
            blue = (np.abs(out[:, W - 90].astype(int) - (230, 120, 20)).max(axis=1) < 5).sum()
            assert blue <= 70
    tool.close()


@pytest.mark.parametrize("step,height", [(200, 700), (120, 450)])
def test_never_silently_wrong(step, height, monkeypatch):
    """图片加载叠加轮播，大步长或小区域：不往回滚，结果必须正确。"""
    monkeypatch.setattr(LongShot, "mouse_inside", lambda self: True)
    monkeypatch.setitem(globals(), "H", height)
    web = Web("lazy", "carousel", step=step)
    tool = LongShot(QRect(0, 0, W, height), grab=web.grab, wheel=web.wheel)
    tool.show()
    tool.timer.stop()
    n = 0
    while (tool.auto or n < 2) and n < 400:
        tool.tick()
        n += 1
    assert tool.note == "已到底部" and tool.stitcher.length == 3600
    assert sum(1 for w in web.wheels if w > 0) == 0
    out = tool.stitcher.image
    assert (np.abs(out[:3500, :640].astype(int) - web.full[:3500, :640]).max(axis=(1, 2)) <= 3).all()
    tool.close()
