"""QImage 与 numpy 互转，以及把译文画回原图。"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter

from .ocr import Block

FLAGS = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


def to_bgr(image: QImage) -> np.ndarray:
    img = image.convertToFormat(QImage.Format.Format_RGB888)
    arr = np.frombuffer(img.constBits(), np.uint8, img.sizeInBytes())
    arr = arr.reshape(img.height(), img.bytesPerLine())[:, :img.width() * 3]
    return arr.reshape(img.height(), img.width(), 3)[:, :, ::-1].copy()


def block_colors(bgr: np.ndarray, rect: QRect) -> tuple[QColor, QColor]:
    """背景取区域四边的中位数，文字取和背景差别最大的那部分像素。"""
    area = bgr[rect.top():rect.bottom() + 1, rect.left():rect.right() + 1].astype(int)
    edge = np.concatenate([area[0], area[-1], area[:, 0], area[:, -1]])
    bg = np.median(edge, axis=0)
    pixels = area.reshape(-1, 3)
    dist = np.abs(pixels - bg).sum(axis=1)
    fg = np.median(pixels[dist >= max(dist.max() * 0.8, 1)], axis=0) if dist.max() > 60 else (
        np.zeros(3) if bg.mean() > 127 else np.full(3, 255))
    return (QColor(int(bg[2]), int(bg[1]), int(bg[0])), QColor(int(fg[2]), int(fg[1]), int(fg[0])))


def _fits(text: str, size: int, box: QRectF) -> bool:
    font = QFont()
    font.setPixelSize(size)
    need = QFontMetricsF(font).boundingRect(QRectF(0, 0, box.width(), 1e6), FLAGS, text)
    return need.width() <= box.width() + 0.5 and need.height() <= box.height() + 0.5


def fit_font(text: str, box: QRectF, largest: int, smallest: int = 9) -> int:
    low, high = smallest, max(largest, smallest)
    while low < high:
        mid = (low + high + 1) // 2
        if _fits(text, mid, box):
            low = mid
        else:
            high = mid - 1
    return low


def _room_right(rect: QRect, others: list[QRect], width: int) -> int:
    """单行译文变长时，能向右借到哪里。"""
    limit = width - 1
    for o in others:
        if o.left() > rect.right() and o.top() <= rect.bottom() and o.bottom() >= rect.top():
            limit = min(limit, o.left() - 4)
    return max(limit, rect.right())


def render_translation(image: QImage, blocks: list[Block]) -> QImage:
    dpr = image.devicePixelRatio()
    out = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    out.setDevicePixelRatio(1)
    bgr = to_bgr(image)
    rects = []
    for b in blocks:
        x0, y0, x1, y1 = b.rect
        rects.append(QRect(int(x0) - 2, int(y0) - 1, int(x1 - x0) + 5, int(y1 - y0) + 3)
                     .intersected(out.rect()))
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    for i, (block, rect) in enumerate(zip(blocks, rects)):
        if not block.translation or rect.isEmpty():
            continue
        bg, fg = block_colors(bgr, rect)
        largest = max(9, int(np.median([l.h for l in block.lines]) * 0.8))
        box = QRectF(rect)
        size = fit_font(block.translation, box, largest)
        if len(block.lines) == 1 and size < largest:
            box.setRight(_room_right(rect, rects[:i] + rects[i + 1:], out.width()))
            size = fit_font(block.translation, box, largest)
        font = QFont()
        font.setPixelSize(size)
        painter.setFont(font)
        used = QFontMetricsF(font).boundingRect(box, FLAGS, block.translation)
        painter.fillRect(QRectF(rect).united(used.intersected(box)), bg)
        painter.setPen(fg)
        painter.drawText(box, FLAGS, block.translation)
    painter.end()
    out.setDevicePixelRatio(dpr)
    return out
