import cv2
import numpy as np
import pytest
from PySide6.QtCore import QPoint, QRect

from miaosnap.stitch import Stitcher
from miaosnap.windetect import Window, candidates, localize


def page(height=3000, width=500, seed=1):
    """模拟网页：文字行、空白段、表格。"""
    rng = np.random.default_rng(seed)
    img = np.full((height, width, 3), 255, np.uint8)
    y = 20
    while y < height - 30:
        if rng.random() < 0.12:
            y += int(rng.integers(40, 160))  # 大段空白
            continue
        cv2.putText(img, "".join(chr(c) for c in rng.integers(65, 122, 28)), (15, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (40, 40, 40), 1, cv2.LINE_AA)
        y += 24
    return img


def view(doc, y, h=600, header=0, footer=0, bar=True):
    f = doc[y:y + h].copy()
    if header:
        f[:header] = (200, 120, 30)
        cv2.putText(f, "Fixed header", (10, header - 10), 0, 0.6, (255, 255, 255), 1)
    if footer:
        f[h - footer:] = (60, 60, 60)
        cv2.putText(f, "Footer bar", (10, h - 10), 0, 0.5, (255, 255, 255), 1)
    if bar:  # 右侧滚动条随位置移动
        f[:, -14:] = 240
        t = int(y / len(doc) * h)
        f[t:t + 60, -12:-2] = 150
    return f


@pytest.mark.parametrize("header,footer", [(0, 0), (50, 0), (50, 36)])
def test_stitch_reproduces_document(header, footer):
    doc = page()
    ys = [0, 30, 150, 150, 420, 700, 1100, 1000, 1250, 1600, 1990, 2399, 2400]
    s = Stitcher(view(doc, 0, header=header, footer=footer))
    states = [s.add(view(doc, y, header=header, footer=footer)) for y in ys[1:]]
    assert "lost" not in states and states[2] == "same" and states[6] == "moved"
    out = s.image
    assert out.shape == (3000, 500, 3)
    end = 3000 - footer
    assert (out[header:end, :-14] == doc[header:end, :-14]).all()  # 逐像素一致
    if header:
        assert (out[:header, :-14] == view(doc, 0, header=header)[:header, :-14]).all()
    if footer:
        assert (out[end:, :-14] == view(doc, 0, footer=footer)[600 - footer:, :-14]).all()


def test_stitch_too_fast_then_recover():
    doc = page()
    s = Stitcher(view(doc, 0))
    assert s.add(view(doc, 1500)) == "lost" and s.length == 600
    assert s.add(view(doc, 300)) == "grown" and s.length == 900
    assert (s.image[:, :-14] == doc[:900, :-14]).all()


def test_stitch_ignores_caret_and_respects_limit():
    doc = page()
    s = Stitcher(view(doc, 0), max_height=1000)
    blink = view(doc, 0)
    blink[300:318, 100:102] = 0
    assert s.add(blink) == "same"
    s.add(view(doc, 300))
    s.add(view(doc, 600))
    assert s.full and s.length == 1000
    same = (s.image[:, :-14] == doc[:1000, :-14]).all(axis=(1, 2))
    assert same[:300].all() and same[318:].all()  # 光标所在的几行允许留下光标


def test_window_candidates():
    screen = QRect(0, 0, 1280, 720)
    windows = [Window(QRect(1920 + 150, 150, 600, 450), [QRect(1920 + 165, 225, 300, 300)]),
               Window(QRect(1920, 0, 1920, 1080)), Window(QRect(0, 0, 800, 600))]
    local = localize(windows, QPoint(1920, 0), 1.5, screen)  # 150% 缩放的副屏
    assert [w.rect for w in local] == [QRect(100, 100, 400, 300), screen]
    assert candidates(local, QPoint(120, 160), screen) == [
        QRect(110, 150, 200, 200), QRect(100, 100, 400, 300), screen]
    assert candidates(local, QPoint(450, 120), screen)[0] == QRect(100, 100, 400, 300)
    assert candidates(local, QPoint(900, 600), screen) == [screen]
    assert candidates([], QPoint(5, 5), screen) == [screen]
