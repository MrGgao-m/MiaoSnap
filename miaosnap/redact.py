"""找出截图里的个人信息，返回要打码的位置。全部在本机完成。"""
from __future__ import annotations

import re

import numpy as np

from .ocr import Line, OcrEngine

KINDS = {"name": "姓名", "phone": "电话", "id": "证件号", "number": "卡号和编号", "address": "地址和单位",
         "birth": "出生日期", "email": "邮箱"}
LABELS = {
    "name": ("客户姓名", "会员姓名", "患者姓名", "病人姓名", "联系人", "监护人", "家属姓名", "姓名", "患者", "病人"),
    "phone": ("手机号码", "手机号", "手机", "联系电话", "电话号码", "电话"),
    "id": ("身份证号码", "身份证号", "身份证", "证件号码", "证件号"),
    "number": ("会员卡号", "就诊卡号", "医保卡号", "医保号", "社保号", "银行卡号", "卡号", "病历号", "病案号", "住院号", "门诊号", "登记号"),
    "address": ("家庭住址", "家庭地址", "联系地址", "现住址", "住址", "地址", "工作单位"),
    "birth": ("出生日期", "出生年月"),
    "email": ("邮箱", "电子邮箱")}
# 顺序有讲究：先认手机号和身份证，剩下的长数字才算编号
PATTERNS = [(k, re.compile(p)) for k, p in (
    ("phone", r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d[- ]?\d{4}[- ]?\d{4}(?!\d)"),
    ("id", r"(?<!\d)\d{17}[\dXx](?![\dXx])"),
    ("phone", r"(?<!\d)0\d{2,3}[- ]\d{7,8}(?!\d)"),
    ("number", r"(?<![\d.,])\d{9,}(?![\d.,]*\d)"),
    ("email", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"))]
CUSTOM = "custom"
OTHER = re.compile(r"(?:性别|年龄|民族|婚姻|职业|部门|科室|诊断|费用|日期|医生|籍贯)[:：]")  # 紧跟着的其他项目
PERSON = re.compile(r"[\u4e00-\u9fff·]{2,6}")
Char = tuple[str, float, float]
Box = tuple[float, float, float, float]


def _chars(line: Line) -> list[Char]:
    """每个字和它的左右位置。引擎没给出时按字宽估算。"""
    if line.chars:
        return line.chars
    widths = [2 if ord(c) > 0x2E80 else 1 for c in line.text]
    edges = np.concatenate([[0], np.cumsum(widths)]) / max(sum(widths), 1) * (line.x1 - line.x0) + line.x0
    return [(c, float(a), float(b)) for c, a, b in zip(line.text, edges, edges[1:])]


def _cover(line: Line, chars: list[Char]) -> Box:
    pad = line.h * 0.15
    return min(c[1] for c in chars) - pad, line.y0, max(c[2] for c in chars) + pad, line.y1


def _middle(line: Line) -> float:
    return (line.y0 + line.y1) / 2


def parse_words(words: str) -> tuple[list[re.Pattern], list[str]]:
    """用户自己写的内容，用逗号、顿号或分号隔开。以冒号结尾的是标签，其余是要直接查找的文字，* 代表任意字母和数字。"""
    texts, labels = [], []
    for word in re.split(r"[,，;；、\n]+", words):
        word = re.sub(r"\s+", "", word)
        if word[-1:] in (":", "："):
            if word[:-1]:
                labels.append(word[:-1])
        elif word.strip("*"):
            # 识别时常丢掉空格，所以字与字之间允许有空格
            parts = [r"[A-Za-z0-9\-_/]*" if c == "*" else re.escape(c) for c in word]
            texts.append(re.compile(r"\s*".join(parts), re.IGNORECASE))
    return texts, labels


def find_private(lines: list[Line], off: frozenset[str] | set[str] = frozenset(), words: str = "") -> list[Box]:
    """off 是不需要打码的种类，words 是用户另外指定的内容。"""
    wanted, custom = parse_words(words)
    kinds = {label: kind for kind, labels in LABELS.items() for label in labels}
    kinds.update({label: CUSTOM for label in custom})
    names = "|".join(re.escape(n) for n in sorted(kinds, key=len, reverse=True))
    labeled, alone = re.compile(rf"({names})[:：]"), re.compile(rf"({names})[:：]?")
    boxes: list[Box] = []
    people: set[str] = set()
    rows = []
    for line in lines:
        chars = _chars(line)
        rows.append((line, chars, "".join(c[0][:1] or " " for c in chars)))

    def hide(line: Line, chars: list[Char], kind: str) -> None:
        if kind in off or not chars:
            return
        boxes.append(_cover(line, chars))
        value = "".join(c[0] for c in chars).strip()
        if kind == "name" and PERSON.fullmatch(value):
            people.add(value)

    for line, chars, text in rows:
        taken = [False] * len(text)
        for kind, pattern in PATTERNS:
            for m in pattern.finditer(text):
                if not any(taken[m.start():m.end()]):  # 不遮手机号时，也不能把它当成编号遮掉
                    taken[m.start():m.end()] = [True] * (m.end() - m.start())
                    hide(line, chars[m.start():m.end()], kind)
        marks = list(labeled.finditer(text))
        for m, following in zip(marks, [*marks[1:], None]):
            end = following.start() if following else len(chars)
            other = OTHER.search(text, m.end(), end)
            value: list[Char] = []
            for c in chars[m.end():other.start() if other else end]:
                if value and (c[1] - value[-1][2] > 0.9 * line.h or c[0] in "，。；;,|"):
                    break  # 后面是另一项内容
                value.append(c)
            hide(line, value, kinds[m.group(1)])
        only = alone.fullmatch(text.strip())
        if only:
            near = _beside(line, lines, alone) if text.strip()[-1:] in ":：" else _below(line, lines)
            for other_line, value in near:
                hide(other_line, value, kinds[only.group(1)])
    # 已经知道的姓名，在别处出现时也遮住
    for pattern in [*wanted, *(re.compile(re.escape(p)) for p in people)]:
        for line, chars, text in rows:
            boxes += [_cover(line, chars[m.start():m.end()]) for m in pattern.finditer(text) if m.end() > m.start()]
    return _merge(boxes)


def _beside(label: Line, lines: list[Line], alone: re.Pattern) -> list[tuple[Line, list[Char]]]:
    """标签单独成一行时，内容是右边最近的一段。"""
    right = [l for l in lines if l is not label and abs(_middle(l) - _middle(label)) < 0.6 * label.h
             and -0.3 * label.h <= l.x0 - label.x1 <= 8 * label.h]
    nearest = min(right, key=lambda l: l.x0, default=None)
    if nearest is None or alone.fullmatch(nearest.text.strip()):
        return []
    return [(nearest, _chars(nearest))]


def _below(head: Line, lines: list[Line]) -> list[tuple[Line, list[Char]]]:
    """表头是“姓名”“地址”等时，下面整列都要打码。"""
    row = sorted((l for l in lines if abs(_middle(l) - _middle(head)) < 0.6 * head.h), key=lambda l: l.x0)
    if len(row) < 2:
        return []
    i = next(k for k, l in enumerate(row) if l is head)
    left = (row[i - 1].x1 + head.x0) / 2 if i else -1e9
    right = (head.x1 + row[i + 1].x0) / 2 if i + 1 < len(row) else 1e9
    under = sorted((l for l in lines if _middle(l) > _middle(head) + 0.6 * head.h), key=_middle)
    found, bottom, pitch = [], _middle(head), 0.0
    for line in under:
        step = _middle(line) - bottom
        if step > (3.2 * pitch if pitch else 5 * head.h):
            break  # 隔得太远，不是同一张表
        if step > 0.6 * head.h:
            pitch, bottom = max(pitch, step), _middle(line)
        inside = [c for c in _chars(line) if left <= (c[1] + c[2]) / 2 <= right]
        if inside:
            found.append((line, inside))
    return found


def _merge(boxes: list[Box]) -> list[Box]:
    """同一处可能同时符合几条规则，重叠的合成一个。"""
    out: list[Box] = []
    for box in sorted(set(boxes)):
        for i, o in enumerate(out):
            if (min(box[2], o[2]) > max(box[0], o[0])
                    and min(box[3], o[3]) - max(box[1], o[1]) > 0.6 * min(box[3] - box[1], o[3] - o[1])):
                out[i] = (min(box[0], o[0]), min(box[1], o[1]), max(box[2], o[2]), max(box[3], o[3]))
                break
        else:
            out.append(box)
    return out


def read(ocr: OcrEngine, bgr: np.ndarray) -> list[Line]:
    return ocr.recognize(bgr, chars=True)
