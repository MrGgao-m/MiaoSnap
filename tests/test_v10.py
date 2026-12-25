import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit
from test_ui import LEFT, NONE, drag, shot, wait

from miaosnap import app as app_module
from miaosnap.app import Controller
from miaosnap.areas import Area, find_screen, load_areas, make_area, pixels
from miaosnap.beauty import Beauty
from miaosnap.capture import Overlay
from miaosnap.config import Config
from miaosnap.keys import DEFAULTS, dump_keys, parse_keys
from miaosnap.settings import KEY_ROLE, SettingsDialog

pytestmark = pytest.mark.usefixtures("app")
K = Qt.Key


@pytest.fixture
def overlay(monkeypatch):
    monkeypatch.setattr(Overlay, "keys", parse_keys(""))
    monkeypatch.setattr(Overlay, "beauty", Beauty())
    opened = []

    def build(**kw):
        o = Overlay(QApplication.primaryScreen(), shot(1.0, "white"), **kw)
        o.results = []
        o.finished.connect(lambda *a: o.results.append(a))
        o.show()
        opened.append(o)
        return o

    yield build
    for o in opened:
        o.close()


@pytest.fixture
def controller(monkeypatch):
    for name in ("beauty", "keys", "save_area", "sizes", "save_sizes", "save_beauty", "save_redact", "ocr"):
        monkeypatch.setattr(Overlay, name, getattr(Overlay, name))
    c = Controller(Config())
    c.said = []
    c.notify = c.said.append
    yield c
    if c.session:
        c.session.close()
    for p in list(c.pins):
        p.close()
    c.tray.hide()


# ---- 单键快捷键 ----
def test_parse_keys():
    assert parse_keys("") == DEFAULTS and dump_keys(parse_keys("")) == ""
    keys = parse_keys("rect=A,arrow=,junk=1,pen=ab,text=A")
    assert keys["rect"] == "A" and keys["arrow"] == "" and keys["pen"] == "5" and keys["text"] == "7"
    assert parse_keys(dump_keys(keys)) == keys
    keys = parse_keys("copy=1")  # 用了别人的默认键
    assert keys["copy"] == "1" and keys["rect"] == ""
    used = [k for k in DEFAULTS.values() if k]
    assert len(used) == len(set(used))


def test_every_icon_has_an_entry(overlay):
    from miaosnap.capture import ACTIONS, EXTRAS, TOOLS
    assert {k for k, _ in TOOLS + EXTRAS + ACTIONS} == set(DEFAULTS)


def test_keys_pick_tools(overlay):
    o = overlay()
    QTest.keyClick(o, K.Key_1)
    assert o.tool == ""  # 还没有选区
    drag(o, (100, 100), (400, 300))
    for key, tool in ((K.Key_1, "rect"), (K.Key_3, "arrow"), (K.Key_0, "spotlight"), (K.Key_E, "eraser")):
        QTest.keyClick(o, key)
        assert o.tool == tool and o.bar.tools[tool].isChecked()
    QTest.keyClick(o, K.Key_E)
    assert o.tool == ""  # 再按一次放下
    QTest.keyClick(o, K.Key_M)
    assert o.beauty_box.isVisible()
    o.stop_beauty()
    QTest.keyClick(o, K.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert o.results == []
    assert "快捷键 1" in o.bar.tools["rect"].toolTip() and "快捷键 W" in o.bar.mark.toolTip()
    QTest.keyClick(o, K.Key_P)
    assert o.results[-1][0] == "pin"


def test_keys_do_not_interfere_with_typing(overlay):
    o = overlay()
    drag(o, (100, 100), (400, 300))
    QTest.keyClick(o, K.Key_7)
    QTest.mouseClick(o, LEFT, NONE, QPoint(200, 200))
    QTest.keyClicks(o.editor, "3P9")
    assert o.editor.text() == "3P9" and o.tool == "text" and o.results == []
    o.commit_text()
    o.set_tool("text")
    o.toggle_size_box()
    QTest.keyClicks(o.size_box.w_edit, "12p")
    assert o.tool == "" and o.results == []


def test_keys_on_pin_annotation(overlay):
    o = overlay(fixed=QRect(100, 100, 300, 200))
    QTest.keyClick(o, K.Key_2)
    assert o.tool == "ellipse"
    for key in (K.Key_P, K.Key_W, K.Key_M, K.Key_L):
        QTest.keyClick(o, key)
    assert o.results == [] and o.tool == "ellipse"


def test_change_keys_in_settings():
    d = SettingsDialog(Config())
    d.show()
    marks, actions = d.layouts["toolbar_marks"], d.layouts["toolbar_actions"]
    marks.setCurrentRow(0)
    QTest.keyClick(marks, K.Key_A)
    assert parse_keys(d.result_config().tool_keys)["rect"] == "A"
    actions.setCurrentRow(actions.count() - 1)  # 复制
    QTest.keyClick(actions, K.Key_2)
    keys = parse_keys(d.result_config().tool_keys)
    assert keys["copy"] == "2" and keys["ellipse"] == "" and "椭圆" in d.error.text()
    assert marks.item(1).data(KEY_ROLE) == ""
    QTest.keyClick(actions, K.Key_Backspace)
    assert parse_keys(d.result_config().tool_keys)["copy"] == ""
    d._reset_layout()
    assert d.result_config().tool_keys == "" and marks.item(1).data(KEY_ROLE) == "2"
    d.close()


# ---- 隐藏贴图 ----
def test_hide_and_show_pins(controller):
    c = controller
    c.toggle_pins()
    assert "没有贴图" in c.said[-1] and not c.hide_action.isEnabled()
    a, b = c.add_pin(shot(1.0, "red").copy(0, 0, 200, 100), QPoint(10, 20)), c.add_pin(shot(1.0, "blue").copy(0, 0, 90, 60), QPoint(300, 40))
    b.set_locked(True)
    where = a.geometry(), b.geometry()
    c._hotkey("hide")
    assert not a.isVisible() and not b.isVisible() and "2" in c.hide_action.text() and "Ctrl+F3" in c.said[-1]
    said = len(c.said)
    a.set_text([])  # 藏着的时候识别完成，不能冒出面板
    a.show_text = True
    a._sync_panel()
    assert a.panel is None or not a.panel.isVisible()
    a.set_click_through(True)
    c.restore_pins()
    assert not a.isVisible()
    new = c.add_pin(shot(1.0, "green").copy(0, 0, 50, 50))
    assert new.isVisible() and not a.isVisible() and c.hide_action.text() == "隐藏所有贴图"
    c.toggle_pins()  # 有看得见的，先全部藏起来
    assert not any(p.isVisible() for p in c.pins) and len(c.said) == said
    c.toggle_pins()
    assert all(p.isVisible() for p in c.pins) and (a.geometry(), b.geometry()) == where
    c.toggle_pins()
    c.close_pins()  # 藏着的也能关，锁定的保留
    assert c.pins == [b]


# ---- 固定区域 ----
def test_area_load_ignores_bad_data():
    good = Area("报表", [10, 20, 300, 200], [800, 600]).dump()
    bad = [None, 3, {}, {**good, "rect": [700, 0, 300, 200]}, {**good, "action": "rm"}, {**good, "size": "x"},
           {**good, "rect": [0, 0, 5]}, {**good, "origin": [1]}]
    assert [a.name for a in load_areas([*bad, good])] == ["报表"]
    assert Area.load({**good, "name": 'a/b:c*'}).file_name == "a_b_c"
    assert Area.load({**good, "name": "///"}).file_name == "截图"


def test_remember_area_from_size_panel(controller):
    c = controller
    c.capture()
    o = c.session.overlays[0]
    drag(o, (100, 100), (299, 219))
    o.toggle_size_box()
    o.size_box.area_chip.click()
    area = load_areas(c.cfg.areas)[0]
    assert area.rect == [100, 100, 200, 120] and area.hotkey == "Ctrl+Alt+1" and not o.size_box.isVisible()
    assert "区域 1" in o.message
    o.remember_area()
    assert len(c.cfg.areas) == 1 and "已经记住" in o.message
    for i in range(7):
        o.sel = QRect(100, 100, 50 + i, 50)
        o.remember_area()
    assert len(c.cfg.areas) == 6 and "最多" in o.message
    assert len({a.hotkey for a in load_areas(c.cfg.areas)}) == 6
    assert load_areas(Config.load().areas) == load_areas(c.cfg.areas)
    assert any(a.menu() and a.text() == "固定区域" for a in c.menu.actions())


@pytest.mark.parametrize("action", ["copy", "pin", "quicksave", "translate", "edit"])
def test_capture_area(controller, monkeypatch, tmp_path, action):
    c = controller
    screen = QApplication.primaryScreen()
    c.cfg.quick_dir = str(tmp_path / "out")
    area = make_area(screen, pixels(screen), QRect(30, 40, 201, 99), [])
    area.action, area.name = action, "销售 日报"
    c.cfg.areas = [area.dump()]
    monkeypatch.setattr(c, "translate_pin", lambda p: c.said.append(p))
    c._hotkey("area:0")
    if action == "copy":
        image = QApplication.clipboard().image()
        assert (image.width(), image.height()) == (201, 99) and "销售 日报" in c.said[-1]
    elif action == "quicksave":
        wait(lambda: c.said)
        files = list((tmp_path / "out").iterdir())
        assert len(files) == 1 and files[0].name.startswith("销售_日报_")
    elif action == "edit":
        o = c.session.overlays[0]
        assert o.sel == QRect(30, 40, 201, 99) and o.bar.isVisible() and not c.pins
    else:
        assert len(c.pins) == 1 and c.pins[0].pos() == QPoint(30, 40)
    if action != "edit":
        assert c.session is None and len(c.history.entries) == 1
    c._hotkey("area:5")  # 已经删掉的


def test_area_refuses_changed_screen(controller):
    c = controller
    screen = QApplication.primaryScreen()
    area = make_area(screen, pixels(screen), QRect(0, 0, 50, 50), [])
    assert find_screen(area) is screen
    area.screen = "换了名字"
    assert find_screen(area) is screen
    area.size = [area.size[0] + 100, area.size[1]]
    c.capture_area(area)
    assert "分辨率" in c.said[-1] and c.history.entries == []


def test_area_beauty_and_watermark(controller, monkeypatch):
    c = controller
    Overlay.beauty = Beauty(True, 10, 10, 20, "blue", 0)
    screen = QApplication.primaryScreen()
    c.capture_area(make_area(screen, pixels(screen), QRect(50, 60, 100, 80), []))
    image = QApplication.clipboard().image()
    assert (image.width(), image.height()) == (140, 120)


def test_area_settings():
    areas = [Area("甲", [0, 0, 100, 50], [800, 800], hotkey="Ctrl+Alt+1").dump(),
             Area("乙", [5, 5, 60, 50], [800, 800], hotkey="Ctrl+Alt+2", action="pin").dump()]
    cfg = Config(areas=areas)
    d = SettingsDialog(cfg)
    d.show()
    assert d.result_config() == cfg and d.width() == 780
    _, name, key, action, _ = d.areas[0]
    name.setText("日报")
    action.group.button(1).click()
    key._set("Ctrl+Alt+2")
    assert d.problem() == (4, "快捷键不能重复")
    d.accept()
    assert d.isVisible() and d.pages.currentIndex() == 4
    d._drop_area(d.areas[1])
    assert d.problem()[1] == ""
    got = load_areas(d.result_config().areas)
    assert [(a.name, a.hotkey, a.action, a.rect) for a in got] == [("日报", "Ctrl+Alt+2", "quicksave", [0, 0, 100, 50])]
    d.accept()
    assert not d.isVisible()
