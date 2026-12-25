"""本地 OCR，以及把识别出的行合并成段落。坐标都是图片的物理像素。"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field

import numpy as np

from .config import timed

CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


@dataclass
class Line:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    score: float = 1.0  # 识别把握，0～1
    chars: list | None = None  # 每个字和它的左右位置，需要时才有

    @property
    def h(self) -> float:
        return self.y1 - self.y0


@dataclass
class Block:
    lines: list[Line] = field(default_factory=list)
    translation: str = ""
    edited: str | None = None  # 用户改过的原文

    @property
    def rect(self) -> tuple[float, float, float, float]:
        return (min(l.x0 for l in self.lines), min(l.y0 for l in self.lines),
                max(l.x1 for l in self.lines), max(l.y1 for l in self.lines))

    @property
    def text(self) -> str:
        if self.edited is not None:
            return self.edited
        out = ""
        for line in self.lines:
            t = line.text.strip()
            if not out or not t:
                out += t
            elif CJK.match(out[-1]) or CJK.match(t[0]) or out[-1] in "，。、；：！？（）":
                out += t
            elif re.search(r"[A-Za-z]-$", out) and t[0].islower():
                out = out[:-1] + t
            else:
                out += " " + t
        return out


def _continues(block: Block, line: Line) -> bool:
    last = block.lines[-1]
    h = min(last.h, line.h)
    if h <= 0 or max(last.h, line.h) / h > 1.4:
        return False
    if not -0.4 * h <= line.y0 - last.y1 <= 0.6 * h:
        return False
    if abs(line.x0 - block.rect[0]) > 1.2 * h:
        return False
    # 段落中间的行应该接近排满；短行后面通常是新的一段或列表项
    width = max(block.rect[2], line.x1) - block.rect[0]
    return last.x1 - block.rect[0] >= 0.7 * width


def group_lines(lines: list[Line]) -> list[Block]:
    blocks: list[Block] = []
    for line in sorted(lines, key=lambda l: (l.y0, l.x0)):
        for block in reversed(blocks):
            if _continues(block, line):
                block.lines.append(line)
                break
        else:
            blocks.append(Block([line]))
    return blocks


MAX_SIDE = 4096  # 引擎会缩小边长超过它的图；默认的 2000 会让宽屏截图认错小数字


def upscale_factor(width: int, height: int) -> float:
    """屏幕小字直接识别会丢英文空格，先放大；大图已经够慢，不再放大。"""
    return max(1.0, min(2.0, 2000 / max(width, height)))


class OcrEngine:
    def __init__(self) -> None:
        self._engine = None
        self._lock = threading.Lock()

    def _load(self) -> None:
        if self._engine is None:
            with timed("OCR 模型加载"):
                from rapidocr import RapidOCR
                self._engine = RapidOCR(params={"Global.log_level": "critical", "Global.max_side_len": MAX_SIDE})

    def read_crops(self, crops: list[np.ndarray]) -> list[tuple[str, float]]:
        """每张小图里只有一行文字，直接识别，不再找位置。"""
        if not crops:
            return []
        with self._lock:
            self._load()
            from rapidocr.ch_ppocr_rec import TextRecInput
            with timed(f"OCR 补认 {len(crops)} 处"):
                result = self._engine.text_rec(TextRecInput(img=[np.ascontiguousarray(c) for c in crops]))
        return [(t, float(s)) for t, s in zip(result.txts or [""] * len(crops), result.scores)]

    def recognize(self, bgr: np.ndarray, chars: bool = False) -> list[Line]:
        with self._lock:
            self._load()
            height, width = bgr.shape[:2]
            scale = upscale_factor(width, height)
            with timed(f"OCR {width}x{height}"):
                if scale > 1:
                    import cv2
                    bgr = cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
                # 引擎会记住上一次的参数，所以每次都要写明
                result = self._engine(bgr, return_word_box=chars, return_single_char_box=chars)
        lines = []
        if result.boxes is None or result.txts is None:
            return lines
        words = result.word_results if chars else ()
        for i, (box, text, score) in enumerate(zip(result.boxes.tolist(), result.txts, result.scores)):
            if float(score) < 0.5 or not text.strip():
                continue
            xs, ys = [p[0] / scale for p in box], [p[1] / scale for p in box]
            places = None
            if i < len(words) and words[i]:
                places = [(w[0], min(p[0] for p in w[2]) / scale, max(p[0] for p in w[2]) / scale)
                          for w in words[i] if w[2] is not None]
            lines.append(Line(text, min(xs), min(ys), max(xs), max(ys), float(score), places))
        return lines
