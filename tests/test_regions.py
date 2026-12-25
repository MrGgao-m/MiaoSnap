import numpy as np
import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from table_samples import DATA, WIDTHS, draw
from test_ui import wait

from miaosnap import capture
from miaosnap.capture import CaptureSession, Overlay
from miaosnap.recorder import from_bgr
from miaosnap.regions import find_regions
from miaosnap.windetect import Window

pytestmark = pytest.mark.usefixtures("app")
AT = (120, 80)


def page(style="grid", scale=1.0, **kw):
    """在一张带菜单和按钮的页面上放一个表格，返回画面和表格的真实位置。"""
    widths = [round(w * scale) for w in WIDTHS]
    data = DATA[:5] if style == "zebra" else DATA  # 斑马纹没有线，最后一行要有底色才看得出边界
    table = draw(data, style=style, widths=widths, row=round(36 * scale), size=round(14 * scale), pad=(1, 1), **kw)
    x, y = (round(v * scale) for v in AT)
    out = np.full((round(420 * scale), round(900 * scale), 3), 255, np.uint8)
    out[:, :round(90 * scale)] = (250, 246, 243)
    out[y:y + table.shape[0], x:x + table.shape[1]] = table
    return out, QRect(x, y, table.shape[1], table.shape[0])


def off(a, b):
    return max(abs(a.left() - b.left()), abs(a.top() - b.top()), abs(a.right() - b.right()), abs(a.bottom() - b.bottom()))


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
@pytest.mark.parametrize("style", ["grid", "rows", "zebra"])
def test_finds_whole_table(style, scale):
    bgr, real = page(style, scale)
    tables, _ = find_regions(bgr, scale)
    assert len(tables) == 1 and off(tables[0], real) <= 5 * scale, (tables, real)


def test_dotted_lines_and_merged_cells():
    bgr, real = page("grid", spans=[(1, 0, 2, 1), (3, 5, 1, 2)])
    dots = bgr.copy()
    gray = (dots == np.array([230, 223, 220])).all(axis=2)
    yy, xx = np.nonzero(gray)
    skip = (yy + xx) % 2 == 0
    dots[yy[skip], xx[skip]] = 255  # EasyUI 的点状虚线
    for image in (bgr, dots):
        tables, cells = find_regions(image)
        assert len(tables) == 1 and off(tables[0], real) <= 5
        assert len(cells) > 20


def test_no_table_in_plain_content():
    bgr, _ = page("plain")
    assert find_regions(bgr)[0] == []
    noise = np.random.default_rng(1).integers(0, 255, (500, 700, 3), np.uint8)
    assert find_regions(noise)[0] == []
    assert find_regions(np.zeros((4, 4, 3), np.uint8)) == ([], [])


def wheel(o, pos, delta):
    o.wheelEvent(QWheelEvent(QPointF(pos), QPointF(pos), QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                             Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


@pytest.mark.parametrize("dpr", [1.0, 1.5])
@pytest.mark.parametrize("windows", [True, False])
def test_hover_picks_table_then_cell(dpr, windows):
    bgr, real = page("grid", dpr)
    img = from_bgr(bgr)
    img.setDevicePixelRatio(dpr)
    o = Overlay(QApplication.primaryScreen(), img, windows=[Window(QRect(0, 0, 700, 420), [])] if windows else [])
    o.show()
    at, other = QPoint(210, 135), QPoint(330, 170)
    o.track(at)
    o.find_tables()
    wait(lambda: o.tables)
    table = QRect(round(real.x() / dpr), round(real.y() / dpr), round(real.width() / dpr), round(real.height() / dpr))
    assert off(o.hover, table) <= 5  # 默认整张表格
    o.track(other)
    assert off(o.hover, table) <= 5
    wheel(o, other, -120)
    assert o.hover.height() < 45  # 下滚是单元格
    first = o.hover
    o.track(at)
    assert o.hover.height() < 45 and o.hover != first  # 移到别的格子仍然是单元格
    wheel(o, at, 120)
    assert off(o.hover, table) <= 5
    wheel(o, at, 120)
    assert o.hover.width() >= 700 or o.hover == o.rect()
    o.track(other)
    assert o.hover.width() >= 700 or o.hover == o.rect()  # 选了更大的一层，移动后保持
    wheel(o, other, -120)
    QTest.mouseClick(o, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, other)
    assert off(o.sel, table) <= 5
    before = QRect(o.sel)
    o.set_regions([QRect(0, 0, 50, 50)], [])  # 选好以后才到的结果不影响选区
    assert o.sel == before
    o.close()


def test_session_finds_tables(monkeypatch):
    calls = []
    monkeypatch.setattr(Overlay, "find_tables", lambda self: calls.append(self))
    monkeypatch.setattr(capture, "list_windows", lambda: [])
    CaptureSession().close()
    assert calls
    calls.clear()
    monkeypatch.setattr(CaptureSession, "web_blocks", False)
    CaptureSession().close()
    assert not calls
