import numpy as np
import pytest
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog
from test_ui import LEFT, NONE, drag, shot, wait

from miaosnap.app import Controller, flat, parse_sizes
from miaosnap.beauty import BACKS, Beauty
from miaosnap.capture import Overlay, keep_ratio
from miaosnap.config import Config
from miaosnap.pdf import page_breaks
from miaosnap.pin import PinWindow
from miaosnap.recorder import from_bgr

pytestmark = pytest.mark.usefixtures("app")


@pytest.fixture
def make(monkeypatch):
    monkeypatch.setattr(Overlay, "beauty", Beauty())
    monkeypatch.setattr(Overlay, "sizes", [])
    for name in ("save_beauty", "save_sizes"):
        monkeypatch.setattr(Overlay, name, None)
    opened = []

    def build(dpr=1.0, color="#336699"):
        o = Overlay(QApplication.primaryScreen(), shot(dpr, color))
        o.results = []
        o.finished.connect(lambda *a: o.results.append(a))
        o.show()
        opened.append(o)
        return o

    yield build
    for o in opened:
        o.close()


# ---- 精确选区 ----
@pytest.mark.parametrize("dpr", [1.0, 1.25, 1.5])
@pytest.mark.parametrize("size", [(400, 301), (333, 217), (11, 8)])
def test_exact_pixels(make, dpr, size):
    o = make(dpr)
    drag(o, (101, 77), (300, 200))
    o.grab()
    QTest.mouseClick(o, LEFT, NONE, o.size_rect.center())
    assert o.size_box.isVisible() and o.isVisible()
    o.size_box.w_edit.setText(str(size[0]))
    o.size_box.h_edit.setText(str(size[1]))
    QTest.keyClick(o.size_box.h_edit, Qt.Key.Key_Return)
    assert o.results == []  # 回车只改尺寸，不会触发复制
    o.finish("copy")
    image = o.results[0][1]
    assert (image.width(), image.height()) == size


def test_exact_size_near_edge_and_too_big(make):
    o = make(1.5)
    drag(o, (700, 700), (790, 790))
    o.set_size(500, 400)
    assert o.rect().contains(o.sel)
    o.finish("copy")
    assert o.results[0][1].size() == QSize(500, 400)
    o.set_size(99999, 99999)
    o.finish("copy")
    assert o.results[1][1].size() == o.shot.size()
    o.set_size(301, 301)
    drag(o, (o.sel.right(), o.sel.bottom()), (o.sel.right() + 40, o.sel.bottom() + 30))  # 再拖动就不再是指定尺寸
    o.finish("copy")
    assert o.results[2][1].width() > 340


def test_ratio(make):
    b = QRect(0, 0, 800, 600)
    for fixed, pos in (((100, 100), (420, 130)), ((700, 500), (300, 480)), ((100, 500), (900, 0)), ((400, 300), (390, 599))):
        r = keep_ratio(QPoint(*fixed), QPoint(*pos), 16 / 9, b)
        assert b.contains(r) and abs(r.width() / r.height() - 16 / 9) < 0.03
        assert QPoint(*fixed) in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight())
    o = make()
    drag(o, (100, 100), (400, 400))
    o.toggle_size_box()
    o.size_box.ratios["16:9"].click()
    assert abs(o.sel.width() / o.sel.height() - 16 / 9) < 0.02
    o.size_box.w_edit.selectAll()
    QTest.keyClicks(o.size_box.w_edit, "320")
    assert o.size_box.h_edit.text() == "180"
    QTest.keyClick(o, Qt.Key.Key_Escape)
    assert not o.size_box.isVisible() and o.isVisible()
    for grip in ("right", "bottom"):
        s = QRect(o.sel)
        at = QPoint(s.right(), s.center().y()) if grip == "right" else QPoint(s.center().x(), s.bottom())
        drag(o, (at.x(), at.y()), (at.x() + 50, at.y() + 50))
        assert o.sel.width() > s.width() and abs(o.sel.width() / o.sel.height() - 16 / 9) < 0.03
        assert o.sel.topLeft() == s.topLeft()
    o._reset()
    drag(o, (50, 50), (300, 60))  # 重新框选仍保持比例
    assert abs(o.sel.width() / o.sel.height() - 16 / 9) < 0.03


def test_saved_sizes(isolated_home, monkeypatch):
    for name in ("beauty", "sizes", "save_beauty", "save_sizes", "save_redact", "redact_off", "redact_words", "ocr"):
        monkeypatch.setattr(Overlay, name, getattr(Overlay, name))
    c = Controller(Config())
    c.tray.hide()
    o = Overlay(QApplication.primaryScreen(), shot())
    o.show()
    drag(o, (10, 10), (330, 250))
    o.toggle_size_box()
    o.size_box.remember()
    o.size_box.remember()
    size = o.size_box.saved[0]
    assert len(o.size_box.saved) == 1 and parse_sizes(Config.load().sizes) == [size]
    o.close()
    o = Overlay(QApplication.primaryScreen(), shot())
    o.show()
    drag(o, (10, 10), (100, 100))
    o.toggle_size_box()
    o.size_box.sizes.itemAt(0).widget().click()
    assert (o.sel.width(), o.sel.height()) == size
    o.size_box._forget(size)
    QApplication.processEvents()
    assert Config.load().sizes == ""
    o.close()
    assert parse_sizes("800x600,bad,0x5,1920x1080") == [(800, 600), (1920, 1080)]


# ---- 美化 ----
def plain(w=200, h=120, dpr=1.0):
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("#ff0000"))
    img.setDevicePixelRatio(dpr)
    return img


@pytest.mark.parametrize("dpr", [1.0, 1.5])
def test_beauty_apply(dpr):
    b = Beauty(True, 12, 16, 32, "white", 0)
    out = b.apply(plain(dpr=dpr))
    m = round(32 * dpr)
    assert (out.width(), out.height()) == (200 + 2 * m, 120 + 2 * m) and out.devicePixelRatio() == dpr
    assert out.pixelColor(m + 100, m + 60) == QColor("#ff0000") and out.pixelColor(0, 0) == QColor("white")
    assert out.pixelColor(m, m).green() > 150  # 圆角处露出背景
    assert out.pixelColor(m + 100, m + 124).lightness() < 245  # 下方有阴影
    clear = Beauty(True, 12, 0, 0, "none").apply(plain(dpr=dpr))
    assert clear.pixelColor(0, 0).alpha() == 0 and clear.size() == QSize(200, 120)
    white = flat(clear)
    assert white.pixelColor(0, 0) == QColor("white") and white.pixelColor(100, 60) == QColor("#ff0000")
    same = Beauty(True, 0, 0, 0, "white").apply(plain(dpr=dpr))
    assert same.convertToFormat(QImage.Format.Format_RGB32) == plain(dpr=dpr)
    for name in BACKS:
        Beauty(True, 40, 40, 100, name).apply(plain(3, 2))
    assert Beauty.load(b.dump()) == b and Beauty.load("乱写") == Beauty()


def test_beauty_in_overlay(make, monkeypatch):
    saved = []
    monkeypatch.setattr(Overlay, "save_beauty", lambda b: saved.append(b.dump()))
    o = make(1.0, "white")
    drag(o, (100, 100), (299, 219))
    before = o.grab().toImage().pixelColor(90, 150)
    o.bar.beauty.click()
    assert o.beauty_box.isVisible() and o.bar.beauty.isChecked() and not o.beauty_box.preview.pixmap().isNull()
    assert o.grab().toImage().pixelColor(90, 150) != before  # 选区周围直接能看到背景
    assert o.bar.y() > o.sel.bottom() + Overlay.beauty.margin and o.rect().contains(o.beauty_box.geometry())
    o.beauty_box.sliders["margin"].setValue(20)
    o.beauty_box.backs["dark"].click()
    assert saved[-1].startswith("1,") and saved[-1].endswith(",20,dark,16")
    seen = o.grab().toImage()
    assert seen.pixelColor(83, 150).lightness() < 60 and seen.pixelColor(200, 160) == QColor("white")
    for action, size in (("copy", (240, 160)), ("pin", (240, 160)), ("save", (240, 160)), ("ocr", (200, 120))):
        o.finish(action)
        _, image, place = o.results[-1]
        assert (image.width(), image.height()) == size, action
        assert (place.width(), place.height()) == size and place.center() == o.sel.center()
    o.bar.beauty.click()  # 再点只收起面板，仍然开着
    assert not o.beauty_box.isVisible() and Overlay.beauty.on
    again = make()  # 下一次截图点图标是打开面板，不是关闭
    drag(again, (100, 100), (299, 219))
    again.bar.beauty.click()
    assert again.beauty_box.isVisible() and Overlay.beauty.on
    again.beauty_box.turned_off.emit()
    assert not Overlay.beauty.on and not again.beauty_box.isVisible() and not again.bar.beauty.isChecked()
    again.finish("copy")
    assert again.results[-1][1].width() == 200


@pytest.mark.parametrize("dpr", [1.0, 1.25, 1.5])
def test_beauty_shown_equals_result(make, dpr):
    """截图界面上看到的和最后得到的图片一致。"""
    o = make(dpr, "white")
    drag(o, (120, 120), (320, 280))
    o.edit_beauty()
    o.hide_boxes()
    o.finish("copy")
    _, image, place = o.results[-1]
    frame = o.beauty_frame[1] if o.beauty_frame else (o.grab(), o.beauty_frame[1])[1]
    assert (frame.width(), frame.height()) == (image.width(), image.height())
    for x, y in ((3, 3), (image.width() - 4, image.height() // 2), (image.width() // 2, image.height() - 4)):
        a, b = frame.pixelColor(x, y), image.pixelColor(x, y)
        assert abs(a.alpha() - b.alpha()) <= 2
        if b.alpha() < 255:
            continue  # 透明的角，底下垫的颜色不同，看不见
        assert max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue())) <= 2
    assert frame.pixelColor(image.width() // 2, image.height() // 2).alpha() == 0


@pytest.mark.parametrize("dpr", [1.0, 1.5])
@pytest.mark.parametrize("back", ["blue", "none"])
def test_no_margin_corners_look_cut(make, dpr, back):
    """边距为 0 时，界面、复制和贴图的四个角都是圆的。"""
    o = make(dpr, "white")
    drag(o, (100, 100), (299, 219))
    Overlay.beauty.radius, Overlay.beauty.margin, Overlay.beauty.back = 24, 0, back
    o.edit_beauty()
    o.hide_boxes()
    view = o.grab().toImage()
    k = view.devicePixelRatio()
    s = o.sel
    outside = view.pixelColor(round(60 * k), round(160 * k))
    for x, y in ((s.left() + 2, s.top() + 2), (s.right() - 2, s.top() + 2),
                 (s.left() + 2, s.bottom() - 2), (s.right() - 2, s.bottom() - 2)):
        c = view.pixelColor(round(x * k), round(y * k))
        assert abs(c.lightness() - outside.lightness()) <= 3, (x, y)
    assert view.pixelColor(round(s.center().x() * k), round(s.center().y() * k)) == QColor("white")
    for action in ("copy", "pin", "save"):
        o.finish(action)
        image = o.results[-1][1]
        right, bottom = image.width() - 1, image.height() - 1
        assert all(image.pixelColor(x, y).alpha() == 0 for x in (0, right) for y in (0, bottom))
        assert flat(image).pixelColor(0, 0) == QColor("white")


def test_old_default_gets_visible_background():
    assert Beauty.load("1,10,16,32,white") == Beauty(True)
    assert Beauty.load("1,12,16,32,white").back == "white"  # 用户自己调过的不动


def test_every_corner_is_round(make, isolated_home):
    b = Beauty(True, 14, 10, 24, "green", 20)
    out = b.apply(plain())
    for x, y in ((0, 0), (out.width() - 1, 0), (0, out.height() - 1), (out.width() - 1, out.height() - 1)):
        c = out.pixelColor(x, y)
        assert c.alpha() == 0 and c.lightness() == 255  # 透明，底下垫的是白色
    edge = {out.pixelColor(x, 0).alpha() for x in range(40)}
    assert len(edge) > 2  # 边缘有过渡，不是锯齿
    bare = Beauty(True, 14, 10, 0, "green", 20).apply(plain())  # 没有边距：外框就是图片
    assert bare.pixelColor(0, 0).alpha() == 0 and bare.pixelColor(100, 60) == QColor("#ff0000")

    pin = PinWindow(out, QPoint(0, 0))
    pin.show()
    assert pin.shaped
    seen = QImage(pin.size(), QImage.Format.Format_ARGB32_Premultiplied)
    seen.fill(Qt.GlobalColor.transparent)
    pin.render(seen, QPoint(), QRegion(), PinWindow.RenderFlag.DrawChildren)
    assert seen.pixelColor(0, 0).alpha() == 0 and seen.pixelColor(100, 0) == out.pixelColor(100, 0)  # 没有方形蓝框
    pin.close()
    normal = PinWindow(plain().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied), QPoint(0, 0))
    assert not normal.shaped  # 普通截图照旧有边框
    normal.close()

    o = make(1.0, "white")
    drag(o, (100, 100), (299, 219))
    Overlay.beauty.radius = 20
    o.edit_beauty()
    o.hide_boxes()
    view = o.grab().toImage()

    def blue(x, y):
        c = view.pixelColor(x, y)
        return c.blue() - c.red() > 150 and c.red() < 80

    assert not blue(99, 99) and not blue(o.sel.right() + 1, o.sel.bottom() + 1)  # 选区边线的角也是圆的


# ---- PDF ----
def lines(height, width=900, step=30):
    img = np.full((height, width, 3), 255, np.uint8)
    for y in range(4, height - 20, step):
        img[y:y + 16, 40:width - 40:3] = 0
    return img


def test_page_breaks_avoid_text():
    img = lines(5000)
    cuts = page_breaks(img, 1210)
    assert cuts[0] == 0 and cuts[-1] == 5000 and all(0 < b - a <= 1210 for a, b in zip(cuts, cuts[1:]))
    assert all((img[c - 1] == 255).all() and (img[c] == 255).all() for c in cuts[1:-1])
    assert len(cuts) == 6
    solid = np.zeros((3000, 400, 3), np.uint8)  # 找不到空白也要能分页
    assert page_breaks(solid, 1000)[-1] == 3000
    noise = np.random.default_rng(1).integers(0, 255, (3000, 400, 3), np.uint8)
    assert all(0 < b - a <= 1000 for a, b in zip(page_breaks(noise, 1000), page_breaks(noise, 1000)[1:]))


@pytest.mark.parametrize("chosen,name,expect", [
    ("PDF 文档，A4 自动分页 (*.pdf)", "图.png", "图.pdf"), ("JPEG 图片 (*.jpg)", "图", "图.jpg"),
    ("PNG 图片 (*.png)", "图.png", "图.png"), ("", "图.pdf", "图.pdf")])
def test_save_types(isolated_home, tmp_path, monkeypatch, chosen, name, expect):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / name), chosen))
    c = Controller(Config())
    try:
        c.save_image(Beauty(True, 12, 10, 20, "none").apply(from_bgr(lines(400))))
        out = tmp_path / expect
        wait(lambda: out.exists() and out.stat().st_size > 500)
        if expect.endswith("jpg"):
            assert QImage(str(out)).pixelColor(1, 1).lightness() > 240  # 透明变白，不是变黑
        if expect.endswith("pdf"):
            wait(lambda: c.cfg.save_dir != "")
            assert out.read_bytes().startswith(b"%PDF")
    finally:
        c.tray.hide()
