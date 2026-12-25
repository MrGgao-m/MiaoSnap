import numpy as np
import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from table_samples import draw
from test_ui import drag, wait
from test_v2_logic import page

from miaosnap.app import Controller
from miaosnap.config import Config
from miaosnap.long_editor import LongEditor
from miaosnap.recorder import LongShot, from_bgr
from miaosnap.settings import SettingsDialog

pytestmark = pytest.mark.usefixtures("app")
W, H = 700, 420


def wide_table():
    """业务系统里常见的宽表格：很多列，每列内容不同。"""
    n = 26
    data = [[f"项目{c}" for c in range(n)]] + [[f"{r * 37 + c * 13}.{c % 10}" for c in range(n)] for r in range(1, 11)]
    return draw(data, [100] * n, row=36, pad=(0, 10))


class Wide:
    """横向滚动的页面：frozen 冻结最左一列，bar 底部有横向滚动条。"""

    def __init__(self, frozen):
        self.doc = wide_table()[:H - 20]
        self.frozen = frozen
        self.x = self.target = 0
        self.calls = []

    def wheel(self, n, way="down"):
        self.calls.append((n, way))
        if way == "tilt":
            self.target = min(max(round(self.target - n * 100), 0), self.doc.shape[1] - W)

    def grab(self, _rect=None):
        gap = self.target - self.x
        self.x += gap if abs(gap) < 9 else int(gap / 2)
        f = np.full((H, W, 3), 240, np.uint8)
        part = self.doc[:, self.x:self.x + W]
        f[:len(part)] = part
        if self.frozen:
            f[:len(part), :100] = self.doc[:, :100]
        thumb = int(self.x / self.doc.shape[1] * W)
        f[H - 14:H - 4, thumb:thumb + 150] = 170
        return from_bgr(f)


@pytest.mark.parametrize("frozen", [False, True])
def test_across_long_shot(frozen, monkeypatch):
    monkeypatch.setattr(LongShot, "mouse_inside", lambda self: True)
    p = Wide(frozen)
    tool = LongShot(QRect(50, 50, W, H), grab=p.grab, wheel=p.wheel)
    tool.show()
    tool.timer.stop()
    tool.tick()
    tool.turn()
    tool.timer.stop()
    assert "纵向" in tool.turn_btn.toolTip()
    n = 0
    while (tool.auto or n < 2) and n < 250:
        tool.tick()
        n += 1
    assert tool.note == "已到最右边" and {way for _, way in p.calls} == {"tilt"}
    out = tool.result
    assert out.shape[:2] == (H, p.doc.shape[1])
    assert (out[:H - 24, 100 if frozen else 0:] == p.doc[:H - 24, 100 if frozen else 0:]).mean() > 0.999
    assert (out[:H - 24, :100] == p.doc[:H - 24, :100]).all()  # 冻结列只出现一次
    got = []
    tool.crop_requested.connect(lambda *a: got.append(a))
    tool.crop()
    assert got[0][0].shape == out.shape and got[0][1] is True and tool.done


class User32:
    """记录调用的假 Windows 接口。"""

    def __init__(self, name="Chrome_WidgetWin_1", style=0):
        self.calls, self.name, self.style, self.front = [], name, style, 1

    def __getattr__(self, name):
        def fn(*args):
            if name == "mouse_event":
                data = args[3]
                self.calls.append((args[0], data - (1 << 32) if data >= 1 << 31 else data))
            elif name == "keybd_event":
                self.calls.append(("up" if args[2] else "down", args[0]))
            elif name == "GetClassNameW":
                args[1].value = self.name
            elif name == "SetForegroundWindow":
                self.front = args[0]
            elif name == "PostMessageW":
                self.calls.append(("post", *args[1:3]))
            return {"WindowFromPoint": 7, "GetAncestor": 5, "GetForegroundWindow": self.front,
                    "GetWindowLongW": self.style}.get(name, 1)
        setattr(self, name, fn)
        return fn


def windows(monkeypatch, **k):
    import ctypes

    from miaosnap import recorder
    user = User32(**k)
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: user, raising=False)
    monkeypatch.setattr(recorder.sys, "platform", "win32")
    return user, recorder.system_wheel()


def test_wheel_ways(monkeypatch):
    user, wheel = windows(monkeypatch)
    wheel(-2)
    assert user.front == 5  # 先把目标窗口切到前面
    wheel(-1 / 3)
    wheel(-4 / 3, "tilt")
    wheel(1, "tilt")
    assert user.calls == [(0x0800, -120), (0x0800, -120), (0x0800, -40), (0x1000, 120), (0x1000, 40), (0x1000, -120)]
    assert wheel(-1, "bar") is False  # 没有系统滚动条
    user.calls.clear()
    wheel(-1, "shift")
    assert user.calls == [("down", 0x10), ("down", 0xE8), ("up", 0xE8), (0x0800, -120), ("up", 0x10)]


def test_wheel_excel_and_native_bar(monkeypatch):
    user, wheel = windows(monkeypatch, name="XLMAIN", style=0x00100000)
    wheel(-1, "bar")
    assert user.calls == [("post", 0x0114, 1)] * 3
    user.calls.clear()
    wheel(-1, "shift")
    assert [c for c in user.calls if c[0] == "down"][:2] == [("down", 0x10), ("down", 0x11)]
    assert user.calls[-2:] == [("up", 0x11), ("up", 0x10)]  # 按键一定松开


class Picky(Wide):
    """只认某一种横向滚动方式；按住 Shift 时 slip 会变成上下滚动。"""

    def __init__(self, way, slip=False):
        super().__init__(True)
        self.way, self.slip, self.y = way, slip, 0

    def wheel(self, n, way="down"):
        self.calls.append((n, way))
        if way == "bar" and self.way != "bar":
            return False
        if way == self.way:
            self.target = min(max(round(self.target - n * 100), 0), self.doc.shape[1] - W)
        elif self.slip and way in ("shift", "down"):
            self.y = max(0, self.y - round(n * 90))
        return True

    def grab(self, rect=None):
        image = super().grab(rect)
        if self.slip:
            from miaosnap.render import to_bgr
            image = from_bgr(np.roll(to_bgr(image), -self.y, axis=0))
        return image


def run_across(p, monkeypatch):
    monkeypatch.setattr(LongShot, "mouse_inside", lambda self: True)
    tool = LongShot(QRect(50, 50, W, H), grab=p.grab, wheel=p.wheel)
    tool.show()
    tool.turn()
    tool.timer.stop()
    n = 0
    while (tool.auto or n < 2) and n < 300:
        tool.tick()
        n += 1
    return tool


@pytest.mark.parametrize("way", ["bar", "shift"])
def test_across_falls_back_to_another_way(way, monkeypatch):
    p = Picky(way)
    tool = run_across(p, monkeypatch)
    assert tool.note == "已到最右边" and tool.result.shape[1] == p.doc.shape[1]
    tool.close()


def test_across_gives_up_clearly(monkeypatch):
    tool = run_across(Picky("没有"), monkeypatch)
    assert "请拖动横向滚动条" in tool.note and tool.stitcher.length == W
    tool.close()


def test_shift_that_scrolls_down_is_undone(monkeypatch):
    p = Picky("没有", slip=True)
    tool = run_across(p, monkeypatch)
    assert "请拖动横向滚动条" in tool.note and p.y == 0  # 页面回到原位
    for _ in range(14):
        tool.tick()
    assert tool.stitcher.length == W
    tool.close()


def test_across_cursor_avoids_frozen_columns(monkeypatch):
    from miaosnap import recorder
    moved = []

    class Cursor:
        pos = staticmethod(lambda: QPoint(400, 260))
        setPos = staticmethod(lambda *a: moved.append(a))

    monkeypatch.setattr(recorder, "QCursor", Cursor)
    tool = LongShot(QRect(50, 50, W, H), grab=Wide(True).grab, wheel=lambda n, way="down": None)
    tool.show()
    assert moved == []
    tool.turn()
    assert moved == [(50 + W * 3 // 4, 50 + H * 3 // 5)]
    tool.close()


@pytest.fixture
def crop(monkeypatch):
    monkeypatch.setattr(LongEditor, "confirm_lose", lambda self: True)
    windows = []

    def make(across=False):
        doc = page(3000, 500)
        w = LongEditor(np.ascontiguousarray(doc.transpose(1, 0, 2)) if across else doc, across, 1.0)
        w.show()
        windows.append(w)
        return w, doc

    yield make
    for w in windows:
        try:
            w.close()
        except RuntimeError:
            pass  # 已经关闭


@pytest.mark.parametrize("across", [False, True])
def test_crop_delete_keep_undo(crop, across):
    w, doc = crop(across)
    s = w.strip
    assert s.zoom == 1.0 and not w.delete_btn.isEnabled()

    def at(v):
        return (v, 50) if across else (50, v)

    def now():
        return s.image.transpose(1, 0, 2) if across else s.image

    drag(s, at(500), at(900))
    a, b = s.range
    assert abs(a - 500) <= 1 and abs(b - 900) <= 1 and "选中" in w.status.text()
    drag(s, at(b), at(1000))  # 拖动边缘微调
    assert s.range[0] == a and abs(s.range[1] - 1000) <= 1
    a, b = s.range
    w.grab()
    QTest.keyClick(w, Qt.Key.Key_Delete)
    assert (now() == np.concatenate([doc[:a], doc[b:]])).all() and s.range is None
    drag(s, at(100), at(700))
    a, b = s.range
    w.keep_btn.click()
    assert len(now()) == b - a
    w.undo()
    w.undo()
    assert (now() == doc).all() and not w.undo_btn.isEnabled()
    s.range = (0, s.length)
    s.changed.emit()
    assert not w.delete_btn.isEnabled()  # 不能删光


def test_crop_finish_and_confirm(crop, monkeypatch):
    w, _ = crop()
    got = []
    w.finished.connect(lambda *a: got.append(a))
    monkeypatch.setattr(LongEditor, "confirm_lose", lambda self: False)
    w.close()
    assert w.isVisible()  # 没保存时先确认
    w.copy_btn.click()
    assert got[0][0] == "copy" and (got[0][1].width(), got[0][1].height()) == (500, 3000)


def test_controller_crop(isolated_home):
    c = Controller(Config())
    try:
        c.crop_long_shot(page(1200, 300), False, 1.0)
        w = c.long_editors[0]
        w.finish("pin")
        assert c.long_editors == [] and len(c.pins) == 1 and c.pins[0].image.height() == 1200
        c.close_pins()
    finally:
        c.tray.hide()


def test_delayed_capture(isolated_home):
    c = Controller(Config(delay_seconds=1))
    try:
        c.capture_later()
        assert c.countdown.isVisible() and c.session is None
        c.capture_later()  # 再按一次取消
        assert c.countdown is None and not c.delay_timer.isActive()
        c.capture_later()
        seen = []
        real = c.capture
        c.capture = lambda *a: (seen.append(c.countdown), real(*a))
        wait(lambda: c.session is not None, 3)
        assert seen == [None]  # 截图时倒计时已经消失
        c.session.close()
    finally:
        c.tray.hide()


def test_delay_setting(isolated_home):
    d = SettingsDialog(Config())
    d.delay.group.button(2).click()
    assert d.result_config().delay_seconds == 5
    d.hotkeys["hotkey_delay"].value = "F1"
    assert "重复" in d.problem()[1]
    assert QApplication.instance() is not None and QPoint(1, 1)
