"""更接近真实页面的滚动：固定侧栏、动画区域、悬停高亮、重复表格。"""
import cv2
import numpy as np
import pytest
from PySide6.QtCore import QRect
from test_v2_logic import page, view

from miaosnap.recorder import LongShot, from_bgr
from miaosnap.stitch import Stitcher

pytestmark = pytest.mark.usefixtures("app")
SIDE = 160


def table(height=3000, width=500):
    """业务系统里常见的列表：行高相同、内容相近，只有编号不同。"""
    img = np.full((height, width, 3), 255, np.uint8)
    for i, y in enumerate(range(0, height, 30)):
        img[y:y + 30] = 255 if i % 2 else 246
        img[y + 29] = 220
        for x, t in ((10, f"{10000 + i * 7}"), (120, "Zhang San"), (260, "Outpatient"), (400, "Done")):
            cv2.putText(img, t, (x, y + 20), 0, 0.45, (50, 50, 50), 1, cv2.LINE_AA)
    return img


class Page:
    def __init__(self, kind, step=100, h=600):
        self.kind, self.step, self.h = kind, step, h
        self.doc = table() if "table" in kind else page()
        self.side = page(h, SIDE, seed=9)
        self.y = self.target = self.tick = 0
        self.limit = len(self.doc) - h
        self.wheels = []

    def wheel(self, n, way="down"):
        self.wheels.append(n)
        self.target = min(max(round(self.target - n * self.step), 0), self.limit)

    def grab(self, _rect=None):
        self.tick += 1
        gap = self.target - self.y
        self.y += gap if abs(gap) < 9 else int(gap / 2)
        f = view(self.doc, self.y, self.h, header=40)
        if "hover" in self.kind:  # 鼠标所在行高亮
            row = (self.y + self.h // 2) // 30 * 30 - self.y
            f[max(row, 40):row + 30, :-14] = np.minimum(f[max(row, 40):row + 30, :-14], (255, 235, 210))
        if "ad" in self.kind:  # 固定位置、一直在变的动画
            f[self.h - 220:self.h - 60, 300:460] = (self.tick * 40 % 255, 90, 255 - self.tick * 25 % 255)
        if "side" in self.kind:
            f = np.hstack([self.side, f])
        return from_bgr(f)


@pytest.mark.parametrize("kind", ["side", "ad", "side+ad", "table", "table+hover", "side+table+hover"])
@pytest.mark.parametrize("step", [100, 150])
def test_auto_scroll_on_realistic_pages(kind, step, monkeypatch):
    monkeypatch.setattr(LongShot, "mouse_inside", lambda self: True)
    p = Page(kind, step)
    tool = LongShot(QRect(50, 50, 500, 600), grab=p.grab, wheel=p.wheel)
    tool.show()
    tool.timer.stop()
    n = 0
    while (tool.auto or n < 2) and n < 250:
        tool.tick()
        n += 1
    ups = sum(1 for w in p.wheels if w > 0)
    assert (tool.note, ups, tool.stitcher.length) == ("已到底部", 0, 3000)
    out = tool.stitcher.image
    x = SIDE if "side" in kind else 0
    main, doc = out[40:2300, x:x + 290].astype(int), p.doc[40:2300, :290].astype(int)
    if "hover" not in kind:
        assert (main == doc).all()
    else:  # 高亮只允许留下很少几行
        assert (np.abs(main - doc).max(axis=(1, 2)) > 60).sum() <= 60
    if "side" in kind:  # 侧栏只出现一次，下面是空白延伸
        assert (out[:600, :SIDE] == p.side).all()
        assert (out[600:, :SIDE] == out[600, :SIDE]).all()
    tool.close()


def test_too_fast_with_sidebar_is_not_reported_as_still():
    p = Page("side", step=1500)
    from miaosnap.render import to_bgr
    s = Stitcher(to_bgr(p.grab()))
    p.y = p.target = 1500
    assert s.add(to_bgr(p.grab())) == "lost"


def test_unclear_match_is_never_reported_as_still():
    """列表各行很像，滚过头时不能当成没动，否则会误判到底。"""
    from miaosnap.render import to_bgr
    p = Page("side+table")
    s = Stitcher(to_bgr(p.grab()))
    for y in (600, 1500, 2100):
        p.y = p.target = y
        assert s.add(to_bgr(p.grab())) != "same"
