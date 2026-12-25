"""图片存为 PDF：A4 纸，长图自动分页，尽量在空白处断开。"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QMarginsF, QRectF, QSizeF
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPainter, QPdfWriter

from .render import to_bgr

MARGIN = 10.0  # 页边距，毫米
DPI = 300


def page_breaks(bgr: np.ndarray, room: int) -> list[int]:
    """每页的起止行。从一页的末尾往上找最近的空白行，避免把一行字切成两半。"""
    height = len(bgr)
    cuts = [0]
    while height - cuts[-1] > room:
        end = cuts[-1] + room
        first = end - max(1, room // 4)
        part = bgr[first:end].astype(np.int16)
        # 左右相邻像素几乎没有变化的行就是空白行；表格的竖线很少，允许少量变化
        busy = (np.abs(np.diff(part, axis=1)).max(axis=2) > 24).mean(axis=1)
        calm = np.flatnonzero(busy <= max(busy.min(), 0.0) + 0.002)
        # 连续空白的中间最合适，取最靠下的一段
        last = calm[-1]
        start = last
        while start - 1 in calm[-400:] and last - start < 400:
            start -= 1
        cuts.append(first + int(start + last) // 2 + 1)
    return [*cuts, height]


def save_pdf(image: QImage, path: str) -> int:
    """返回页数。小图按原始大小放，不放大；太宽时缩小到纸张宽度，很宽的图用横向纸。"""
    w, h = image.width(), image.height()
    natural = w / (96 * max(image.devicePixelRatio(), 1.0)) * 25.4  # 毫米
    wide = natural > 210 - 2 * MARGIN and w > h * 1.2
    writer = QPdfWriter(path)
    writer.setCreator("MiaoSnap")
    writer.setResolution(DPI)
    writer.setPageLayout(QPageLayout(
        QPageSize(QPageSize.PageSizeId.A4),
        QPageLayout.Orientation.Landscape if wide else QPageLayout.Orientation.Portrait,
        QMarginsF(MARGIN, MARGIN, MARGIN, MARGIN), QPageLayout.Unit.Millimeter))
    room = QSizeF(writer.width(), writer.height())
    scale = min(natural / 25.4 * DPI, room.width()) / w  # 一个图片像素占多少个打印点
    if h * scale <= room.height() * 1.15:  # 只超出一点时缩小到一页，不为几行字多出一页
        scale = min(scale, room.height() / h)
        cuts = [0, h]
    else:
        cuts = page_breaks(to_bgr(image), int(room.height() / scale))
    plain = QImage(image)
    plain.setDevicePixelRatio(1)
    painter = QPainter()
    if not painter.begin(writer):
        raise OSError("PDF 写入失败")
    try:
        painter.setRenderHint(QPainter.RenderHint.LosslessImageRendering)  # 文字不能压出杂点
        left = (room.width() - w * scale) / 2
        for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
            if i:
                writer.newPage()
            painter.drawImage(QRectF(left, 0, w * scale, (b - a) * scale), plain.copy(0, a, w, b - a))
    finally:
        painter.end()
    return len(cuts) - 1
