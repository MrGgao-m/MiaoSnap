"""从截图里还原表格：找行列和合并单元格，再把识别出的文字放进去。

有框线时按框线划分；只有横线、斑马纹或完全没有线时，按文字的对齐关系划分。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import cv2
import numpy as np

from .config import timed
from .ocr import CJK, Line, OcrEngine

EDGE = 4  # 相邻像素差多少算一条边，浅灰表格线也要能看见
TILE = 1500  # 识别引擎会缩小过大的图，长图要分段
NUMBER = re.compile(r"[-+¥￥$]?[\d,. ]*\d[\d,. ]*%?")
BOX = re.compile(r"^[□☐■☑](\s+|$)")  # 单元格前面的复选框
DATE_TIME = re.compile(r"(\d{4}[-/.]\d{2}[-/.]\d{2})(\d{2}:\d{2})")  # 识别时常丢掉中间的空格


@dataclass
class Cell:
    row: int
    col: int
    rowspan: int = 1
    colspan: int = 1
    text: str = ""
    score: float = 1.0
    box: tuple[int, int, int, int] = (0, 0, 0, 0)  # 在截图里的位置：左、上、右、下


@dataclass
class Table:
    rows: int = 0
    cols: int = 0
    cells: list[Cell] = field(default_factory=list)


# ---- 框线 ----
def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """连续为真的区间 [a, b)。"""
    d = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()))


def _edges(bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """横边和竖边的掩码，只保留足够长的直线，文字笔画会被滤掉。"""
    img = bgr.astype(np.int16)
    h, w = img.shape[:2]
    down, right = np.zeros((h, w), np.uint8), np.zeros((h, w), np.uint8)
    down[1:] = np.abs(img[1:] - img[:-1]).max(axis=2) >= EDGE
    right[:, 1:] = np.abs(img[:, 1:] - img[:, :-1]).max(axis=2) >= EDGE
    # 先要求有一段完全不断的直线，再接上和竖线交叉处的断点；密集的汉字笔画过不了第一关
    down = cv2.morphologyEx(down, cv2.MORPH_OPEN, np.ones((1, min(24, max(w // 2, 1))), np.uint8))
    down = cv2.morphologyEx(down, cv2.MORPH_CLOSE, np.ones((1, 4), np.uint8))
    down = cv2.morphologyEx(down, cv2.MORPH_OPEN, np.ones((1, min(60, max(w // 2, 1))), np.uint8))
    right = cv2.morphologyEx(right, cv2.MORPH_CLOSE, np.ones((4, 1), np.uint8))
    right = cv2.morphologyEx(right, cv2.MORPH_OPEN, np.ones((min(16, max(h // 2, 1)), 1), np.uint8))
    return down, right


def _cluster(hit: np.ndarray, near: int = 4) -> list[int]:
    """一条线有两条边，合并成一个位置。"""
    at = np.flatnonzero(hit).tolist()
    groups: list[list[int]] = []
    for v in at:
        if groups and v - groups[-1][-1] <= near:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [round((g[0] + g[-1]) / 2) for g in groups]


def _row_lines(down: np.ndarray) -> list[int]:
    cover = cv2.dilate(down, np.ones((3, 1), np.uint8)).sum(axis=1)
    if not len(cover) or cover.max() < 60:
        return []
    return _cluster(cover >= max(60, 0.3 * cover.max()))


def _col_lines(right: np.ndarray, bands: list[tuple[int, int]]) -> tuple[list[int], float]:
    """返回竖线位置，以及它们平均贯穿了多少行。"""
    wide = cv2.dilate(right, np.ones((1, 3), np.uint8))
    count = np.zeros(right.shape[1])
    for a, b in bands:
        part = wide[a + 3:b - 3]
        if len(part) >= 8:
            count += part.mean(axis=0) >= 0.85
    need = max(1, 0.25 * len(bands))
    xs = _cluster(count >= need)
    if not xs:
        return [], 0.0
    share = [count[max(x - 3, 0):x + 4].max() / len(bands) for x in xs]
    return xs, float(np.mean(share))


def _bands(ys: list[int], height: int, least: int = 10) -> list[tuple[int, int]]:
    marks = [0, *ys, height]
    return [(a, b) for a, b in zip(marks, marks[1:]) if b - a >= least]


# ---- 文字 ----
def _ink(crop: np.ndarray) -> np.ndarray:
    """和背景明显不同的像素。"""
    if not crop.size:
        return np.zeros(crop.shape[:2], bool)
    background = np.median(crop.reshape(-1, 3), axis=0)
    return np.abs(crop.astype(np.int16) - background).max(axis=2) > 55


def _read(ocr: OcrEngine, bgr: np.ndarray) -> list[Line]:
    """长图在空白处切开，分段识别。"""
    h = len(bgr)
    if h <= TILE + 300:
        return ocr.recognize(bgr)
    busy = (np.abs(np.diff(bgr.astype(np.int16), axis=1)).max(axis=2) > 40).sum(axis=1)
    lines, top = [], 0
    while top < h:
        end = h
        if h - top > TILE + 300:
            window = np.convolve(busy[top + TILE - 200:top + TILE], np.ones(5), "same")
            end = top + TILE - 200 + int(window.argmin())
        for l in ocr.recognize(bgr[top:end]):
            lines.append(Line(l.text, l.x0, l.y0 + top, l.x1, l.y1 + top, l.score))
        top = end
    return lines


def _cut(ocr: OcrEngine, bgr: np.ndarray, lines: list[Line], cuts_of) -> list[Line]:
    """识别引擎有时把相邻两格的文字连成一行，在 cuts_of(line) 给出的位置切开重新识别。"""
    out, crops, places = [], [], []
    for line in lines:
        cuts = cuts_of(line)
        if not cuts:
            out.append(line)
            continue
        marks = [line.x0, *cuts, line.x1]
        for a, b in zip(marks, marks[1:]):
            y0, y1 = max(round(line.y0), 0), round(line.y1)
            crop = bgr[y0:y1, max(round(a), 0):round(b)]
            on = np.flatnonzero(_ink(crop[len(crop) // 8:len(crop) - len(crop) // 8]).any(axis=0))
            if not len(on):
                continue
            left, right = max(round(a), 0) + int(on[0]), max(round(a), 0) + int(on[-1]) + 1
            crops.append(bgr[y0:y1, max(left - 4, 0):right + 4])
            places.append((left, line.y0, right, line.y1))
    for (x0, y0, x1, y1), (text, score) in zip(places, ocr.read_crops(crops)):
        # 两个识别框有重叠时，切下来的碎片可能是隔壁格子已经认过的字
        again = any(min(x1, o.x1) - max(x0, o.x0) > 0.7 * (x1 - x0)
                    and abs((y0 + y1) - (o.y0 + o.y1)) < y1 - y0 for o in out)
        if text.strip() and not again:
            out.append(Line(text, x0, y0, x1, y1, score))
    return out


def _gap_cuts(bgr: np.ndarray, line: Line) -> list[float]:
    """一行文字中间特别宽的空白，多半是两列之间的间隔。"""
    y0, y1, x0 = max(round(line.y0 + line.h * 0.15), 0), round(line.y1 - line.h * 0.15), max(round(line.x0), 0)
    on = _ink(bgr[y0:y1, x0:round(line.x1)]).any(axis=0)
    seen = np.flatnonzero(on)
    if not len(seen):
        return []
    return [x0 + (a + b) / 2 for a, b in _runs(~on) if a > seen[0] and b <= seen[-1] and b - a >= 1.1 * line.h]


def _blank_cuts(bgr: np.ndarray, line: Line, xs: list[int]) -> list[float]:
    """文字跨过了列分界，而分界处正好是空白，说明是两格连在了一起；标题之类没有空白，不切。"""
    y0, y1 = max(round(line.y0 + line.h * 0.15), 0), round(line.y1 - line.h * 0.15)
    out = []
    for x in xs[1:-1]:
        if line.x0 + 0.3 * line.h < x < line.x1 - 0.3 * line.h:
            a = max(round(x - 1.5 * line.h), round(line.x0))
            on = _ink(bgr[y0:y1, a:round(min(x + 1.5 * line.h, line.x1))]).any(axis=0)
            if any(p <= x - a < q and q - p >= 0.4 * line.h for p, q in _runs(~on)):
                out.append(float(x))
    return out


def _tighten(bgr: np.ndarray, line: Line) -> Line:
    """把左右边界收到实际笔画处。识别给出的范围忽宽忽窄，会把挨得近的两列连起来。"""
    y0, y1, x0 = max(round(line.y0 + line.h * 0.15), 0), round(line.y1 - line.h * 0.15), max(round(line.x0), 0)
    seen = np.flatnonzero(_ink(bgr[y0:y1, x0:round(line.x1)]).any(axis=0))
    if not len(seen):
        return line
    return Line(line.text, x0 + int(seen[0]), line.y0, x0 + int(seen[-1]) + 1, line.y1, line.score)


def _text_rows(lines: list[Line]) -> list[list[Line]]:
    """按高度把文字分成一行一行。"""
    rows: list[list[Line]] = []
    for line in sorted(lines, key=lambda l: l.y0 + l.y1):
        if rows:
            last = rows[-1]
            center = float(np.mean([(l.y0 + l.y1) / 2 for l in last]))
            if abs((line.y0 + line.y1) / 2 - center) < 0.5 * min(line.h, float(np.median([l.h for l in last]))):
                last.append(line)
                continue
        rows.append([line])
    return rows


def _text_columns(rows: list[list[Line]], width: int) -> list[int]:
    """没有竖线时，找所有行都空着的竖条作为列的分界。"""
    def overlaps(a: Line, b: Line) -> bool:
        return min(a.x1, b.x1) - max(a.x0, b.x0) > 0.3 * min(a.x1 - a.x0, b.x1 - b.x0)

    many = [r for r in rows if len(r) >= 2]
    used = []
    for row in many or rows:
        for line in row:
            # 标题之类横跨好几列的文字不参与划分
            crossed = sum(sum(overlaps(line, o) for o in other) >= 2 for other in many if other is not row)
            if crossed < max(1, 0.5 * (len(many) - 1)) or len(many) < 2:
                used.append(line)
    if not used:
        return [0, width]
    head = (many or rows)[0]
    count = np.zeros(width + 1)
    for line in used:  # 长表里个别行的范围不准时不受影响；表头必须算数，否则内容全空的列会丢
        count[max(int(line.x0), 0):int(line.x1) + 1] += 1000 if any(line is o for o in head) else 1
    covered = count > len(many) // 20
    least = max(4.0, 0.35 * float(np.median([l.h for l in used])))
    runs: list[list[int]] = []
    for a, b in _runs(covered):
        if runs and a - runs[-1][1] < least:
            runs[-1][1] = b
        else:
            runs.append([a, b])
    if len(many) >= 2:
        runs = _pair_headers(runs, many)
    return [0, *(round((p[1] + q[0]) / 2) for p, q in zip(runs, runs[1:])), width]


def _center_gaps(bgr: np.ndarray, xs: list[int], rows: list[list[Line]]) -> list[int]:
    """识别给出的文字范围常比实际笔画窄一点，把分界挪到两列之间空白处的正中。"""
    height = float(np.median([l.h for row in rows for l in row]))
    busy = np.zeros(bgr.shape[1])
    for row in rows:
        a, b = min(l.y0 for l in row) + 0.15 * height, max(l.y1 for l in row) - 0.15 * height
        busy += _ink(bgr[max(round(a), 0):round(b)]).any(axis=0)
    out = xs[:1]
    for left, x, right in zip(xs, xs[1:], xs[2:]):
        a = round(max((left + x) / 2, x - 1.5 * height))
        b = round(min((x + right) / 2, x + 1.5 * height))
        part = busy[a:b]
        if len(part):
            p, q = max(_runs(part == part.min()), key=lambda r: r[1] - r[0])
            x = a + (p + q) // 2
        out.append(x)
    return [*out, xs[-1]]


def _pair_headers(runs: list[list[int]], rows: list[list[Line]]) -> list[list[int]]:
    """表头居中而内容靠左（或靠右）的宽列，两者上下错开，要合成一列。"""
    def filled(run: list[int], row: list[Line]) -> bool:
        return any(run[0] <= (l.x0 + l.x1) / 2 <= run[1] for l in row)

    kinds = [(filled(r, rows[0]), any(filled(r, row) for row in rows[1:])) for r in runs]
    out, i = [], 0
    while i < len(runs):
        if i + 1 < len(runs) and {kinds[i], kinds[i + 1]} == {(True, False), (False, True)}:
            out.append([runs[i][0], runs[i + 1][1]])
            i += 2
        else:
            out.append(runs[i])
            i += 1
    return out


def _split_bands(bands: list[tuple[int, int]], lines: list[Line], xs: list[int], least: int) -> list[int]:
    """两条横线之间其实有好几行数据（例如三线表）时，按文字再分开。返回行的分界。"""
    marks = [bands[0][0]]
    for a, b in bands:
        inside = [l for l in lines if a <= (l.y0 + l.y1) / 2 < b]
        rows = _text_rows(inside)
        if len(rows) >= least:
            columns = [sum(x0 <= (l.x0 + l.x1) / 2 < x1 for l in inside) for x0, x1 in zip(xs, xs[1:])]
            filled = [n for n in columns if n]
            if len(filled) >= 2 and sum(n >= len(rows) * 0.8 for n in filled) >= max(2, len(filled) / 2):
                for p, q in zip(rows, rows[1:]):
                    marks.append(round((max(l.y1 for l in p) + min(l.y0 for l in q)) / 2))
        marks.append(b)
    return marks


def _join(lines: list[Line], width: float) -> str:
    """单元格里的多行文字：自动换行的接上，主动分行的保留换行。"""
    out, last = "", None
    for row in _text_rows(lines):
        row.sort(key=lambda l: l.x0)
        text = " ".join(l.text.strip() for l in row)
        if last is None:
            out = text
        elif last.x1 - last.x0 >= 0.75 * width:
            glue = "" if CJK.match(out[-1:] or " ") or CJK.match(text[:1] or " ") or out[-1:] in "-/，、：" else " "
            out += glue + text
        else:
            out += "\n" + text
        last = row[-1]
    return out


# ---- 单元格 ----
def _merge(rows: int, cols: int, joined) -> list[tuple[int, int, int, int]]:
    """joined(r, c, 方向) 表示这一格和右边（或下边）的格之间没有线。返回 (行, 列, 行数, 列数)。"""
    owner = {(r, c): (r, c, r, c) for r in range(rows) for c in range(cols)}

    def unite(p, q) -> None:
        box = (min(p[0], q[0]), min(p[1], q[1]), max(p[2], q[2]), max(p[3], q[3]))
        while True:  # 合并后的区域必须是矩形，碰到的格子一起并进来
            boxes = [owner[r, c] for r in range(box[0], box[2] + 1) for c in range(box[1], box[3] + 1)]
            grown = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                     max(b[2] for b in boxes), max(b[3] for b in boxes))
            if grown == box:
                break
            box = grown
        for r in range(box[0], box[2] + 1):
            for c in range(box[1], box[3] + 1):
                owner[r, c] = box

    for r in range(rows):
        for c in range(cols):
            if c + 1 < cols and owner[r, c] != owner[r, c + 1] and joined(r, c, "right"):
                unite(owner[r, c], owner[r, c + 1])
            if r + 1 < rows and owner[r, c] != owner[r + 1, c] and joined(r, c, "down"):
                unite(owner[r, c], owner[r + 1, c])
    return [(a, b, c - a + 1, d - b + 1) for a, b, c, d in sorted(set(owner.values()))]


def _looks_like_checkbox(on: np.ndarray) -> bool:
    h, w = on.shape
    return 0.75 < w / h < 1.33 and min(on[0].mean(), on[-1].mean(), on[:, 0].mean(), on[:, -1].mean()) > 0.6


def _fill_missing(ocr: OcrEngine, bgr: np.ndarray, cells: list[Cell], text_height: float,
                  seen: dict[int, list[Line]]) -> None:
    """单个数字这样很小的内容，整图识别时容易漏掉；也可能只认出一半。对这些格子单独再认一次。"""
    crops, found = [], []
    for cell in cells:
        x0, y0, x1, y1 = cell.box
        mine = seen.get(id(cell), [])
        if len(_text_rows(mine)) > 1 or x1 - x0 < 12 or y1 - y0 < 12:
            continue
        inner = bgr[y0 + 4:y1 - 4, x0 + 4:x1 - 4]
        on = _ink(inner)
        ys, xs = np.flatnonzero(on.any(axis=1)), np.flatnonzero(on.any(axis=0))
        if not len(ys):
            continue
        top, bottom, left, right = ys[0], ys[-1] + 1, xs[0], xs[-1] + 1
        if mine and (x0 + 4 + left > min(l.x0 for l in mine) - 0.6 * text_height
                     and x0 + 4 + right < max(l.x1 for l in mine) + 0.6 * text_height):
            continue  # 格子里的笔画都在已识别的文字范围内
        if not 0.25 * text_height <= bottom - top <= 2 * text_height or _looks_like_checkbox(
                on[top:bottom, left:right]):
            continue
        pad = max(3, round(text_height * 0.2))
        crops.append(inner[max(top - pad, 0):bottom + pad, max(left - pad, 0):right + pad])
        found.append(cell)
    for cell, (text, score) in zip(found, ocr.read_crops(crops)):
        text = text.strip()
        if score >= 0.6 and text and (cell.text in text):
            cell.text, cell.score = text, score


def _check_numbers(ocr: OcrEngine, bgr: np.ndarray, cells: list[Cell], seen: dict[int, list[Line]]) -> None:
    """金额、卡号错一位后果很大：单独再认一遍，两次不一致时取把握大的，并标记为需要核对。"""
    crops, found = [], []
    for cell in cells:
        mine = seen.get(id(cell), [])
        if len(mine) != 1 or not NUMBER.fullmatch(cell.text):
            continue
        l = mine[0]
        pad = round(l.h * 0.3)
        y0, x0 = max(round(l.y0), cell.box[1] + 2, 0), max(round(l.x0) - pad, cell.box[0] + 2, 0)
        crop = bgr[y0:min(round(l.y1), cell.box[3] - 2), x0:min(round(l.x1) + pad, cell.box[2] - 2)]
        if min(crop.shape[:2]) >= 6:
            crops.append(cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
            found.append(cell)
    for cell, (text, score) in zip(found, ocr.read_crops(crops)):
        text = text.strip()
        if text.replace(" ", "") == cell.text.replace(" ", ""):
            cell.score = max(cell.score, score)
            continue
        if NUMBER.fullmatch(text) and (score > cell.score or len(text) > len(cell.text) and score > 0.8):
            cell.text = text
        cell.score = 0.0


def _trim(table: Table) -> Table:
    """去掉四周完全没有内容的行和列。"""
    used = [c for c in table.cells if c.text]
    if not used:
        return Table()
    top, left = min(c.row for c in used), min(c.col for c in used)
    bottom = max(c.row + c.rowspan for c in used)
    right = max(c.col + c.colspan for c in used)
    cells = []
    for c in table.cells:
        r0, c0 = max(c.row, top), max(c.col, left)
        r1, c1 = min(c.row + c.rowspan, bottom), min(c.col + c.colspan, right)
        if r1 > r0 and c1 > c0:
            cells.append(Cell(r0 - top, c0 - left, r1 - r0, c1 - c0, c.text, c.score, c.box))
    return Table(bottom - top, right - left, cells)


def recognize_table(ocr: OcrEngine, bgr: np.ndarray) -> Table:
    h, w = bgr.shape[:2]
    lines = _read(ocr, bgr)
    if not lines:
        return Table()
    with timed(f"表格分析 {w}x{h}"):
        return _build(ocr, bgr, lines)


def _build(ocr: OcrEngine, bgr: np.ndarray, lines: list[Line]) -> Table:
    h, w = bgr.shape[:2]
    down, right = _edges(bgr)
    ys = _row_lines(down)
    bands = _bands(ys, h) or [(0, h)]
    xs, through = _col_lines(right, bands)
    inner = [x for x in xs if 12 < x < w - 12]
    grid = bool(inner) and through >= 0.5

    def center(l: Line) -> tuple[float, float]:
        return (l.x0 + l.x1) / 2, (l.y0 + l.y1) / 2

    if grid:
        # 选区可能切掉了外框，线外还有文字时补上边界
        if any(center(l)[0] < xs[0] for l in lines):
            xs = [0, *xs]
        if any(center(l)[0] > xs[-1] for l in lines):
            xs = [*xs, w]
        xs = [x for i, x in enumerate(xs) if not i or x - xs[i - 1] >= 8]
    else:
        lines = [_tighten(bgr, l) for l in _cut(ocr, bgr, lines, lambda l: _gap_cuts(bgr, l))]
        xs = _center_gaps(bgr, _text_columns(_text_rows(lines), w), _text_rows(lines))
        lines = [_tighten(bgr, l) for l in _cut(ocr, bgr, lines, lambda l: _blank_cuts(bgr, l, xs))]
    bands = [b for b in bands if any(b[0] <= center(l)[1] < b[1] for l in lines)
             or grid and b[0] > 0 and b[1] < h]
    if not bands:
        bands = [(0, h)]
    marks = _split_bands(bands, lines, xs, 3 if grid else 2)
    marks = [m for i, m in enumerate(marks) if not i or m > marks[i - 1]]
    rows, cols = len(marks) - 1, len(xs) - 1

    if grid:
        tall = cv2.dilate(right, np.ones((1, 7), np.uint8))
        flat = cv2.dilate(down, np.ones((7, 1), np.uint8))
        has_line = {y for y in marks if any(abs(y - q) <= 4 for q in ys)}

        def joined(r: int, c: int, way: str) -> bool:
            if way == "right":
                part = tall[marks[r] + 3:marks[r + 1] - 3, min(xs[c + 1], w - 1)]
            else:
                if marks[r + 1] not in has_line:
                    return False  # 这一行是按文字分出来的
                part = flat[min(marks[r + 1], h - 1), xs[c] + 3:xs[c + 1] - 3]
            return len(part) > 0 and part.mean() < 0.6

        spans = _merge(rows, cols, joined)
    else:
        spans = [(r, c, 1, 1) for r in range(rows) for c in range(cols)]

    cells = [Cell(r, c, rs, cs, box=(xs[c], marks[r], xs[c + cs], marks[r + rs])) for r, c, rs, cs in spans]
    owner = {(r, c): cell for cell in cells
             for r in range(cell.row, cell.row + cell.rowspan) for c in range(cell.col, cell.col + cell.colspan)}

    def row_of(l: Line) -> int:
        return min(max(int(np.searchsorted(marks, center(l)[1], "right")) - 1, 0), rows - 1)

    def col_at(x: float) -> int:
        return min(max(int(np.searchsorted(xs, x, "right")) - 1, 0), cols - 1)

    if grid:
        def crossing(l: Line) -> list[float]:
            r = row_of(l)
            return [xs[i] for i in range(1, cols) if l.x0 + 0.35 * l.h < xs[i] < l.x1 - 0.35 * l.h
                    and owner[r, i - 1] is not owner[r, i]]

        lines = _cut(ocr, bgr, lines, crossing)
    content: dict[int, list[Line]] = {}
    for line in lines:
        r, c = row_of(line), col_at(center(line)[0])
        if not grid:
            a, b = col_at(line.x0 + 0.4 * line.h), col_at(line.x1 - 0.4 * line.h)
            same = [l for l in lines if l is not line and row_of(l) == r and a <= col_at(center(l)[0]) <= b]
            if b > a and not same and all(owner[r, k].colspan == 1 for k in range(a, b + 1)):
                # 横跨几列的标题
                head = owner[r, a]
                for k in range(a + 1, b + 1):
                    cells.remove(owner[r, k])
                    owner[r, k] = head
                head.colspan = b - a + 1
                head.box = (head.box[0], head.box[1], xs[b + 1], head.box[3])
                c = a
        content.setdefault(id(owner[r, c]), []).append(line)
    for cell in cells:
        mine = content.get(id(cell), [])
        if mine:
            cell.text = _join(mine, cell.box[2] - cell.box[0] if grid else max(l.x1 - l.x0 for l in mine) * 1.3)
            cell.score = min(l.score for l in mine)
    _fill_missing(ocr, bgr, cells, float(np.median([l.h for l in lines])), content)
    _check_numbers(ocr, bgr, cells, content)
    for cell in cells:
        cell.text = BOX.sub("", cell.text)
        cell.text = DATE_TIME.sub(r"\1 \2", cell.text)
    return _trim(Table(rows, cols, cells))
