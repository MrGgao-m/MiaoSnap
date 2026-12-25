"""屏幕录制的采集部分：画面、声音、键鼠。

画面边录边以近无损的 H.264 写到临时文件，鼠标和按键单独记录，
回放时再决定是否显示。所有时间都是去掉暂停之后的秒数。
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import home_dir, log

RATE = 48000
MAX_SECONDS = 3600


class Clock:
    """可以暂停的计时器。"""

    def __init__(self, now=time.perf_counter) -> None:
        self._now = now
        self._base = now()
        self._stopped: float | None = self._base

    @property
    def running(self) -> bool:
        return self._stopped is None

    def time(self) -> float:
        stopped = self._stopped
        return (self._now() if stopped is None else stopped) - self._base

    def start(self) -> None:
        if self._stopped is not None:
            self._base += self._now() - self._stopped
            self._stopped = None

    def pause(self) -> None:
        if self._stopped is None:
            self._stopped = self._now()


@dataclass
class Recording:
    folder: Path
    size: tuple[int, int]  # 像素
    fps: int
    scale: float  # 屏幕缩放比例，决定光标和文字画多大
    duration: float = 0.0
    times: list[float] = field(default_factory=list)  # 每个画面的开始时间，相同画面只存一份
    mouse: list[tuple[float, float, float]] = field(default_factory=list)  # 时间、x、y
    clicks: list[tuple[float, float, float, str]] = field(default_factory=list)
    keys: list[tuple[float, str]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def video(self) -> Path:
        return self.folder / "video.mkv"

    def audio(self, kind: str, start: int = 0, stop: int | None = None) -> np.ndarray:
        """int16 双声道的一段；没有录到时长度为 0。"""
        path = self.folder / f"{kind}.pcm"
        if not path.exists():
            return np.empty((0, 2), np.int16)
        count = -1 if stop is None else max(stop - start, 0) * 2
        data = np.fromfile(path, np.int16, count, offset=start * 4)
        return data[:len(data) // 2 * 2].reshape(-1, 2)

    def delete(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)


def work_dir() -> Path:
    return home_dir() / "recording"


def clean_leftovers() -> None:
    """程序启动时清掉上次异常退出留下的录制内容。"""
    shutil.rmtree(work_dir(), ignore_errors=True)


class VideoWriter:
    def __init__(self, path: Path, size: tuple[int, int], fps: int) -> None:
        from fractions import Fraction

        import av
        self.av = av
        self.container = av.open(str(path), "w")
        self.stream = self.container.add_stream("libx264", rate=fps)
        self.stream.width, self.stream.height = size
        self.stream.pix_fmt = "yuv444p"  # 不压缩色彩，彩色小字不发虚
        self.stream.codec_context.time_base = Fraction(1, 1000)
        self.stream.options = {"preset": "ultrafast", "crf": "8", "tune": "zerolatency", "g": str(fps)}
        self.last = -1

    def write(self, bgr: np.ndarray, t: float) -> None:
        frame = self.av.VideoFrame.from_ndarray(bgr, format="bgr24")
        self.last = max(self.last + 1, round(t * 1000))
        frame.pts = self.last
        frame.time_base = self.stream.codec_context.time_base
        self.container.mux(self.stream.encode(frame))

    def close(self) -> None:
        self.container.mux(self.stream.encode(None))
        self.container.close()


# ---- 各系统的采集方式 ----
class ScreenGrabber:
    """抓取桌面上的一块区域（物理像素）。必须在使用它的线程里创建。"""

    def __init__(self, left: int, top: int, width: int, height: int) -> None:
        import mss
        if sys.platform == "win32":
            try:
                import mss.windows.gdi as gdi
                gdi.CAPTUREBLT = 0  # 否则录制时系统鼠标会闪烁
            except (ImportError, AttributeError):
                pass
        self.sct = mss.mss()
        self.box = {"left": left, "top": top, "width": width, "height": height}

    def grab(self) -> np.ndarray:
        shot = self.sct.grab(self.box)
        return np.frombuffer(shot.raw, np.uint8).reshape(shot.height, shot.width, 4)[:, :, :3]

    def cursor(self) -> tuple[float, float] | None:
        if sys.platform != "win32":
            return None
        import ctypes
        from ctypes import wintypes
        p = wintypes.POINT()
        if not ctypes.windll.user32.GetCursorPos(ctypes.byref(p)):
            return None
        return p.x - self.box["left"], p.y - self.box["top"]

    def close(self) -> None:
        self.sct.close()


def load_soundcard():
    """在当前线程准备好声音组件。必须先导入再初始化 COM：
    soundcard 导入时自己会初始化，如果这个线程已经初始化过，它会当成错误。"""
    import soundcard
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.ole32.CoInitializeEx(None, 0)
    return soundcard


def open_audio(kind: str):
    """返回 (上下文管理器, 说明)。kind 为 system 或 mic。必须在录音线程里调用。"""
    sc = load_soundcard()
    if kind == "mic":
        device = sc.default_microphone()
    else:
        device = sc.get_microphone(str(sc.default_speaker().id), include_loopback=True)
    return device.recorder(RATE, channels=2, blocksize=2048)


MODIFIERS = {0x11: "Ctrl", 0x12: "Alt", 0x10: "Shift", 0x5B: "Win", 0x5C: "Win"}
BUTTONS = {0x01: "left", 0x02: "right", 0x04: "middle"}
KEY_NAMES = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x13: "Pause", 0x14: "CapsLock",
             0x1B: "Esc", 0x20: "Space", 0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home",
             0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓", 0x2C: "PrintScreen", 0x2D: "Insert",
             0x2E: "Delete", 0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/",
             0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'"}
KEY_NAMES.update({c: chr(c) for c in [*range(0x30, 0x3A), *range(0x41, 0x5B)]})
KEY_NAMES.update({0x60 + i: str(i) for i in range(10)})
KEY_NAMES.update({0x6A: "*", 0x6B: "+", 0x6D: "-", 0x6E: ".", 0x6F: "/"})
KEY_NAMES.update({0x70 + i: f"F{i + 1}" for i in range(12)})


class KeyTracker:
    """把按下的键码集合变成要显示的文字。"""

    def __init__(self) -> None:
        self.down: set[int] = set()

    def update(self, down: set[int]) -> list[str]:
        fresh = down - self.down
        self.down = down
        mods = list(dict.fromkeys(name for code, name in MODIFIERS.items() if code in down))
        out = []
        for code in sorted(fresh & KEY_NAMES.keys()):
            name = KEY_NAMES[code]
            if not mods and len(name) == 1:
                out.append(name.lower())
            elif mods == ["Shift"] and name.isalpha() and len(name) == 1:
                out.append(name)
            else:
                out.append(" + ".join([*mods, name]))
        return out


def pressed_keys() -> set[int]:
    """当前按下的键和鼠标按钮，只在 Windows 上有效。"""
    if sys.platform != "win32":
        return set()
    import ctypes
    state = ctypes.windll.user32.GetAsyncKeyState
    return {code for code in (*BUTTONS, *MODIFIERS, *KEY_NAMES) if state(code) & 0x8001}


class RecordSession:
    """一次录制。start 之后各线程自己运行，pause 可以反复切换，stop 返回录制结果。"""

    def __init__(self, grabber, scale: float, fps: int = 24, system: bool = False, mic: bool = False,
                 mouse: bool = True, keys: bool = False, audio_source=open_audio,
                 pressed=pressed_keys, clock: Clock | None = None) -> None:
        self.grabber, self.scale, self.fps = grabber, scale, fps
        self.kinds = [k for k, on in (("system", system), ("mic", mic)) if on]
        self.with_mouse, self.with_keys = mouse, keys
        self.audio_source, self.pressed = audio_source, pressed
        self.clock = clock or Clock()
        work_dir().mkdir(parents=True, exist_ok=True)
        self.rec = Recording(Path(tempfile.mkdtemp(prefix="rec_", dir=work_dir())), (0, 0), fps, scale)
        self.grabs = 0  # 实际抓取次数，用来判断帧率够不够
        self.failed = ""  # 画面无法录制时的原因
        self._quit = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        jobs = [(self._capture, ())] + [(self._record_audio, (k,)) for k in self.kinds]
        if self.with_mouse or self.with_keys:
            jobs.append((self._watch_input, ()))
        self.clock.start()
        for fn, args in jobs:
            t = threading.Thread(target=fn, args=args, daemon=True)
            t.start()
            self._threads.append(t)

    def pause(self, on: bool) -> None:
        self.clock.pause() if on else self.clock.start()

    def stop(self) -> Recording:
        self.clock.pause()
        self._quit.set()
        for t in self._threads:
            t.join(10)
        self.rec.duration = max(self.clock.time(), 0.05)
        log.info("录制结束：%dx%d，%.1f 秒，抓取 %d 次，%d 个不同画面，%d fps，声音 %s", *self.rec.size, self.rec.duration,
                 self.grabs, len(self.rec.times), self.fps, self.kinds)
        return self.rec

    def discard(self) -> None:
        self.stop()
        self.rec.delete()

    # ---- 线程 ----
    def _capture(self) -> None:
        writer = source = None
        previous = None
        try:
            source = self.grabber()
            step, due = 1 / self.fps, 0.0
            while not self._quit.is_set():
                now = self.clock.time()
                if not self.clock.running or now < due:
                    self._quit.wait(0.02 if not self.clock.running else min(due - now, 0.02))
                    continue
                due = max(due + step, now)  # 跟不上时丢帧，不追赶
                frame = source.grab()
                self.grabs += 1
                at = source.cursor() if self.with_mouse else None
                if not self.clock.running:
                    continue
                h, w = frame.shape[:2]
                frame = frame[:h // 2 * 2, :w // 2 * 2]  # 视频编码要求偶数边长
                if writer is None:
                    self.rec.size = (frame.shape[1], frame.shape[0])
                    writer = VideoWriter(self.rec.video, self.rec.size, self.fps)
                    now = 0.0
                if at and (not self.rec.mouse or self.rec.mouse[-1][1:] != at):
                    self.rec.mouse.append((now, *at))
                if previous is None or not np.array_equal(previous, frame):
                    previous = np.ascontiguousarray(frame).copy()
                    writer.write(previous, now)
                    self.rec.times.append(writer.last / 1000)
        except Exception as e:
            log.exception("录制画面失败")
            self.failed = f"录制画面失败：{type(e).__name__}"
        finally:
            for item in (writer, source):
                if item is not None:
                    try:
                        item.close()
                    except Exception:
                        log.exception("录制收尾失败")

    def _record_audio(self, kind: str) -> None:
        name = {"system": "系统声音", "mic": "麦克风"}[kind]
        written = 0
        try:
            with open(self.rec.folder / f"{kind}.pcm", "wb") as f, self.audio_source(kind) as source:
                while not self._quit.is_set():
                    data = source.record(RATE // 20)
                    if not self.clock.running or not len(data):
                        continue  # 暂停时丢弃，但要继续读，避免缓冲区积压；没有数据时后面会补静音
                    data = np.asarray(data, np.float32).reshape(len(data), -1)
                    data = data[:, :2] if data.shape[1] >= 2 else np.repeat(data, 2, axis=1)
                    expected = int(self.clock.time() * RATE)
                    gap = expected - written - len(data)
                    if gap > RATE // 8:  # 设备启动慢或中途断流，补静音保持同步
                        f.write(bytes(gap * 4))
                        written += gap
                    elif gap < -RATE // 8:
                        continue
                    f.write((np.clip(data, -1, 1) * 32767).astype(np.int16).tobytes())
                    written += len(data)
        except Exception:
            log.exception("%s录制失败", name)
            self.rec.problems.append(f"没有录到{name}，请检查设备")

    def _watch_input(self) -> None:
        # 轮询而不用系统钩子：钩子处理慢了会拖慢全系统的键鼠
        tracker = KeyTracker()
        try:
            self.pressed()  # 清掉开始之前的按键记录
            tracker.down = self.pressed()
            while not self._quit.wait(0.008):
                before, down = tracker.down, self.pressed()
                names = tracker.update(down)
                if not self.clock.running:
                    continue
                now = self.clock.time()
                if self.with_mouse and self.rec.mouse:
                    for code in BUTTONS.keys() & (down - before):
                        self.rec.clicks.append((now, *self.rec.mouse[-1][1:], BUTTONS[code]))
                if self.with_keys:
                    self.rec.keys.extend((now, n) for n in names)
        except Exception:
            log.exception("键鼠记录失败")
