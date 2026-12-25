"""长截图拼接：比较前后两帧，算出滚动距离，把新露出的部分接到下面。"""
from __future__ import annotations

import cv2
import numpy as np

COLUMNS = 96
SAME = 2.0  # 灰度差小于它视为同一行


def to_gray(frame: np.ndarray) -> np.ndarray:
    """灰度图，去掉右侧滚动条所在的一小条。"""
    cut = max(1, min(30, frame.shape[1] // 12))
    return cv2.cvtColor(np.ascontiguousarray(frame[:, :-cut]), cv2.COLOR_BGR2GRAY)


def signature(gray: np.ndarray) -> np.ndarray:
    """每行压缩成 COLUMNS 个灰度值，用来快速粗筛。"""
    return cv2.resize(gray, (min(COLUMNS, gray.shape[1]), gray.shape[0]),
                      interpolation=cv2.INTER_AREA).astype(np.float32)


def fixed_edges(a: np.ndarray, b: np.ndarray) -> tuple[int, int]:
    """上下两端没有变化的行数，即固定的表头和底栏。"""
    moved = np.flatnonzero(np.abs(a - b).max(axis=1) > SAME)
    if not len(moved):
        return len(a), 0
    return int(moved[0]), int(len(a) - 1 - moved[-1])


def _texture(a: np.ndarray) -> np.ndarray:
    """有细节的格子：上下相邻两行明显不同。纯色块（空白、图片占位）在哪儿都能对上，不算证据。"""
    edge = np.abs(np.diff(a, axis=0)) > 8
    cells = np.zeros(a.shape, bool)
    cells[1:] |= edge
    cells[:-1] |= edge
    return cells


def _blocks(cells: np.ndarray) -> np.ndarray:
    """按 16 行 x 8 列分块计数。"""
    down = np.add.reduceat(cells, np.arange(0, cells.shape[0], 16), axis=0, dtype=np.int32)
    return np.add.reduceat(down, np.arange(0, cells.shape[1], 8), axis=1)


def _agreement(a, b, cells_a, cells_b, d: int) -> float:
    """位移 d 下吻合的块所占比例。分块判断，动画、悬停高亮、刚加载的图片只影响自己那几块。"""
    n = len(a)
    if d < 0:
        a, b, cells_a, cells_b, d = b, a, cells_b, cells_a, -d
    overlap = n - d
    if overlap < max(16, n * 0.08):
        return 0.0
    cells = cells_a[d:] | cells_b[:overlap]
    total = _blocks(cells)
    used = total >= 6
    if np.count_nonzero(used) < 3:  # 只重叠了空白，无法判断
        return 0.0
    wrong = _blocks((np.abs(a[d:] - b[:overlap]) >= 16) & cells)
    return float((wrong[used] <= total[used] * 0.2).mean())


def _still_bands(a: np.ndarray, b: np.ndarray, cells: np.ndarray) -> float:
    """原地没动的横条（48 行一条，整条都不变才算）占比。

    图片加载只影响连续的一段；而列表滚动后每一条里都有编号变化，不会被误认为没动。
    """
    changed = (np.abs(a - b) > 4).any(axis=1)
    textured = cells.any(axis=1)
    starts = np.arange(0, len(a), 48)
    has_content = np.add.reduceat(textured, starts, dtype=np.int32) >= 4
    same = np.add.reduceat(changed, starts, dtype=np.int32) == 0
    return float(same[has_content].mean()) if has_content.any() else 1.0


def _pixel_error(a: np.ndarray, b: np.ndarray, d: int, keep: float = 0.85) -> float:
    """用原始像素比较。列表各行可能只差一两个数字，粗筛分不出来。"""
    if d < 0:
        a, b, d = b, a, -d
    diff = cv2.absdiff(a[d:], b[:len(b) - d])
    rows = np.sort(cv2.reduce(np.minimum(diff, 60), 1, cv2.REDUCE_AVG, dtype=cv2.CV_32F)[:, 0])
    return float(rows[:max(1, int(len(rows) * keep))].mean())


def _candidates(a: np.ndarray, b: np.ndarray) -> set[int]:
    n, columns = a.shape
    height = max(16, min(n // 5, 80))
    parts = [slice(0, columns)]
    if columns >= 12:  # 分块各找一遍，某一块有动画时其他块仍能找对
        third = columns // 3
        parts += [slice(0, third), slice(third, 2 * third), slice(2 * third, columns)]
    shifts: set[int] = set()
    for part in parts:
        pa, pb = np.ascontiguousarray(a[:, part]), np.ascontiguousarray(b[:, part])
        for y in np.linspace(0, n - height, 9).astype(int):
            strip = pa[y:y + height]
            if strip.std(axis=0).max() < 3:
                continue
            result = cv2.matchTemplate(pb, strip, cv2.TM_SQDIFF)[:, 0]
            shifts.add(int(y) - int(result.argmin()))
    shifts.discard(0)
    return shifts


def find_shift(gray_a: np.ndarray, gray_b: np.ndarray,
               a: np.ndarray, b: np.ndarray) -> int | None:
    """内容上移的行数：向下滚动为正，没动为 0，对不上为 None。a、b 是对应的 signature。"""
    top, bottom = fixed_edges(a, b)
    rows = len(a)
    if top == rows:
        return 0
    inner = slice(top, rows - bottom)
    a, b = a[inner], b[inner]
    if len(a) < 32:
        return 0  # 只有光标闪烁一类的小变化
    moving = np.flatnonzero((np.abs(a - b) > 4).any(axis=0))  # 排除不动的侧栏
    if not len(moving):
        return 0
    a, b = a[:, moving], b[:, moving]
    cells_a, cells_b = _texture(a), _texture(b)
    if len(a) < rows * 0.5 or _still_bands(a, b, cells_a) >= 0.3:
        return 0  # 变化只在一小块，或有整段内容还在原处：局部动画或图片加载
    scores = {d: _agreement(a, b, cells_a, cells_b, d) for d in _candidates(a, b)}
    best = max(scores.values(), default=0.0)
    keep = 0.85
    if best < 0.35:
        # 大图正在加载时只有少量文字能对上；此时要求明显好过其他位移才采信，
        # 拿不准宁可报告对不上，否则会误以为到底了
        at = max(scores, key=scores.get, default=0)
        rest = max((v for d, v in scores.items() if abs(d - at) > 2), default=0.0)
        if best < 0.1 or best < rest * 3:
            return None
        scores = {d: v for d, v in scores.items() if abs(d - at) <= 2}
        keep = 0.4
    ga, gb = gray_a[inner], gray_b[inner]
    columns = cv2.reduce(cv2.absdiff(ga, gb), 0, cv2.REDUCE_MAX)[0] > 4
    ga, gb = ga[:, columns], gb[:, columns]
    errors = {d: _pixel_error(ga, gb, d, keep) for d, v in scores.items() if v >= best - 0.2}
    least = min(errors.values())
    # 完全重复的内容会有多个同样好的位移，取向下且最小的
    return min((d for d, e in errors.items() if e <= least + 0.02), key=lambda d: (d < 0, abs(d)))


class Stitcher:
    def __init__(self, first: np.ndarray, max_height: int = 30000) -> None:
        self.h, self.w = first.shape[:2]
        self.max_height = max(max_height, self.h)
        self.buffer = np.empty((min(self.h * 4, self.max_height), self.w, 3), np.uint8)
        self.buffer[:self.h] = first
        self.length = self.h
        self.pos = 0  # 当前帧顶部在长图里的位置
        self.gray = to_gray(first)
        self.last = signature(self.gray)
        self.frame = first
        self.skip = self.h // 5  # 每帧顶部这部分不写入长图，避开滚动后才出现的吸顶导航
        self.side = np.zeros(self.w, bool)
        self.rest = (0, self.gray, self.last)  # 上一次停稳时的位置和画面

    @property
    def full(self) -> bool:
        return self.length >= self.max_height

    @property
    def image(self) -> np.ndarray:
        return self.buffer[:self.length]

    def add(self, frame: np.ndarray) -> str:
        """返回 same | moved | grown | lost。lost 时保留上一帧，往回滚一点就能重新对上。"""
        if frame.shape[:2] != (self.h, self.w):
            return "lost"
        gray = to_gray(frame)
        sig = signature(gray)
        shift = find_shift(self.gray, gray, self.last, sig)
        if shift is None:
            # 上一帧可能抓在滚动或加载的半途中，再和上次停稳的画面比一次
            again = find_shift(self.rest[1], gray, self.rest[2], sig)
            if not again:
                return "lost"
            shift = self.rest[0] + again - self.pos
        if shift == 0:
            if self.pos != self.rest[0]:
                self._settle(frame, gray, sig)
            # 原地变化（图片加载完、轮播换图）：更新参照画面，并补画到长图里
            if self.pos + self.h == self.length and not np.array_equal(self.frame, frame):
                keep = ~self.side
                self.buffer[self.pos + self.skip:self.length, keep] = frame[self.skip:, keep]
                self.last, self.gray, self.frame = sig, gray, frame
            return "same"
        top, bottom = fixed_edges(self.last, sig)
        previous = self.frame
        self.last, self.gray, self.frame = sig, gray, frame
        self.pos += shift
        end = min(self.pos + self.h, self.max_height)
        if end <= self.length:
            return "moved"
        if end > len(self.buffer):
            bigger = np.empty((min(max(end, len(self.buffer) * 2), self.max_height), self.w, 3), np.uint8)
            bigger[:self.length] = self.image
            self.buffer = bigger
        # 重叠部分也用新画面覆盖：旧的底栏、悬浮按钮、悬停高亮会被盖掉，只留最后一份
        row = max(top, min(self.skip, self.length - self.pos - bottom))
        start = self.pos + row
        side = self.side = self._sidebar(previous, frame, top, bottom)
        kept = self.buffer[start:self.length, side].copy()
        self.buffer[start:end] = frame[row:row + end - start]
        if side.any():
            # 侧栏只保留最上面一份，往下用它的底色延伸，避免一段段重复
            self.buffer[start:self.length, side] = kept
            self.buffer[self.length:end, side] = np.median(frame[top::4, side], axis=0).astype(np.uint8)
        self.length = end
        return "grown"

    def _settle(self, frame: np.ndarray, gray: np.ndarray, sig: np.ndarray) -> None:
        """滚动动画中逐帧取整会累积误差，停稳后直接和上次停稳的画面比较来校正。"""
        shift = find_shift(self.rest[1], gray, self.rest[2], sig)
        if shift:
            error = self.pos - (self.rest[0] + shift)
            at_end = self.pos + self.h == self.length
            if 0 < abs(error) <= 8 and at_end and self.length - error <= len(self.buffer):
                self.pos -= error
                if error < 0:
                    self.buffer[self.length:self.length - error] = self.buffer[self.length - 1]
                self.length -= error
                keep = ~self.side
                self.buffer[self.pos + self.skip:self.length, keep] = frame[self.skip:, keep]
        self.rest = (self.pos, gray, sig)

    def _sidebar(self, previous: np.ndarray, frame: np.ndarray, top: int, bottom: int) -> np.ndarray:
        """滚动时纹丝不动、但有内容的列。空白列照常拼接即可，不算在内。"""
        middle = slice(top, self.h - bottom)
        diff = cv2.absdiff(previous[middle], frame[middle])
        still = cv2.reduce(diff, 0, cv2.REDUCE_MAX)[0].max(axis=1) <= 2
        if not still.any():
            return still
        if bottom:
            # 底部没变可能只是正文碰巧空白，此时侧栏的底部也要算进来；真正的底栏则不算
            body = np.median(frame[middle][::8, ~still][:, ::4], axis=0)
            if np.abs(frame[self.h - bottom:, ~still][:, ::4] - body).max(initial=0) <= 8:
                middle = slice(top, self.h)
        def textured(rows: slice) -> np.ndarray:
            area = frame[rows]
            high = cv2.reduce(area, 0, cv2.REDUCE_MAX)[0].astype(int)
            return still & ((high - cv2.reduce(area, 0, cv2.REDUCE_MIN)[0]).max(axis=1) > 8)

        content = textured(middle)
        if not content.any():
            return content
        # 只在下半部有内容的是悬浮按钮，不是侧栏。相邻的列合成一组判断
        upper = textured(slice(middle.start, max(middle.start + 1, self.h // 2)))
        groups = cv2.dilate(content.astype(np.uint8)[None], np.ones((1, 41), np.uint8))[0]
        _, labels = cv2.connectedComponents(groups[None])
        return content & np.isin(labels[0], np.unique(labels[0][upper]))
