"""录制内容的回放和导出：取画面、画光标和按键、变速、编码。"""
from __future__ import annotations

import os
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen, QPolygonF

from .annotate import Watermark
from .record_core import RATE, Recording

SPEEDS = (0.2, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
QUALITY = {"mp4": {"high": 18, "medium": 23, "low": 29}, "webp": {"high": 90, "medium": 75, "low": 50},
           "gif": {"high": 256, "medium": 128, "low": 64}}
CLICK_SECONDS, KEY_SECONDS, JOIN_SECONDS = 0.45, 1.5, 1.0
CLICK_COLORS = {"left": "#1a7fe8", "right": "#e5343d", "middle": "#2bb24c"}
ARROW = ((0, 0), (0, 16), (4, 12.5), (6.5, 18), (9, 17), (6.5, 11.5), (11.5, 11.5))


class Cancelled(Exception):
    pass


@dataclass
class Edit:
    start: float
    end: float
    speed: float = 1.0
    crop: QRect | None = None  # 录制画面的像素坐标
    cursor: bool = True
    cursor_scale: float = 1.0
    clicks: bool = True
    keys: bool = True
    key_scale: float = 1.0
    progress: str = "none"  # none | bar | text
    system_volume: float = 1.0
    mic_volume: float = 1.0
    size: float = 1.0  # 导出尺寸比例

    @property
    def seconds(self) -> float:
        return max(self.end - self.start, 0.01) / self.speed


class FrameReader:
    """按时间取画面。顺序读取时连续解码，跳转时从最近的关键帧开始。"""

    def __init__(self, rec: Recording) -> None:
        import av
        self.rec = rec
        self.container = av.open(str(rec.video))
        self.stream = self.container.streams.video[0]
        self.stream.thread_type = "AUTO"
        self.frames = None
        self.index = -1
        self.image: np.ndarray | None = None

    def at(self, t: float) -> np.ndarray:
        want = max(0, bisect_right(self.rec.times, t + 1e-6) - 1)
        if want == self.index:
            return self.image
        if self.frames is None or want < self.index or want > self.index + self.rec.fps:
            self.container.seek(int(self.rec.times[want] / self.stream.time_base), stream=self.stream)
            self.frames = self.container.decode(self.stream)
        target = self.rec.times[want]
        for frame in self.frames:
            if frame.time is not None and frame.time >= target - 0.0006:
                # 宽度不对齐时返回的数组每行带填充，QImage 只接受连续内存
                self.image, self.index = np.ascontiguousarray(frame.to_ndarray(format="bgr24")), want
                break
        else:
            self.frames = None  # 读到末尾，下次重新定位
        if self.image is None:
            raise ValueError("录制文件里没有画面")
        return self.image

    def close(self) -> None:
        self.container.close()


def group_keys(keys: list[tuple[float, str]], merge: bool = True) -> list[tuple[float, float, str]]:
    """连续输入的字符合并成一段；返回 (开始, 最后一次按键, 文字)。"""
    out: list[tuple[float, float, str]] = []
    for t, name in keys:
        if merge and out and len(name) == 1 and t - out[-1][1] <= JOIN_SECONDS \
                and " " not in out[-1][2] and out[-1][2].isprintable() and out[-1][2] not in LONG_NAMES:
            first, _, text = out[-1]
            out[-1] = (first, t, (text + name)[-24:])
        else:
            out.append((t, t, name))
    return out


LONG_NAMES = {"Backspace", "Tab", "Enter", "Pause", "CapsLock", "Esc", "Space", "PageUp", "PageDown",
              "End", "Home", "PrintScreen", "Insert", "Delete", *(f"F{i}" for i in range(1, 13))}


class Composer:
    """把某一时刻的画面和各种效果合成到一起。预览和导出用同一份代码，所见即所得。"""

    def __init__(self, rec: Recording, mark: Watermark | None = None) -> None:
        self.rec = rec
        self.mark = mark
        self.groups = group_keys(rec.keys)
        self._mark_image: QImage | None = None
        self.mouse_times = [m[0] for m in rec.mouse]

    def area(self, edit: Edit) -> QRect:
        full = QRect(0, 0, *self.rec.size)
        return edit.crop.intersected(full) if edit.crop else full

    def draw(self, bgr: np.ndarray, edit: Edit, t: float) -> QImage:
        h, w = bgr.shape[:2]
        area = self.area(edit)
        image = QImage(bgr.data, w, h, w * 3, QImage.Format.Format_BGR888).copy(area).convertToFormat(
            QImage.Format.Format_RGB32)
        unit = self.rec.scale
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.save()
        p.translate(-area.topLeft())
        if edit.clicks:
            for at, x, y, button in self.rec.clicks:
                if 0 <= t - at < CLICK_SECONDS:
                    k = (t - at) / CLICK_SECONDS
                    color = QColor(CLICK_COLORS[button])
                    color.setAlphaF(1 - k)
                    p.setPen(QPen(color, 3 * unit))
                    fill = QColor(color)
                    fill.setAlphaF((1 - k) * 0.3)
                    p.setBrush(fill)
                    r = (8 + 18 * k) * unit
                    p.drawEllipse(QPointF(x, y), r, r)
        if edit.cursor and self.rec.mouse:
            _, x, y = self.rec.mouse[max(0, bisect_right(self.mouse_times, t) - 1)]
            p.translate(x, y)
            p.scale(unit * edit.cursor_scale, unit * edit.cursor_scale)
            p.setPen(QPen(QColor("black"), 1))
            p.setBrush(QColor("white"))
            p.drawPolygon(QPolygonF([QPointF(*q) for q in ARROW]))
        p.restore()
        size = image.size()
        if edit.keys:
            self._draw_keys(p, size, edit, t)
        if self.mark:
            if self._mark_image is None or self._mark_image.size() != size:
                self._mark_image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
                self._mark_image.fill(Qt.GlobalColor.transparent)
                q = QPainter(self._mark_image)
                q.scale(unit, unit)
                self.mark.draw(q, QRectF(0, 0, size.width() / unit, size.height() / unit))
                q.end()
            p.drawImage(0, 0, self._mark_image)
        if edit.progress != "none":
            self._draw_progress(p, size, edit, t)
        p.end()
        return image

    def _label(self, p: QPainter, text: str, pixel: float, center: QPointF, alpha: float = 1.0) -> None:
        font = QFont()
        font.setPixelSize(max(8, round(pixel)))
        p.setFont(font)
        m = QFontMetricsF(font)
        w, h = m.horizontalAdvance(text) + pixel * 1.2, pixel * 1.9
        box = QRectF(center.x() - w / 2, center.y() - h / 2, w, h)
        p.setOpacity(alpha)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 185))
        p.drawRoundedRect(box, pixel * 0.35, pixel * 0.35)
        p.setPen(QColor("white"))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
        p.setOpacity(1)

    def _draw_keys(self, p: QPainter, size: QSize, edit: Edit, t: float) -> None:
        shown = [g for g in self.groups if g[0] <= t < g[1] + KEY_SECONDS][-1:]
        for first, last, text in shown:
            if t < last:  # 还在输入，只显示到当前时刻为止的字符
                done = sum(1 for at, _ in self.rec.keys if first <= at <= t)
                text = text[:max(done, 1)]
            pixel = 22 * self.rec.scale * edit.key_scale
            alpha = min(1.0, (last + KEY_SECONDS - t) / 0.3)
            self._label(p, text, pixel, QPointF(size.width() / 2, size.height() - pixel * 1.8), max(alpha, 0))

    def _draw_progress(self, p: QPainter, size: QSize, edit: Edit, t: float) -> None:
        unit = self.rec.scale
        if edit.progress == "bar":
            done = min(max((t - edit.start) / max(edit.end - edit.start, 0.01), 0), 1)
            h = max(3.0, 4 * unit)
            p.fillRect(QRectF(0, size.height() - h, size.width(), h), QColor(0, 0, 0, 80))
            p.fillRect(QRectF(0, size.height() - h, size.width() * done, h), QColor("#1a7fe8"))
        else:
            left = max(0.0, (edit.end - t) / edit.speed)
            self._label(p, f"{int(left) // 60:02d}:{int(left) % 60:02d}", 14 * unit,
                        QPointF(size.width() - 36 * unit, 22 * unit))


# ---- 声音 ----
def stretch(audio: np.ndarray, speed: float) -> np.ndarray:
    """变速不变调。输入输出都是 int16 双声道。"""
    if speed == 1.0 or not len(audio):
        return audio
    import av
    factors, rest = [], speed
    while rest < 0.5:  # 单个滤镜最慢 0.5 倍，更慢就串联
        factors.append(0.5)
        rest /= 0.5
    factors.append(rest)
    graph = av.filter.Graph()
    chain = [graph.add_abuffer(format="s16", sample_rate=RATE, layout="stereo", time_base=Fraction(1, RATE))]
    chain += [graph.add("atempo", f"{f:.6f}") for f in factors]
    chain += [graph.add("aformat", f"sample_fmts=s16:sample_rates={RATE}:channel_layouts=stereo"),
              graph.add("abuffersink")]
    for a, b in zip(chain, chain[1:]):
        a.link_to(b)
    graph.configure()
    out = []

    def drain() -> None:
        while True:
            try:
                out.append(chain[-1].pull().to_ndarray().reshape(-1, 2))
            except (av.error.BlockingIOError, av.error.EOFError):
                return

    for i in range(0, len(audio), RATE):
        part = np.ascontiguousarray(audio[i:i + RATE])
        frame = av.AudioFrame.from_ndarray(part.reshape(1, -1), format="s16", layout="stereo")
        frame.sample_rate, frame.pts, frame.time_base = RATE, i, Fraction(1, RATE)
        chain[0].push(frame)
        drain()
    chain[0].push(None)
    drain()
    return np.concatenate(out) if out else audio[:0]


def mix_audio(rec: Recording, edit: Edit) -> np.ndarray:
    """剪辑、调音量、混合、变速后的声音；没有声音时长度为 0。"""
    a, b = int(edit.start * RATE), int(edit.end * RATE)
    total = None
    for kind, volume in (("system", edit.system_volume), ("mic", edit.mic_volume)):
        data = rec.audio(kind, a, b)
        if not len(data) or volume <= 0:
            continue
        if total is None:
            total = np.zeros((b - a, 2), np.float32)
        total[:len(data)] += data.astype(np.float32) * volume
    if total is None:
        return np.empty((0, 2), np.int16)
    return stretch(np.clip(total, -32768, 32767).astype(np.int16), edit.speed)


# ---- 导出 ----
def output_size(rec: Recording, edit: Edit) -> QSize:
    area = edit.crop.intersected(QRect(0, 0, *rec.size)) if edit.crop else QRect(0, 0, *rec.size)
    return QSize(max(2, round(area.width() * edit.size / 2) * 2), max(2, round(area.height() * edit.size / 2) * 2))


def _to_array(image: QImage, fmt: QImage.Format = QImage.Format.Format_RGB888) -> np.ndarray:
    img = image.convertToFormat(fmt)
    data = np.frombuffer(img.constBits(), np.uint8, img.sizeInBytes()).reshape(img.height(), img.bytesPerLine())
    return data[:, :img.width() * 3].reshape(img.height(), img.width(), 3).copy()


def export(rec: Recording, edit: Edit, path: str, kind: str, quality: str = "high",
           mark: Watermark | None = None, progress: Callable[[float], bool] = lambda _: True) -> None:
    """progress 返回 False 表示取消，此时抛出 Cancelled，不留下半成品。"""
    fps = rec.fps if kind == "mp4" else min(rec.fps, 30)
    count = max(1, round(edit.seconds * fps))
    size = output_size(rec, edit)
    composer, reader = Composer(rec, mark), FrameReader(rec)

    def images():
        for i in range(count):
            if not progress(i / count):
                raise Cancelled
            t = min(edit.start + i / fps * edit.speed, edit.end)
            image = composer.draw(reader.at(t), edit, t)
            if image.size() != size:
                image = image.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            yield _to_array(image)

    part = f"{path}.part"
    try:
        if kind == "gif":
            _write_gif(part, images(), count, fps, QUALITY["gif"][quality])
        else:
            audio = mix_audio(rec, edit) if kind == "mp4" else np.empty((0, 2), np.int16)
            _write_video(part, images(), kind, size, fps, QUALITY[kind][quality], audio)
        os.replace(part, path)
        progress(1.0)
    finally:
        reader.close()
        if os.path.exists(part):
            os.remove(part)


def _write_video(path: str, images, kind: str, size: QSize, fps: int, quality: int, audio: np.ndarray) -> None:
    import av
    with av.open(path, "w", format=kind, options={"movflags": "+faststart"} if kind == "mp4" else {"loop": "0"}) as out:
        if kind == "mp4":
            video = out.add_stream("libx264", rate=fps, options={"crf": str(quality), "preset": "veryfast"})
        else:
            video = out.add_stream("libwebp_anim", rate=fps, options={"quality": str(quality), "compression_level": "2"})
        video.width, video.height, video.pix_fmt = size.width(), size.height(), "yuv420p"
        sound = None
        if len(audio):
            sound = out.add_stream("aac", rate=RATE, layout="stereo")
            sound.bit_rate = 160000
        done = 0
        for i, rgb in enumerate(images):
            frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            frame.pts, frame.time_base = i, Fraction(1, fps)
            out.mux(video.encode(frame))
            if sound:  # 声音和画面交错写入，播放器才能边下边播
                until = min(len(audio), int((i + 1) / fps * RATE))
                while done < until:
                    done = _push_audio(av, out, sound, audio, done, until)
        out.mux(video.encode(None))
        if sound:
            while done < len(audio):
                done = _push_audio(av, out, sound, audio, done, len(audio))
            out.mux(sound.encode(None))


def _push_audio(av, out, sound, audio: np.ndarray, start: int, limit: int) -> int:
    part = np.ascontiguousarray(audio[start:min(start + 4096, limit)])
    frame = av.AudioFrame.from_ndarray(part.reshape(1, -1), format="s16", layout="stereo")
    frame.sample_rate, frame.pts, frame.time_base = RATE, start, Fraction(1, RATE)
    out.mux(sound.encode(frame))
    return start + len(part)


def _write_gif(path: str, images, count: int, fps: int, colors: int) -> None:
    from PIL import Image
    marks = [round(i / fps * 100) for i in range(count + 1)]  # GIF 精度 10 毫秒，按累计时间取整
    durations = [max(2, b - a) * 10 for a, b in zip(marks, marks[1:])]

    def quantized():
        last = result = None
        for rgb in images:
            if last is None or not np.array_equal(last, rgb):
                last = rgb
                result = Image.fromarray(rgb).quantize(colors, method=Image.Quantize.FASTOCTREE,
                                                       dither=Image.Dither.NONE)
            yield result

    frames = quantized()
    next(frames).save(path, format="GIF", save_all=True, append_images=frames, duration=durations, loop=0)
