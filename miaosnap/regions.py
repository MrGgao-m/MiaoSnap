"""从截图画面里找表格和有边框的区块，不依赖具体程序。"""
from __future__ import annotations

import cv2
import numpy as np
from PySide6.QtCore import QRect

EDGE = 4  # 相邻像素颜色差超过它才算边线，网页的表格线和斑马纹往往很浅
MOST = 4000  # 画面太碎时最多处理多少个格子


def _differ(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    blue, green, red = cv2.split(cv2.absdiff(a, b))
    return cv2.threshold(cv2.max(cv2.max(blue, green), red), EDGE, 1, cv2.THRESH_BINARY)[1]


def _lines(bgr: np.ndarray, unit: float) -> tuple[np.ndarray, np.ndarray]:
    """横线和竖线。边线两侧颜色不同，底色分界也算；文字笔画不够长，会被去掉。"""
    down = np.zeros(bgr.shape[:2], np.uint8)
    side = np.zeros(bgr.shape[:2], np.uint8)
    down[1:] = _differ(bgr[1:], bgr[:-1])
    side[:, 1:] = _differ(bgr[:, 1:], bgr[:, :-1])
    across = cv2.morphologyEx(down, cv2.MORPH_OPEN, np.ones((1, round(36 * unit)), np.uint8))
    upright = cv2.morphologyEx(side, cv2.MORPH_OPEN, np.ones((round(18 * unit), 1), np.uint8))
    # 点状虚线：先补上点之间的小空隙。文字也可能被连起来，所以要求更长
    gap = 2 * max(1, round(unit)) + 1
    dots = cv2.morphologyEx(down, cv2.MORPH_CLOSE, np.ones((1, gap), np.uint8))
    across |= cv2.morphologyEx(dots, cv2.MORPH_OPEN, np.ones((1, round(70 * unit)), np.uint8))
    dots = cv2.morphologyEx(side, cv2.MORPH_CLOSE, np.ones((gap, 1), np.uint8))
    upright |= cv2.morphologyEx(dots, cv2.MORPH_OPEN, np.ones((round(20 * unit), 1), np.uint8))
    return across, upright


def _cells(across: np.ndarray, upright: np.ndarray, unit: float) -> np.ndarray:
    """被线围起来的格子，每行 x0 y0 x1 y1。"""
    walls = cv2.dilate(across | upright, np.ones((3, 3), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(1 - walls, connectivity=4)
    x, y, w, h, area = (stats[1:, i] for i in range(5))
    keep = (w >= 14 * unit) & (h >= 10 * unit) & (area >= w * h * 0.9)  # 中间没有别的线，是完整的矩形
    found = np.stack([x, y, x + w, y + h], axis=1)[keep]
    return found[:MOST]


class _Groups:
    def __init__(self, n: int) -> None:
        self.up = list(range(n))

    def find(self, i: int) -> int:
        while self.up[i] != i:
            self.up[i] = self.up[self.up[i]]
            i = self.up[i]
        return i

    def join(self, a: int, b: int) -> None:
        self.up[self.find(a)] = self.find(b)


def _grids(cells: np.ndarray, unit: float) -> list[tuple[int, int, int, int]]:
    """左右相邻且一样高，或上下相邻且一样宽的格子属于同一张表。表头、冻结列和数据区由此合在一起。"""
    near, same = 9 * unit, 3
    groups = _Groups(len(cells))
    small = np.flatnonzero(cells[:, 3] - cells[:, 1] <= 160 * unit)  # 很高的是面板，不是单元格
    x0, y0, x1, y1 = (cells[small, i] for i in range(4))
    for k, i in enumerate(small):
        right = (np.abs(y0 - y0[k]) <= same) & (np.abs(y1 - y1[k]) <= same) & (x0 >= x1[k]) & (x0 - x1[k] <= near)
        below = (np.abs(x0 - x0[k]) <= same) & (np.abs(x1 - x1[k]) <= same) & (y0 >= y1[k]) & (y0 - y1[k] <= near)
        for j in small[right | below]:
            groups.join(int(i), int(j))
    members: dict[int, list[int]] = {}
    for i in small:
        members.setdefault(groups.find(int(i)), []).append(int(i))
    out = []
    for ids in members.values():
        part = cells[ids]
        rows = len(np.unique(np.round(part[:, 1] / 4)))
        columns = len(np.unique(np.round(part[:, 0] / 4)))
        box = part[:, 0].min(), part[:, 1].min(), part[:, 2].max(), part[:, 3].max()
        if rows >= 2 and columns >= 2 and len(ids) >= 6 and box[2] - box[0] >= 120 * unit and box[3] - box[1] >= 40 * unit:
            out.append(tuple(int(v) for v in box))
    return out


def _ruled(bgr: np.ndarray, across: np.ndarray, unit: float) -> list[tuple[int, int, int, int]]:
    """只有横线的表格：左右对齐、间隔接近的一组横线。"""
    count, _, stats, _ = cv2.connectedComponentsWithStats(
        cv2.morphologyEx(across, cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8)), connectivity=8)
    lines = [(int(x), int(y), int(x + w)) for x, y, w, h, _ in stats[1:] if w >= 200 * unit and h <= 4]
    bands: dict[tuple[int, int], list[int]] = {}
    for x0, y, x1 in sorted(lines, key=lambda v: v[1]):
        key = next((k for k in bands if abs(k[0] - x0) <= 3 and abs(k[1] - x1) <= 3), (x0, x1))
        ys = bands.setdefault(key, [])
        if not ys or y - ys[-1] > 4:  # 一条线的上下两边只算一次
            ys.append(y)
    out = []
    for (x0, x1), ys in bands.items():
        start = 0
        for i in range(1, len(ys) + 1):
            gap = ys[i] - ys[i - 1] if i < len(ys) else 0
            usual = np.median(np.diff(ys[start:i])) if i - start > 1 else gap
            if i < len(ys) and 16 * unit <= gap <= 120 * unit and usual * 0.5 <= gap <= usual * 2.2:
                continue
            if i - start >= 4:
                top, bottom, step = ys[start], ys[i - 1], int(np.median(np.diff(ys[start:i])))
                above = bgr[max(0, top - step):max(0, top - 2), x0:x1]
                if above.size and top >= step:  # 第一条线在表头下面时，把表头也包括进来
                    ink = np.abs(above.astype(np.int16) - np.median(above, axis=(0, 1))).max(axis=2) > 60
                    if 0 < ink.any(axis=0).mean() and not ink[:2].any() and np.ptp(np.flatnonzero(ink.any(axis=0))) > (x1 - x0) * 0.4:
                        top -= step
                out.append((x0, top, x1, bottom + 1))
            start = i
    return out


def find_regions(bgr: np.ndarray, unit: float = 1.0) -> tuple[list[QRect], list[QRect]]:
    """返回 (表格, 其他有边框的区块)，图片像素坐标。unit 为屏幕缩放比例。"""
    across, upright = _lines(bgr, unit)
    cells = _cells(across, upright, unit)
    tables = _grids(cells, unit)
    for box in _ruled(bgr, across, unit):
        # 有竖线的表格已经找到时不重复
        if not any(_overlap(box, t) > 0.6 for t in tables):
            tables.append(box)

    def rect(b, grow: int = 0) -> QRect:
        return QRect(int(b[0]) - grow, int(b[1]) - grow, int(b[2] - b[0]) + 2 * grow, int(b[3] - b[1]) + 2 * grow
                     ).intersected(QRect(0, 0, bgr.shape[1], bgr.shape[0]))

    return [rect(t, 2) for t in tables], [rect(c, 1) for c in cells]


def _overlap(a, b) -> float:
    """两个矩形的重叠部分占较小者的比例。"""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    size = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return max(w, 0) * max(h, 0) / size if size else 0.0
