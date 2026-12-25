import threading
import time

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from miaosnap.annotate import Shape, compose
from miaosnap.app import Controller, text_image
from miaosnap.capture import Overlay
from miaosnap.config import Config
from miaosnap.ocr import Block, Line
from miaosnap.pin import PinWindow
from miaosnap.render import render_translation, to_bgr
from miaosnap.worker import submit

pytestmark = pytest.mark.usefixtures("app")
LEFT = Qt.MouseButton.LeftButton
NONE = Qt.KeyboardModifier.NoModifier


def wait(cond, seconds=5):
    end = time.time() + seconds
    while not cond() and time.time() < end:
        QApplication.processEvents()
        time.sleep(0.005)  # qWait 会占着解释器，后台线程几乎跑不动
    assert cond()


def shot(dpr=1.0, color="#336699"):
    size = QApplication.primaryScreen().size() * dpr
    img = QImage(size, QImage.Format.Format_RGB32)
    img.fill(QColor(color))
    img.setDevicePixelRatio(dpr)
    return img


def drag(w, a, b):
    QTest.mousePress(w, LEFT, NONE, QPoint(*a))
    QTest.mouseMove(w, QPoint(*b))
    QTest.mouseRelease(w, LEFT, NONE, QPoint(*b))


@pytest.fixture
def overlay(monkeypatch):
    monkeypatch.setattr(Overlay, "styles", {k: ("#e5343d", 4) for k in Overlay.styles})
    o = Overlay(QApplication.primaryScreen(), shot(1.5))
    o.results = []
    o.finished.connect(lambda *a: o.results.append(a))
    o.show()
    yield o
    o.close()


def test_select_annotate_undo_copy(overlay):
    drag(overlay, (300, 250), (100, 100))  # 反向拖动
    assert overlay.sel == QRect(QPoint(100, 100), QPoint(300, 250))
    assert overlay.bar.isVisible()
    for tool in ("rect", "arrow", "pen", "mosaic"):
        overlay.set_tool(tool)
        drag(overlay, (120, 120), (200, 200))
    assert [s.kind for s in overlay.shapes] == ["rect", "arrow", "pen", "mosaic"]
    QTest.keyClick(overlay, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert len(overlay.shapes) == 3
    overlay.redo()
    assert len(overlay.shapes) == 4
    overlay.grab()  # 触发绘制
    QTest.keyClick(overlay, Qt.Key.Key_Return)
    action, image, rect = overlay.results[0]
    assert action == "copy" and rect.size() == overlay.sel.size()
    assert abs(image.width() - rect.width() * 1.5) <= 1
    assert image.devicePixelRatio() == 1.5


def test_text_enter_commits_without_finishing(overlay):
    drag(overlay, (100, 100), (400, 300))
    overlay.set_tool("text")
    QTest.mouseClick(overlay, LEFT, NONE, QPoint(150, 150))
    QTest.keyClicks(overlay.editor, "hello")
    QTest.keyClick(overlay.editor, Qt.Key.Key_Return)
    assert [s.text for s in overlay.shapes] == ["hello"]
    assert overlay.results == []


def test_move_resize_and_bounds(overlay):
    drag(overlay, (100, 100), (300, 250))
    drag(overlay, (200, 170), (-500, 170))
    assert overlay.sel.left() == 0 and overlay.sel.width() == 201
    right = overlay.sel.right()
    drag(overlay, (right, 170), (right + 50, 170))
    assert overlay.sel.width() == 251
    size = overlay.sel.size()
    QTest.keyClick(overlay, Qt.Key.Key_Down)
    assert overlay.sel.top() == 101 and overlay.sel.size() == size


def test_quick_mode_and_tiny_selection():
    o = Overlay(QApplication.primaryScreen(), shot(), "translate")
    got = []
    o.finished.connect(lambda *a: got.append(a[0]))
    o.show()
    drag(o, (10, 10), (11, 11))
    assert got == []
    drag(o, (10, 10), (100, 100))
    assert got == ["translate"]
    o.close()


def test_mosaic_hides_and_rect_position():
    base = shot(2.0, "white")
    p = QPainter(base)
    for x in range(100, 200, 4):
        p.fillRect(QRect(x, 100, 2, 100), Qt.GlobalColor.black)
    p.end()
    m = Shape("mosaic", QColor("red"), 4, [QPointF(100, 100), QPointF(200, 200)])
    out = compose(base, QRect(100, 100, 100, 100), [m])
    assert (out.width(), out.height()) == (200, 200)
    assert 60 < out.pixelColor(50, 50).lightness() < 200  # 黑白条纹被抹平
    r = Shape("rect", QColor("red"), 4, [QPointF(120, 120), QPointF(180, 180)])
    out = compose(shot(2.0, "white"), QRect(100, 100, 100, 100), [r])
    assert out.pixelColor(40, 100).name() == "#ff0000"
    assert out.pixelColor(100, 100).name() == "#ffffff"


def test_render_translation_only_touches_block():
    img = QImage(400, 100, QImage.Format.Format_RGB32)
    img.fill(QColor("#202830"))
    p = QPainter(img)
    p.setPen(QColor("white"))
    p.drawText(20, 40, "Hello world")
    p.end()
    img.setDevicePixelRatio(2)
    b = Block([Line("Hello world", 18, 25, 110, 45)], "OK")
    out = render_translation(img, [b])
    assert out.devicePixelRatio() == 2 and out.size() == img.size()
    before, after = to_bgr(img), to_bgr(out)
    assert (before != after).any()
    assert (before[60:] == after[60:]).all() and (before[:, 200:] == after[:, 200:]).all()
    assert after[30, 100].tolist() == [0x30, 0x28, 0x20]


def test_worker_callback_runs_on_main_thread():
    got = []
    submit(lambda: threading.get_ident(), lambda v: got.append((v, threading.get_ident())), got.append)
    wait(lambda: got)
    assert got[0][0] != threading.get_ident() and got[0][1] == threading.get_ident()
    submit(lambda: 1 / 0, got.append, lambda m: got.append(m))
    wait(lambda: len(got) == 2)
    assert "日志" in got[1]


def test_pin_zoom_and_toggle():
    img = shot(1.5)
    pin = PinWindow(img, QPoint(5, 5))
    w = pin.width()
    pin.zoom(2, QPoint(0, 0))
    assert pin.width() == w * 2 and pin.pos() == QPoint(5, 5)
    pin.set_translation([], None)
    assert pin.status == "没有识别到文字"
    other = QImage(img)
    pin.set_translation([Block([Line("a", 0, 0, 1, 1)], "b")], other)
    assert pin.shown is other
    pin.toggle()
    assert pin.shown is img
    pin.build_menu()
    pin.grab()
    pin.close()


def test_controller_flows(monkeypatch):
    c = Controller(Config())
    try:
        lines = [Line("Hello world", 10, 10, 200, 30)]
        monkeypatch.setattr(c.ocr, "recognize", lambda bgr: lines)

        class Fake:
            def translate(self, texts, target):
                return ["你好世界"]

        c.translator = Fake()
        c.on_captured("translate", shot(), QRect(7, 9, 50, 50))
        pin = c.pins[0]
        assert pin.pos() == QPoint(7, 9) and pin.status == "翻译中…"
        wait(lambda: pin.show_translation)
        assert pin.status == "" and pin.blocks[0].translation == "你好世界"

        c.on_captured("translate", shot(), QRect(0, 0, 50, 50))
        c.pins[1].close()  # 处理中关闭不能报错
        QTest.qWait(200)
        assert len(c.pins) == 1

        clip = QApplication.clipboard()
        clip.setText("用户自己的内容")
        c.on_captured("ocr", shot().copy(0, 0, 200, 100), QRect(5, 5, 200, 100))
        text_pin = c.pins[1]
        wait(lambda: text_pin.panel and text_pin.panel.isVisible())
        assert text_pin.panel.toPlainText() == "Hello world" and text_pin.status == ""
        assert clip.text() == "用户自己的内容"  # 提取文字不动剪贴板
        text_pin.panel.copy_btn.click()
        assert clip.text() == "Hello world"
        text_pin.toggle()
        assert not text_pin.panel.isVisible()
        c.translate_pin(text_pin)
        wait(lambda: text_pin.translated)
        text_pin.toggle_text()  # 译文盖在原图上时，旁边仍可看原文
        assert text_pin.shown is text_pin.translated
        assert text_pin.panel.toPlainText() == "Hello world"
        text_pin.set_side(True)
        assert text_pin.panel.toPlainText() == "你好世界"
        text_pin.set_text([])
        assert text_pin.status == "没有识别到文字"
        c.pin_clipboard()
        assert len(c.pins) == 3

        pin.set_click_through(True)
        c.restore_pins()
        assert not pin.click_through and pin.isVisible()

        c.capture()
        assert c.session.overlays
        c.capture()  # 重复触发忽略
        QTest.keyClick(c.session.overlays[0], Qt.Key.Key_Escape)
        assert c.session is None
        c.close_pins()
        assert c.pins == []
    finally:
        c.hotkeys.stop()
        c.tray.hide()


def test_text_image():
    img = text_image("第一行\n" + "long " * 300)
    assert img.width() <= 640 * img.devicePixelRatio() and img.height() > 50


def test_toolbar_is_icons_with_chinese_tips(overlay):
    from PySide6.QtWidgets import QToolButton
    buttons = overlay.bar.findChildren(QToolButton)
    assert len(buttons) == 28
    for b in buttons:
        assert b.text() == "" and any("\u4e00" <= c <= "\u9fff" for c in b.toolTip())
        img = b.icon().pixmap(20, 20).toImage()
        assert any(img.pixelColor(x, y).alpha() for x in range(img.width()) for y in range(img.height()))


def test_panel_position():
    from PySide6.QtCore import QSize
    from miaosnap.pin import beside
    area, size = QRect(0, 0, 1000, 800), QSize(300, 200)
    assert beside(QRect(100, 100, 200, 100), size, area) == QPoint(306, 100)
    assert beside(QRect(700, 700, 200, 90), size, area) == QPoint(394, 600)
    assert beside(QRect(50, 100, 900, 100), size, area) == QPoint(50, 206)
    assert beside(QRect(50, 500, 900, 280), size, area) == QPoint(50, 294)
    assert area.contains(QRect(beside(area, size, area), size))


def test_translation_beside(isolated_home):
    c = Controller(Config())
    try:
        img = shot().copy(0, 0, 200, 100)
        pin = c.add_pin(img, QPoint(50, 50))
        other = QImage(img)
        pin.set_translation([Block([Line("Hello", 0, 0, 1, 1)], "你好"),
                             Block([Line("123", 0, 9, 1, 10)])], other)
        assert pin.shown is other and pin.panel is None
        QTest.keyClick(pin, Qt.Key.Key_Tab)
        assert pin.side and pin.shown is img and pin.panel.isVisible()
        assert pin.panel.toPlainText() == "你好\n123"
        assert not pin.panel.geometry().intersects(pin.geometry())
        assert Config.load().translate_view == "side"
        before = pin.panel.pos()
        pin.move(70, 90)
        QTest.qWait(20)
        assert pin.panel.pos() - before == QPoint(20, 40)
        QTest.keyClick(pin.panel, Qt.Key.Key_Space)
        assert not pin.panel.isVisible()
        pin.toggle()
        pin.set_click_through(True)
        c.restore_pins()
        assert pin.panel.isVisible()
        QTest.keyClick(pin.panel, Qt.Key.Key_Tab)
        assert pin.shown is other and not pin.panel.isVisible()
        pin.set_side(True)
        panel = pin.panel
        QTest.keyClick(panel, Qt.Key.Key_Escape)
        assert c.pins == [] and not panel.isVisible()
        assert c.add_pin(img).side  # 新贴图沿用上次的选择
        c.close_pins()
    finally:
        c.tray.hide()


def test_watermark_edit_toggle_and_output(overlay):
    changes = []
    overlay.mark_changed.connect(lambda: changes.append((overlay.mark.on, overlay.mark.text)))
    drag(overlay, (100, 100), (400, 300))
    overlay.bar.mark.click()  # 没有文字时先输入
    QTest.keyClicks(overlay.mark_editor, "secret")
    QTest.keyClick(overlay.mark_editor, Qt.Key.Key_Return)
    assert changes == [(True, "secret")] and overlay.results == [] and overlay.bar.mark.isChecked()
    overlay.edit_watermark()
    QTest.keyClicks(overlay.mark_editor, "other")
    QTest.keyClick(overlay.mark_editor, Qt.Key.Key_Escape)  # 放弃修改，不退出截图
    assert overlay.mark.text == "secret" and overlay.sel.width() == 301

    def colors(image):
        return len({image.pixel(x, y) for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)})

    for action in ("copy", "translate", "ocr"):
        overlay.finish(action)
    assert [colors(r[1]) > 1 for r in overlay.results] == [True, False, False]
    overlay.bar.mark.click()
    overlay.finish("save")
    assert colors(overlay.results[-1][1]) == 1 and changes[-1] == (False, "secret")


@pytest.mark.parametrize("style", ["tile", "corner"])
@pytest.mark.parametrize("bg", ["white", "black"])
def test_watermark_visible_on_light_and_dark(style, bg):
    from miaosnap.annotate import Watermark
    plain = compose(shot(1.0, bg), QRect(50, 50, 400, 200), [])
    marked = compose(shot(1.0, bg), QRect(50, 50, 400, 200), [], Watermark(True, "内部资料", style, 25))
    diff = abs(to_bgr(plain).astype(int) - to_bgr(marked).astype(int)).max(axis=2)
    assert (diff > 20).sum() > 50
    if style == "corner":
        assert diff[:, :200].max() == 0


def test_settings_watermark_and_remember():
    from miaosnap.settings import SettingsDialog
    cfg = Config(watermark_text="甲", watermark_opacity=33)
    got = SettingsDialog(cfg).result_config()
    assert got == cfg
    c = Controller(cfg)
    try:
        c.capture()
        o = c.session.overlays[0]
        drag(o, (10, 10), (300, 200))
        o.toggle_watermark()
        c.session.close()
        assert Config.load().watermark_on and Config.load().watermark_text == "甲"
    finally:
        c.tray.hide()


def test_palette(overlay):
    from miaosnap.palette import SWATCHES
    drag(overlay, (100, 100), (400, 300))
    box = overlay.palette_box
    overlay.set_tool("rect")
    overlay.options.more.click()
    assert box.isVisible() and overlay.rect().contains(box.geometry())
    box.grab()
    QTest.mouseClick(box, LEFT, NONE, box.swatch_rect(5).center())
    assert overlay.color.name() == SWATCHES[5] and not box.isVisible()
    assert overlay.sel.width() == 301 and overlay.shapes == []
    overlay.options.more.click()
    drag(box, (box.square.center().x(), box.square.center().y()),
         (box.square.right() + 80, box.square.top() - 50))  # 拖出边界取极值
    assert overlay.color.saturationF() > 0.99 and overlay.color.valueF() > 0.99
    box.hex.setText("00ff7f")
    QTest.keyClick(box.hex, Qt.Key.Key_Return)
    assert overlay.color.name() == "#00ff7f" and overlay.results == []
    box.hex.setText("zzz")
    QTest.keyClick(box.hex, Qt.Key.Key_Return)
    assert overlay.color.name() == "#00ff7f" and box.hex.text() == "#00FF7F"
    QTest.keyClick(box.hex, Qt.Key.Key_Escape)
    assert not box.isVisible() and overlay.isVisible()
    drag(overlay, (150, 150), (200, 200))
    assert overlay.shapes[0].color.name() == "#00ff7f"
    again = Overlay(QApplication.primaryScreen(), shot())
    again.set_tool("rect")
    assert again.color.name() == "#00ff7f"


def test_watermark_time_only_and_formats():
    import re
    for mode, pattern in (("datetime", r"甲 \d{4}-\d\d-\d\d \d\d:\d\d"), ("date", r"甲 \d{4}-\d\d-\d\d"),
                          ("none", "甲")):
        c = Controller(Config(watermark_text="甲", watermark_time=mode))
        c.capture()
        assert re.fullmatch(pattern, c.session.overlays[0].mark.label)
        c.session.close()
        c.tray.hide()
    c = Controller(Config())
    c.capture()
    o = c.session.overlays[0]
    drag(o, (10, 10), (300, 200))
    o.toggle_watermark()
    QTest.mousePress(o, LEFT, NONE, QPoint(500, 500))  # 空着点别处：不开启
    QTest.mouseRelease(o, LEFT, NONE, QPoint(500, 500))
    assert not o.mark.on and o.sel.width() == 291
    o.toggle_watermark()
    QTest.keyClick(o.mark_editor, Qt.Key.Key_Return)  # 空着回车：只显示日期时间
    assert o.mark.on and o.mark.label == o.mark.stamp
    o.toggle_watermark()
    assert not o.mark.on
    c.session.close()
    c.tray.hide()


def style(overlay, i):
    return overlay.shapes[i].color.name(), overlay.shapes[i].width


def test_restyle_drawn_shapes(overlay):
    drag(overlay, (50, 50), (600, 450))
    overlay.set_tool("rect")
    drag(overlay, (100, 100), (200, 200))
    overlay.set_tool("ellipse")
    drag(overlay, (300, 100), (400, 200))
    assert [s.kind for s in overlay.shapes] == ["rect", "ellipse"]
    overlay.toggle_palette()  # 刚画完的椭圆处于选中状态
    box = overlay.palette_box
    assert overlay.rect().contains(box.geometry())
    QTest.mouseClick(box, LEFT, NONE, box.swatch_rect(5).center())
    for w in (6, 8, 10):
        overlay.options.slider.setValue(w)
    assert style(overlay, 1) == ("#1a7fe8", 10) and style(overlay, 0) == ("#e5343d", 4)
    overlay.grab()
    overlay.undo()  # 连续调整算一步
    assert style(overlay, 1) == ("#e5343d", 4)
    overlay.redo()
    assert style(overlay, 1) == ("#1a7fe8", 10)

    QTest.mouseClick(overlay, LEFT, NONE, QPoint(100, 150))  # 带着椭圆工具点矩形的边
    assert overlay.active == 0 and overlay.pen_width == 4 and len(overlay.shapes) == 2
    overlay.set_color(QColor("#000000"))
    assert style(overlay, 0) == ("#000000", 4)
    overlay.set_tool("ellipse")  # 收起工具
    QTest.mouseClick(overlay, LEFT, NONE, QPoint(350, 100))
    assert overlay.active == 1
    QTest.mouseClick(overlay, LEFT, NONE, QPoint(250, 300))  # 点空白取消选中
    assert overlay.active is None and overlay.sel.left() == 50
    overlay.set_color(QColor("#ffffff"))
    assert style(overlay, 0)[0] == "#000000" and style(overlay, 1)[0] == "#1a7fe8"


def test_ellipse_pixels_shift_wheel_and_no_marker_in_output(overlay):
    from PySide6.QtGui import QWheelEvent
    e = Shape("ellipse", QColor("red"), 6, [QPointF(100, 100), QPointF(200, 160)])
    out = compose(shot(1.0, "white"), QRect(80, 80, 200, 200), [e])
    assert out.pixelColor(20, 50).name() == "#ff0000"  # 左顶点
    assert out.pixelColor(21, 21).name() == "#ffffff"  # 外接矩形的角上没有
    drag(overlay, (50, 50), (600, 450))
    overlay.set_tool("ellipse")
    shift = Qt.KeyboardModifier.ShiftModifier
    QTest.mousePress(overlay, LEFT, shift, QPoint(100, 100))
    from PySide6.QtGui import QMouseEvent
    pos = QPointF(200, 150)
    QApplication.sendEvent(overlay, QMouseEvent(QMouseEvent.Type.MouseMove, pos, pos, LEFT, LEFT, shift))
    QTest.mouseRelease(overlay, LEFT, shift, QPoint(200, 150))
    box = overlay.shapes[0].box
    assert box.width() == box.height() == 100
    wheel = QWheelEvent(pos, pos, QPoint(), QPoint(0, 120), Qt.MouseButton.NoButton, NONE,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(overlay, wheel)
    assert overlay.shapes[0].width == 5
    overlay.finish("copy")
    expected = compose(overlay.shot, overlay.sel, overlay.shapes)
    assert overlay.results[0][1] == expected


def test_each_tool_keeps_its_own_style(overlay):
    drag(overlay, (50, 50), (700, 400))
    bar = overlay.options
    assert not bar.isVisible()
    overlay.set_tool("text")
    assert bar.isVisible() and bar.is_text
    QTest.mouseClick(bar, LEFT, NONE, bar.swatch_rect(5).center())
    bar.slider.setValue(8)
    text_x = bar.x()
    overlay.set_tool("pen")
    assert (overlay.color.name(), overlay.pen_width) == ("#e5343d", 4) and bar.x() < text_x
    QTest.mouseClick(bar, LEFT, NONE, bar.swatch_rect(3).center())
    bar.grab()
    overlay.set_tool("mosaic")
    assert not bar.isVisible()  # 马赛克没有颜色和粗细
    overlay.set_tool("text")
    assert (overlay.color.name(), overlay.pen_width) == ("#1a7fe8", 8)
    overlay.set_tool("pen")
    drag(overlay, (100, 100), (200, 200))
    overlay.set_tool("arrow")
    assert overlay.active is None and overlay.color.name() == "#e5343d"
    QTest.mouseClick(overlay, LEFT, NONE, QPoint(150, 150))  # 点中画笔线条，选项条切到画笔
    assert overlay.active == 0 and overlay.color.name() == "#2bb24c"
    drag(overlay, (300, 100), (400, 200))  # 新箭头仍用箭头自己的颜色
    assert overlay.shapes[1].color.name() == "#e5343d"
    overlay.edit_watermark()
    assert not bar.isVisible()
    overlay.close_mark_editor(save=False)
    assert bar.isVisible()
    overlay.set_tool("arrow")
    drag(overlay, (400, 390), (400, 395))
    assert overlay.sel.height() == 351 and overlay.rect().contains(bar.geometry())


def test_settings_dialog():
    from miaosnap.settings import SettingsDialog
    cfg = Config()
    d = SettingsDialog(cfg)
    d.show()
    assert d.result_config() == cfg and d.problem()[1] == ""
    ctrl = Qt.KeyboardModifier.ControlModifier
    b = d.hotkeys["hotkey_capture"]
    b.click()
    QTest.keyClick(b, Qt.Key.Key_Control, ctrl)
    QTest.keyClick(b, Qt.Key.Key_A)  # 单个字母不接受，继续等
    assert b.recording and b.value == "F1"
    QTest.keyClick(b, Qt.Key.Key_A, ctrl | Qt.KeyboardModifier.AltModifier)
    assert b.value == "Ctrl+Alt+A" and not b.recording
    b.click()
    QTest.keyClick(b, Qt.Key.Key_Escape)  # 只放弃录入，不关窗口
    assert b.value == "Ctrl+Alt+A" and d.isVisible()
    b.click()
    QTest.keyClick(b, Qt.Key.Key_F3)
    d.accept()
    assert d.isVisible() and "重复" in d.error.text()
    b.click()
    QTest.keyClick(b, Qt.Key.Key_Backspace)
    assert b.value == "" and d.error.text() == ""

    d.engine.group.button(1).click()
    assert d.llm_card.isVisibleTo(d.pages.widget(1)) and not d.offline_card.isVisibleTo(d.pages.widget(1))
    d.accept()
    assert d.isVisible() and d.pages.currentIndex() == 1
    d.edits["llm_base_url"].setText("http://x/v1")
    d.edits["llm_model"].setText("m")
    d.mark_opacity.setValue(60)
    d.mark_time.group.button(1).click()
    d.accept()
    assert not d.isVisible()
    got = d.result_config()
    assert (got.engine, got.watermark_opacity, got.watermark_time, got.hotkey_capture) == ("llm", 60, "date", "")


def test_custom_prompt(app):
    from miaosnap.settings import SettingsDialog
    from miaosnap.translate import DEFAULT_PROMPT
    d = SettingsDialog(Config(engine="llm", llm_base_url="http://x/v1", llm_model="m"))
    d.show()
    assert d.prompt.toPlainText() == DEFAULT_PROMPT and d.result_config().llm_prompt == ""
    assert not d.prompt_reset.isEnabled() and not d.result_config().llm_think
    d.think.group.button(1).click()
    assert d.result_config().llm_think
    d.prompt.setPlainText("语气正式\n保留英文缩写\n")
    assert d.result_config().llm_prompt == "语气正式\n保留英文缩写" and d.prompt_reset.isEnabled()
    d.result_config().save()
    d.close()
    d = SettingsDialog(Config.load())
    d.show()
    assert d.prompt.toPlainText() == "语气正式\n保留英文缩写"
    d.prompt_reset.click()
    assert d.result_config().llm_prompt == "" and d.prompt.toPlainText() == DEFAULT_PROMPT
    d.prompt.clear()  # 清空也等于用默认的
    assert d.result_config().llm_prompt == ""
    d.close()
