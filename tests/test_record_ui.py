import time

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QToolButton
from test_record_core import FakeScreen, Tone
from test_ui import LEFT, NONE, drag, wait

from miaosnap.app import Controller
from miaosnap.config import Config
from miaosnap.record_core import RecordSession
from miaosnap.record_editor import RecordEditor
from miaosnap.recorder import ScreenRecorder

pytestmark = pytest.mark.usefixtures("app")


def fake_session(**kw):
    def make():
        return RecordSession(FakeScreen, 1.0, 24, True, False, True, True,
                             audio_source=lambda k: Tone(440), pressed=set, **kw)
    return make


@pytest.fixture
def editor(isolated_home, monkeypatch):
    s = fake_session()()
    s.start()
    time.sleep(1.0)
    rec = s.stop()
    rec.clicks.append((0.3, 100.0, 80.0, "left"))
    rec.keys += [(0.2, "h"), (0.3, "i")]
    e = RecordEditor(rec, Config())
    monkeypatch.setattr(e.player, "play", lambda *a: None)
    e.show()
    yield e
    e.exported, e.exporting = True, False
    folder = rec.folder
    e.close()
    assert not folder.exists()


def test_recorder_states(isolated_home):
    cfg = Config(record_delay=1)
    tool = ScreenRecorder(QRect(100, 100, 320, 200), cfg, session=fake_session())
    got = []
    tool.recorded.connect(got.append)
    tool.show()
    assert tool.options.isVisible() and not tool.stop_btn.isVisible()
    chosen = next(b for b in tool.options.findChildren(QToolButton) if b.text() == "24")
    other = next(b for b in tool.options.findChildren(QToolButton) if b.text() == "30")
    colors = [b.grab().toImage().pixelColor(5, b.height() // 2).name() for b in (chosen, other)]
    assert chosen.isChecked() and colors[0] == "#ffffff" != colors[1]  # 当前帧率有高亮
    tool.toggles["record_mic"][0].click()
    assert cfg.record_mic
    tool.start()
    assert tool.countdown.isVisible() and tool.session is None and not tool.options.isVisible()
    wait(lambda: tool.session is not None)
    assert not tool.countdown.isVisible() and tool.stop_btn.isVisible()
    QTest.qWait(300)
    tool.toggle_pause()
    assert "已暂停" in tool.panel.label.text()
    frozen = tool.session.clock.time()
    QTest.qWait(200)
    assert tool.session.clock.time() == frozen
    tool.toggle_pause()
    cfg.record_delay = 0
    first = tool.session.rec.folder
    tool.restart()
    assert not first.exists() and tool.session.clock.time() < 0.2
    QTest.qWait(400)
    tool.cancel()  # 第一次只是提醒
    assert tool.session and "再点一次" in tool.panel.label.text()
    tool.stop()
    assert len(got) == 1 and got[0].duration > 0.3 and tool.done
    got[0].delete()


def test_recorder_cancel_and_failure(isolated_home):
    tool = ScreenRecorder(QRect(0, 0, 320, 200), Config(), session=fake_session())
    tool.show()
    tool.start()
    folder = tool.session.rec.folder
    tool.cancel()
    tool.cancel()
    assert tool.done and not folder.exists()

    class Broken(FakeScreen):
        def grab(self):
            raise OSError("x")

    tool = ScreenRecorder(QRect(0, 0, 320, 200), Config(),
                          session=lambda: RecordSession(Broken, 1.0, 24, pressed=set))
    tool.show()
    tool.start()
    wait(lambda: "失败" in tool.panel.label.text())
    tool.stop()
    assert not tool.done and tool.start_btn.isVisible() and "失败" in tool.panel.label.text()
    tool.cancel()
    assert tool.done


def test_editor_preview_trim_crop(editor):
    line = editor.line
    drag(line, (int(line.x_of(0)) - 4, 20), (int(line.x_of(0.3)), 20))
    assert 0.25 < line.start < 0.35 and line.pos == line.start
    drag(line, (int(line.x_of(line.end)) + 4, 20), (int(line.x_of(0.8)), 20))
    assert 0.7 < line.end < 0.9
    editor.speed.setValue(6)
    assert editor.edit().speed == 2.0 and abs(editor.edit().seconds - (line.end - line.start) / 2) < 1e-6
    editor.crop_btn.click()
    c = editor.canvas
    box = c.to_view(c.crop)
    drag(c, (int(box.left()), int(box.center().y())), (int(box.left() + box.width() / 4), int(box.center().y())))
    assert 70 < c.crop.left() < 90 and c.crop.right() == 319
    editor.crop_btn.click()
    assert editor.canvas.done.width() == c.crop.width() and "导出 " in editor.status.text()
    editor.grab()


def test_editor_play_and_keys(editor):
    QTest.keyClick(editor, Qt.Key.Key_Space)
    assert editor.playing
    QTest.qWait(300)
    assert editor.line.pos > 0.15
    wait(lambda: not editor.playing)
    assert editor.line.pos == editor.line.end
    editor.toggle_play()  # 播完再点从头开始
    assert editor.line.pos < 0.2
    editor.toggle_play()
    at = editor.line.pos
    QTest.keyClick(editor, Qt.Key.Key_Right)
    assert abs(editor.line.pos - at - 1 / 24) < 1e-6


def test_editor_export_save_copy_cancel(editor, tmp_path, monkeypatch):
    out = tmp_path / "片段"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(out), ""))
    folders = []
    editor.saved_folder.connect(folders.append)
    editor.save()
    assert editor.exporting and editor.cancel_btn.isVisible() and not editor.save_btn.isVisible()
    editor.close()  # 导出中不能关闭
    assert editor.isVisible()
    wait(lambda: not editor.exporting, 20)
    assert (tmp_path / "片段.mp4").stat().st_size > 1000 and "已保存" in editor.status.text()
    assert folders == [str(tmp_path)]
    editor.format.group.button(1).click()
    assert "不含声音" in editor.status.text()
    editor.copy()
    wait(lambda: not editor.exporting, 20)
    urls = QApplication.clipboard().mimeData().urls()
    assert len(urls) == 1 and urls[0].toLocalFile().endswith(".gif")
    assert Config.load().record_format == "gif"
    editor.copy()
    editor.cancel_export()
    wait(lambda: not editor.exporting, 20)
    assert "已取消" in editor.status.text()


def test_editor_asks_before_losing(editor, monkeypatch):
    monkeypatch.setattr(editor, "confirm_lose", lambda: False)
    editor.close()
    assert editor.isVisible() and editor.rec.folder.exists()
    monkeypatch.undo()


def test_controller_record_to_editor_and_again(isolated_home, monkeypatch):
    c = Controller(Config())
    real = c.make_recorder

    def make(rect):
        tool = real(rect)
        tool.make_session = fake_session()
        return tool

    monkeypatch.setattr(c, "make_recorder", make)
    c.start_recorder("record", QRect(10, 10, 320, 200))
    tool = c.recorder
    wait(lambda: tool.panel.isVisible())
    tool.start()
    QTest.qWait(400)
    tool.stop()
    assert c.recorder is None and c.editor is not None
    messages = []
    monkeypatch.setattr(c, "notify", messages.append)
    c.start_recorder("record", QRect(10, 10, 320, 200))
    assert c.recorder is None and messages
    c.editor.exported = True
    c.editor._again()
    assert c.editor is None and c.recorder is not None
    c.recorder.close()
    c.tray.hide()


def test_recorder_format_and_direct_save(isolated_home):
    cfg = Config()
    tool = ScreenRecorder(QRect(100, 100, 320, 200), cfg, session=fake_session())
    tool.show()
    gif = next(b for b in tool.options.findChildren(QToolButton) if b.text().startswith("GIF"))
    gif.click()
    assert cfg.record_format == "gif"
    assert not tool.toggles["record_system"][0].isEnabled() and tool.toggles["record_mouse"][0].isEnabled()
    cfg.record_mic = True
    session = tool._session()
    assert not session.rec.audio("mic", 0, 1).size  # 动图不录声音
    session.rec.delete()
    got = []
    tool.recorded.connect(lambda rec: got.append((rec, tool.save_after)))
    tool.start()
    assert tool.save_btn.isVisible() and tool.stop_btn.isVisible()
    QTest.qWait(400)
    tool.save_btn.click()
    assert got[0][1] is True
    got[0][0].delete()


def test_editor_fits_small_screen(editor):
    class Screen:
        def availableGeometry(self):
            return QRect(0, 0, 1280, 680)  # 1080p 屏幕、150% 缩放

    editor.fit(Screen())
    QTest.qWait(50)
    assert editor.height() <= 624 and editor.width() <= 1248 and editor.y() >= 30
    bottom = editor.save_btn.mapTo(editor, QPoint(0, editor.save_btn.height())).y()
    assert editor.save_btn.isVisible() and bottom <= editor.height()
    assert editor.minimumSizeHint().width() <= 940 and editor.minimumSizeHint().height() <= 480


def test_editor_save_as_other_format(editor, tmp_path, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "a.mp4"), "GIF (*.gif)"))
    (tmp_path / "a.gif").write_bytes(b"old")
    editor.save()
    wait(lambda: not editor.exporting, 20)
    assert (tmp_path / "a.gif").read_bytes() == b"old"  # 没有确认过的文件不覆盖
    assert (tmp_path / "a (1).gif").read_bytes()[:3] == b"GIF"
    assert "GIF" in editor.save_btn.text()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "b.webp"), "GIF (*.gif)"))
    editor.save()
    wait(lambda: not editor.exporting, 20)
    assert (tmp_path / "b.webp").read_bytes()[:4] == b"RIFF"


def test_open_editor_failure_is_reported(isolated_home, monkeypatch):
    import miaosnap.record_editor as module
    from miaosnap import app as app_module
    messages = []
    monkeypatch.setattr(app_module.QMessageBox, "warning", lambda *a: messages.append(a[2]))
    monkeypatch.setattr(module, "RecordEditor", lambda *a: 1 / 0)
    s = fake_session()()
    s.start()
    time.sleep(0.4)
    rec = s.stop()
    c = Controller(Config())
    c.open_editor(rec, QRect(0, 0, 10, 10))
    assert c.editor is None and str(rec.folder) in messages[0] and rec.video.exists()
    rec.delete()
    c.tray.hide()


@pytest.mark.parametrize("width", [321, 322, 330, 402, 641, 1000, 1366])
def test_any_region_width_opens_and_exports(isolated_home, tmp_path, width):
    """宽度不对齐时，解码出来的画面每行带填充。"""
    import numpy as np

    from miaosnap.record_render import Edit, export

    class Screen(FakeScreen):
        n = 0

        def grab(self):
            self.n += 1
            f = np.full((203, width, 4), 230, np.uint8)[:, :, :3]
            f[:, :20] = (0, 0, 255)
            f[self.n % 100, 50:90] = 0
            return f

    s = RecordSession(Screen, 1.5, 24, pressed=set)
    s.start()
    time.sleep(0.4)
    rec = s.stop()
    e = RecordEditor(rec, Config())
    assert rec.size == (width // 2 * 2, 202) and e.canvas.done.width() == rec.size[0]
    for y in (120, 200):  # 每一行都没有错位
        assert e.canvas.done.pixelColor(5, y).red() > 200 > 60 > e.canvas.done.pixelColor(5, y).green()
        assert e.canvas.done.pixelColor(rec.size[0] - 3, y).green() > 200
    e.canvas.cropping = True
    e.refresh()
    for kind in ("mp4", "gif", "webp"):
        export(rec, Edit(0, rec.duration, crop=QRect(3, 5, width // 2 + 1, 101)), str(tmp_path / f"a.{kind}"), kind)
        assert (tmp_path / f"a.{kind}").stat().st_size > 300
    e.exported = True
    e.close()
