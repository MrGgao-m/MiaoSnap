import time

import av
import numpy as np
import pytest
from PySide6.QtCore import QRect

from miaosnap.annotate import Watermark
from miaosnap.record_core import RATE, Clock, KeyTracker, RecordSession
from miaosnap.record_render import (Cancelled, Composer, Edit, FrameReader, export, group_keys, mix_audio,
                                     output_size, stretch)

pytestmark = pytest.mark.usefixtures("app")
W, H = 321, 201  # 故意用奇数


class FakeScreen:
    """白底，有一个红块每秒右移 100 像素。"""

    def __init__(self, clock=None):
        self.t0 = time.perf_counter()

    def grab(self):
        f = np.full((H, W, 3), 255, np.uint8)
        x = int((time.perf_counter() - self.t0) * 100) // 10 * 10 % 280
        f[50:90, x:x + 40] = (0, 0, 220)
        return f

    def cursor(self):
        return 150.0, 120.0

    def close(self):
        pass


class Tone:
    def __init__(self, freq):
        self.freq, self.n = freq, 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def record(self, n):
        time.sleep(n / RATE)
        x = np.sin(2 * np.pi * self.freq * (np.arange(self.n, self.n + n) / RATE)) * 0.3
        self.n += n
        return np.stack([x, x], 1)


@pytest.fixture(scope="module")
def rec(tmp_path_factory):
    import os
    os.environ["MIAOSNAP_HOME"] = str(tmp_path_factory.mktemp("rec"))
    state = {"down": set()}
    s = RecordSession(FakeScreen, 1.0, 24, True, True, True, True,
                      audio_source=lambda k: Tone(440 if k == "system" else 1000), pressed=lambda: state["down"])
    s.start()
    time.sleep(0.8)
    state["down"] = {0x01}
    time.sleep(0.05)
    state["down"] = {0x11, 0x43}
    time.sleep(0.15)
    state["down"] = set()
    s.pause(True)
    time.sleep(0.7)
    s.pause(False)
    time.sleep(1.0)
    r = s.stop()
    assert s.failed == "" and r.problems == []
    yield r
    r.delete()
    assert not r.folder.exists()


def test_recording_excludes_pause(rec):
    assert 1.9 < rec.duration < 2.3
    assert rec.size == (320, 200)
    assert rec.times[0] == 0 and rec.times == sorted(rec.times) and len(rec.times) > 10
    for kind in ("system", "mic"):
        assert abs(len(rec.audio(kind)) / RATE - rec.duration) < 0.25
    assert [c[3] for c in rec.clicks] == ["left"] and rec.clicks[0][1:3] == (150.0, 120.0)
    assert [k for _, k in rec.keys] == ["Ctrl + C"]


def test_reader_random_access_matches_sequential(rec):
    a, b = FrameReader(rec), FrameReader(rec)
    ts = [i * rec.duration / 12 for i in range(12)]
    frames = [a.at(t).copy() for t in ts]
    for i in (7, 2, 11, 0, 5, 11):
        assert np.array_equal(b.at(ts[i]), frames[i])
    assert np.abs(frames[0][10, 10].astype(int) - 255).max() <= 3
    a.close(), b.close()


def probe(path):
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        frames = [f for f in c.decode(v)]
        info = {"size": (v.width, v.height), "n": len(frames), "end": float(frames[-1].time or 0), "first": frames[0]}
    with av.open(str(path)) as c:
        if c.streams.audio:
            info["audio"] = np.concatenate([f.to_ndarray() for f in c.decode(c.streams.audio[0])], axis=1)
    return info


def test_export_mp4_trim_speed_crop_audio(rec, tmp_path):
    e = Edit(0.5, 1.5, speed=2.0, crop=QRect(10, 20, 200, 120), mic_volume=0)
    out = tmp_path / "a.mp4"
    seen = []
    export(rec, e, str(out), "mp4", "medium", None, lambda x: seen.append(x) or True)
    i = probe(out)
    assert i["size"] == (200, 120) and i["n"] == 12 and seen[-1] == 1.0
    sound = i["audio"][0]
    assert abs(len(sound) / RATE - 0.5) < 0.08
    freq = np.argmax(np.abs(np.fft.rfft(sound))) * RATE / len(sound)
    assert abs(freq - 440) < 15  # 加速后音调不变，麦克风已静音
    assert not (tmp_path / "a.mp4.part").exists()


@pytest.mark.parametrize("kind", ["gif", "webp"])
def test_export_animation(rec, tmp_path, kind):
    from PIL import Image
    out = tmp_path / f"a.{kind}"
    export(rec, Edit(0, 1.0, size=0.5), str(out), kind, "high")
    with Image.open(out) as im:
        assert im.size == (160, 100) and im.n_frames > 5
        total = 0
        for n in range(im.n_frames):
            im.seek(n)
            im.load()
            total += im.info["duration"]
        assert abs(total - 1000) <= 60
        assert im.convert("RGB").getpixel((5, 95))[1] > 245


def test_cancel_leaves_nothing(rec, tmp_path):
    out = tmp_path / "x.mp4"
    with pytest.raises(Cancelled):
        export(rec, Edit(0, 1), str(out), "mp4", progress=lambda x: x < 0.3)
    assert list(tmp_path.iterdir()) == []


def test_effects_drawn_only_when_enabled(rec):
    reader, c = FrameReader(rec), Composer(rec)
    t = rec.clicks[0][0] + 0.1
    off = dict(cursor=False, clicks=False, keys=False)
    plain = c.draw(reader.at(t), Edit(0, 2, **off), t)
    for change in ({"cursor": True}, {"clicks": True}, {"progress": "bar"}, {"progress": "text"}):
        assert c.draw(reader.at(t), Edit(0, 2, **{**off, **change}), t) != plain
    tk = rec.keys[0][0] + 0.1
    base = c.draw(reader.at(tk), Edit(0, 2, **off), tk)
    assert c.draw(reader.at(tk), Edit(0, 2, **{**off, "keys": True}), tk) != base
    marked = Composer(rec, Watermark(True, "水印")).draw(reader.at(t), Edit(0, 2, **off), t)
    assert marked != plain
    reader.close()


def test_audio_device_failure_keeps_video():
    def broken(_kind):
        raise RuntimeError("no device")

    s = RecordSession(FakeScreen, 1.0, 10, mic=True, audio_source=broken, pressed=set)
    s.start()
    time.sleep(0.4)
    r = s.stop()
    assert r.problems == ["没有录到麦克风，请检查设备"] and len(r.times) >= 1 and len(mix_audio(r, Edit(0, 0.3))) == 0
    s.discard()


def test_key_names_and_groups():
    k = KeyTracker()
    assert k.update({0x41}) == ["a"] and k.update({0x41}) == []
    assert k.update({0x10, 0x42}) == ["B"]
    assert k.update({0x11}) == [] and k.update({0x11, 0x10, 0x53}) == ["Ctrl + Shift + S"]
    assert k.update(set()) == [] and k.update({0x0D}) == ["Enter"]
    keys = [(0, "h"), (0.2, "i"), (0.4, "Enter"), (0.5, "a"), (3, "b"), (3.1, "Ctrl + C"), (3.2, "x")]
    assert [g[2] for g in group_keys(keys)] == ["hi", "Enter", "a", "b", "Ctrl + C", "x"]


@pytest.mark.parametrize("speed", [0.2, 0.75, 1.5, 2.0])
def test_stretch_length(speed):
    tone = (np.sin(np.arange(RATE) * 2 * np.pi * 440 / RATE) * 9000).astype(np.int16)
    out = stretch(np.stack([tone, tone], 1), speed)
    assert abs(len(out) / RATE - 1 / speed) < 0.12 / min(speed, 1)


def test_clock():
    now = {"t": 5.0}
    c = Clock(lambda: now["t"])
    assert c.time() == 0
    c.start()
    now["t"] = 7
    c.pause()
    now["t"] = 100
    assert c.time() == 2
    c.start()
    now["t"] = 101
    assert c.time() == 3


def test_output_size_is_even(rec):
    assert output_size(rec, Edit(0, 1, crop=QRect(0, 0, 101, 55), size=0.75)).width() % 2 == 0


def test_empty_audio_blocks_do_not_stop_recording(isolated_home):
    class Gaps(Tone):
        n = 0

        def record(self, count):
            self.n += 1
            if self.n % 3 == 1:
                time.sleep(0.02)
                return np.zeros((0, 2), np.float32)
            return super().record(count)

    s = RecordSession(FakeScreen, 1.0, 24, True, audio_source=lambda k: Gaps(440), pressed=set)
    s.start()
    time.sleep(0.8)
    rec = s.stop()
    assert not rec.problems and np.abs(rec.audio("system")).max() > 1000
    rec.delete()


def test_soundcard_is_imported_before_com_init(monkeypatch, tmp_path):
    """顺序反了会导致 Windows 上完全录不到声音。"""
    import ctypes
    import sys
    from types import SimpleNamespace

    from miaosnap import record_core
    calls = []
    ole = SimpleNamespace(CoInitializeEx=lambda *a: calls.append("init"))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(ole32=ole, calls=calls), raising=False)
    (tmp_path / "soundcard.py").write_text("import ctypes\nctypes.windll.calls.append('import')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, "soundcard", raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    record_core.load_soundcard()
    monkeypatch.undo()
    sys.modules.pop("soundcard", None)
    assert calls == ["import", "init"]
