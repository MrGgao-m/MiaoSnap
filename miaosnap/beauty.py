"""截图美化：圆角、阴影和带背景的边距。"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QTransform

# 名称 -> (提示, 颜色)。没有颜色是透明，一个是纯色，两个是渐变
BACKS = {"white": ("白色", ("#ffffff",)), "gray": ("浅灰", ("#eef0f3",)), "blue": ("蓝紫渐变", ("#6a8dff", "#a56bff")),
         "warm": ("橙粉渐变", ("#ffb36b", "#ff6f91")), "green": ("青绿渐变", ("#5ee7b7", "#4aa8ff")),
         "dark": ("深色", ("#23272e",)), "none": ("透明（保存为 PNG 时有效）", ())}


def see_through(image: QImage) -> bool:
    """四个角是否透明。截图都带有透明通道，只看格式分不出来。"""
    if not image.hasAlphaChannel() or image.isNull():
        return False
    right, bottom = image.width() - 1, image.height() - 1
    return any(image.pixelColor(x, y).alpha() < 255 for x in (0, right) for y in (0, bottom))


def white_under(image: QImage) -> QImage:
    """透明处垫上白色：不认透明的程序会直接显示底下的颜色，默认是黑色，很难看。"""
    out = image.convertToFormat(QImage.Format.Format_ARGB32)
    data = np.frombuffer(out.bits(), np.uint8, out.sizeInBytes()).reshape(out.height(), out.width(), 4)
    data[data[:, :, 3] == 0] = (255, 255, 255, 0)
    return out


@dataclass
class Beauty:
    on: bool = False
    radius: int = 10  # 图片的圆角。以下几项都是逻辑像素
    shadow: int = 16
    margin: int = 32
    back: str = "blue"
    outer: int = 16  # 最外面背景的圆角

    def dump(self) -> str:
        return f"{int(self.on)},{self.radius},{self.shadow},{self.margin},{self.back},{self.outer}"

    @classmethod
    def load(cls, text: str) -> "Beauty":
        if text.endswith(",10,16,32,white"):  # 0.9.1 的默认值，白底看不出效果，换成新的默认背景
            text = text.replace("white", cls.back)
        try:
            on, radius, shadow, margin, back, *more = text.split(",")
            outer = more[0] if more else cls.outer
            if back in BACKS:
                return cls(on == "1", *(min(max(int(v), 0), 100) for v in (radius, shadow, margin)), back,
                           min(max(int(outer), 0), 100))
        except ValueError:
            pass
        return cls()

    def brush(self, area: QRectF) -> QLinearGradient | QColor | None:
        colors = BACKS[self.back][1]
        if len(colors) < 2:
            return QColor(colors[0]) if colors else None
        flow = QLinearGradient(area.topLeft(), area.bottomRight())
        flow.setColorAt(0, QColor(colors[0]))
        flow.setColorAt(1, QColor(colors[1]))
        return flow

    def apply(self, image: QImage, zoom: float = 1.0, hole: bool = False) -> QImage:
        """hole 只画周围的背景和阴影，中间留空，用来在截图界面上直接显示效果。

        zoom 用于预览：图片已经缩小时，圆角和边距同样缩小。"""
        dpr = image.devicePixelRatio()
        k = dpr * zoom
        w, h = image.width(), image.height()
        m, blur = round(self.margin * k), round(self.shadow * k)
        out = QImage(w + 2 * m, h + 2 * m, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(Qt.GlobalColor.transparent)
        area = QRectF(out.rect())
        box = QRectF(m, m, w, h)
        radius = min(self.radius * k, min(w, h) / 2)
        p = QPainter(out)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        back = self.brush(area)
        if back is not None:
            p.fillRect(area, back)
        if blur and m:
            p.drawImage(0, 0, self._shade(out.width(), out.height(), box.translated(0, blur * 0.3), radius, blur))
        path = QPainterPath()
        path.addRoundedRect(box, radius, radius)
        if hole:
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
            p.fillPath(path, QColor(0, 0, 0))
        else:
            plain = QImage(image)
            plain.setDevicePixelRatio(1)
            paint = QBrush(plain)  # 用填充而不是裁剪，圆角边缘才平滑
            paint.setTransform(QTransform.fromTranslate(m, m))
            p.fillPath(path, paint)
        # 没有边距时外框就是图片本身，跟随图片的圆角
        corner = min(self.outer * k, min(area.width(), area.height()) / 2) if m else radius
        if corner:
            mask = QImage(out.size(), QImage.Format.Format_ARGB32_Premultiplied)
            mask.fill(Qt.GlobalColor.transparent)
            q = QPainter(mask)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor(0, 0, 0))
            q.drawRoundedRect(area, corner, corner)
            q.end()
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            p.drawImage(0, 0, mask)
        p.end()
        out.setDevicePixelRatio(dpr)
        if hole:
            return out
        if back is not None and not corner:
            return out.convertToFormat(QImage.Format.Format_RGB32)  # 不透明时不带透明通道，兼容性更好
        return white_under(out)

    @staticmethod
    def _shade(w: int, h: int, box: QRectF, radius: float, blur: int) -> QImage:
        """先缩小再模糊：阴影本来就是模糊的，大图也很快。"""
        step = max(1, min(blur // 4, 8))
        small = QImage(max(1, w // step), max(1, h // step), QImage.Format.Format_Grayscale8)
        small.fill(0)
        p = QPainter(small)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255))
        p.scale(small.width() / w, small.height() / h)
        p.drawRoundedRect(box, radius, radius)
        p.end()
        mask = np.frombuffer(small.constBits(), np.uint8, small.sizeInBytes()).reshape(small.height(), -1)
        mask = cv2.GaussianBlur(mask[:, :small.width()].copy(), (0, 0), max(blur / step / 2, 0.5))
        rgba = np.zeros((*mask.shape, 4), np.uint8)
        rgba[:, :, 3] = (mask * 0.38).astype(np.uint8)
        shade = QImage(rgba.data, mask.shape[1], mask.shape[0], mask.shape[1] * 4,
                       QImage.Format.Format_ARGB32_Premultiplied).copy()
        return shade.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
