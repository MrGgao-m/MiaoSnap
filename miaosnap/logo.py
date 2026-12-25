"""程序图标：蓝底上的选框、鼠标箭头和一颗星光。托盘、窗口、安装程序和 exe 都用它。"""
from __future__ import annotations

import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

SIZES = (16, 20, 24, 32, 48, 64, 128, 256)


def pixmap(size: int) -> QPixmap:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 64, size / 64)
    small = size <= 32  # 小图标占满画面、线条加粗，托盘里才看得清
    edge = 0 if small else 3
    back = QLinearGradient(0, 0, 64, 64)
    back.setColorAt(0, QColor("#3b9bff"))
    back.setColorAt(1, QColor("#1463d8"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(back)
    p.drawRoundedRect(QRectF(edge, edge, 64 - 2 * edge, 64 - 2 * edge), 14, 14)
    near, far, arm = (14, 50, 11) if small else (17, 47, 10)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor("white"), 6.5 if small else 5.5, Qt.PenStyle.SolidLine,
                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    for x, y, dx, dy in ((near, near, 1, 1), (near, far, 1, -1)):  # 右边留给星光和箭头
        p.drawPolyline(QPolygonF([QPointF(x, y + dy * arm), QPointF(x, y), QPointF(x + dx * arm, y)]))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#ffd84d"))
    x, y, r = far - 2, near + 3, 13 if small else 11.5
    star = QPainterPath(QPointF(x, y - r))
    for tip in (QPointF(x + r, y), QPointF(x, y + r), QPointF(x - r, y), QPointF(x, y - r)):
        star.quadTo(QPointF(x, y), tip)
    p.drawPath(star)
    p.setBrush(QColor("white"))
    grow = 1.15 if small else 1
    p.translate(29, 28)
    p.scale(grow, grow)
    p.drawPolygon(QPolygonF([QPointF(0, 0), QPointF(21, 9), QPointF(12, 12.5), QPointF(8.5, 22)]))
    p.end()
    return pix


def app_icon() -> QIcon:
    icon = QIcon()
    for size in SIZES:
        icon.addPixmap(pixmap(size))
    return icon


def write_ico(path: Path) -> None:
    """一个文件里放多种尺寸。Qt 自己只会写一种。"""
    images = []
    for size in SIZES:
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not pixmap(size).save(buffer, "PNG"):
            raise OSError("图标生成失败")
        images.append((size, bytes(data)))
    at, head, body = 6 + 16 * len(images), struct.pack("<HHH", 0, 1, len(images)), b""
    for size, data in images:
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), at + len(body))
        body += data
    path.write_bytes(head + body)
