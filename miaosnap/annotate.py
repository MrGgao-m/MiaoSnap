"""标注图形。坐标是遮罩窗口的逻辑坐标。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPolygonF, QTransform)


@dataclass
class Shape:
    kind: str  # number | marker | spotlight | rect | ellipse | arrow | pen | text | mosaic
    color: QColor
    width: int
    points: list[QPointF] = field(default_factory=list)
    text: str = ""
    form: str = "rect"  # 聚光灯和马赛克的形状：rect | ellipse | free（圈选） | brush（涂抹）
    coarse: bool = False  # 自动打码用更大的格子，号码完全看不出来

    @property
    def box(self) -> QRectF:
        if self.form in ("free", "brush") or self.kind == "line":
            return QPolygonF(self.points).boundingRect()
        if self.kind == "magnify":
            return QRectF(self.points[0], self.points[1 if len(self.points) > 1 else 0]).normalized()
        return QRectF(self.points[0], self.points[-1]).normalized()

    def is_trivial(self) -> bool:
        if self.kind == "number":
            return False
        if self.kind == "text":
            return not self.text.strip()
        if self.form == "brush":
            return False
        if self.kind in ("pen", "marker"):
            return len(self.points) < 2
        if self.kind == "line" and len(self.points) < 2:
            return True
        return self.box.width() < 3 and self.box.height() < 3

    @property
    def radius(self) -> float:
        """序号圆圈的半径。"""
        return 8 + self.width * 1.5

    @property
    def line_width(self) -> float:
        return {"marker": 8 + self.width * 2, "spotlight": 1}.get(self.kind, self.width)

    @property
    def factor(self) -> float:
        """放大镜的倍数。"""
        return 1 + self.width * 0.25

    @property
    def lens(self) -> QRectF:
        """放大镜显示放大内容的位置；points 依次是取景框的两个角和放大图的中心。"""
        if self.kind != "magnify" or len(self.points) < 3:
            return QRectF()
        size = self.box.size() * self.factor
        return QRectF(self.points[2] - QPointF(size.width() / 2, size.height() / 2), size)

    def outline(self) -> QPainterPath:
        """图形的轮廓，用于点选和画选中框。"""
        path = QPainterPath()
        if self.kind == "ellipse":
            path.addEllipse(self.box)
        elif self.kind in ("spotlight", "mosaic"):
            path = self.region()
        elif self.kind == "magnify":
            path.addPath(self.frame(self.box))
            path.addPath(self.frame(self.lens))
        elif self.kind == "text":
            size = QFontMetricsF(text_font(self.width)).size(0, self.text)
            path.addRect(QRectF(self.points[0], size))
        elif self.kind == "number":
            path.addEllipse(self.points[0], self.radius, self.radius)
        elif self.kind in ("pen", "marker", "arrow", "line"):
            path.addPolygon(QPolygonF(self.points))
        else:
            path.addRect(self.box)
        return path

    @property
    def brush(self) -> float:
        """涂抹马赛克的笔刷宽度。"""
        return 12 + self.width * 3

    def region(self) -> QPainterPath:
        """聚光灯照亮的范围，或马赛克遮住的范围。"""
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)  # 圈画交叉时，里面也算照亮
        if self.form == "free":
            path.addPolygon(QPolygonF(self.points))
            path.closeSubpath()
        elif self.form == "brush":
            line = QPainterPath(self.points[0])
            for point in self.points[1:]:
                line.lineTo(point)
            if len(self.points) == 1:  # 原地点一下，涂一个圆点
                path.addEllipse(self.points[0], self.brush / 2, self.brush / 2)
                return path
            stroker = QPainterPathStroker()
            stroker.setWidth(self.brush)
            stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
            stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            path.addPath(stroker.createStroke(line))
        elif self.form == "ellipse":
            path.addEllipse(self.box)
        elif self.kind == "mosaic":
            path.addRect(self.box)
        else:
            path.addRoundedRect(self.box, 6, 6)
        return path

    def hit(self, pos: QPointF) -> bool:
        if self.frame(self.lens).contains(pos):
            return True
        path = self.outline()
        if self.kind in ("text", "mosaic", "number"):
            return path.contains(pos)
        stroker = QPainterPathStroker()
        stroker.setWidth(self.line_width + 10)  # 细线也容易点中
        return stroker.createStroke(path).contains(pos)

    def draw(self, p: QPainter, base: QImage) -> None:
        """base 是未标注的整屏截图，马赛克从它取像素。"""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(self.color, self.width, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.kind == "rect":
            p.drawRect(self.box)
        elif self.kind == "ellipse":
            p.drawEllipse(self.box)
        elif self.kind in ("pen", "line"):
            p.drawPolyline(QPolygonF(self.points))
        elif self.kind == "marker":
            # 正片叠底：下面的文字仍然清楚，同一笔重叠处不会加深
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
            p.setPen(QPen(self.color, self.line_width, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(QPolygonF(self.points))
        elif self.kind == "number":
            self._draw_number(p)
        elif self.kind == "arrow":
            self._draw_arrow(p)
        elif self.kind == "text":
            p.setFont(text_font(self.width))
            p.drawText(QRectF(self.points[0].x(), self.points[0].y(), 4000, 200),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop), self.text)
        elif self.kind == "magnify":
            self._draw_frames(p)
        elif self.kind == "mosaic":
            self._draw_mosaic(p, base)
        p.restore()

    def _draw_number(self, p: QPainter) -> None:
        r, c = self.radius, self.points[0]
        light = self.color.lightness() > 170
        p.setPen(QPen(QColor("#8a919c") if light else self.color, 1))
        p.setBrush(self.color)
        p.drawEllipse(c, r, r)
        font = QFont()
        font.setBold(True)
        font.setPixelSize(max(8, round(r * (1.2 if len(self.text) < 2 else 0.95))))
        p.setFont(font)
        p.setPen(QColor("black") if light else QColor("white"))
        p.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), int(Qt.AlignmentFlag.AlignCenter), self.text)

    def _draw_arrow(self, p: QPainter) -> None:
        a, b = self.points[0], self.points[-1]
        length = math.hypot(b.x() - a.x(), b.y() - a.y())
        if length < 1:
            return
        ux, uy = (b.x() - a.x()) / length, (b.y() - a.y()) / length
        head = min(6 + self.width * 3, length)
        neck = QPointF(b.x() - ux * head, b.y() - uy * head)
        half = head * 0.5
        p.drawLine(a, neck)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.color)
        p.drawPolygon(QPolygonF([b, QPointF(neck.x() - uy * half, neck.y() + ux * half),
                                 QPointF(neck.x() + uy * half, neck.y() - ux * half)]))

    def frame(self, rect: QRectF) -> QPainterPath:
        """放大镜的取景框或放大图的外形：圆角矩形或椭圆。"""
        path = QPainterPath()
        if rect.isEmpty():
            return path
        if self.form == "ellipse":
            path.addEllipse(rect)
        else:
            path.addRoundedRect(rect, LENS_ROUND, LENS_ROUND)
        return path

    def _draw_frames(self, p: QPainter) -> None:
        """取景框、放大图的边框和两者之间的连线。放大的内容由 _ground 画。"""
        box, lens = self.box, self.lens
        p.setPen(QPen(self.color, 1.5))
        p.drawPath(self.frame(box))
        if lens.isEmpty():
            return
        p.setPen(QPen(self.color, 2))
        p.drawPath(self.frame(lens))
        if not lens.intersects(box):
            round_ = self.form == "ellipse"
            p.drawLine(_toward(box, lens.center(), round_), _toward(lens, box.center(), round_))

    def _draw_mosaic(self, p: QPainter, base: QImage) -> None:
        dpr = base.devicePixelRatio()
        region = self.region()
        src = physical(region.boundingRect(), dpr).intersected(base.rect())
        if src.isEmpty():
            return
        cell = max(8, int(10 * dpr), src.height() if self.coarse else 0)
        part = base.copy(src)
        small = part.scaled(max(1, src.width() // cell), max(1, src.height() // cell),
                            Qt.AspectRatioMode.IgnoreAspectRatio,
                            Qt.TransformationMode.SmoothTransformation)
        small.setDevicePixelRatio(1)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        if self.form != "rect":
            p.setClipPath(region, Qt.ClipOperation.IntersectClip)
        target = QRectF(src.x() / dpr, src.y() / dpr, src.width() / dpr, src.height() / dpr)
        p.drawImage(target, small, QRectF(small.rect()))


LENS_ROUND = 5
ERASABLE = ("pen", "marker", "line")  # 橡皮擦可以擦掉一部分的线条


def _gap(p: QPointF, a: QPointF, b: QPointF) -> float:
    """点到线段的距离。"""
    d = b - a
    size = d.x() ** 2 + d.y() ** 2
    t = min(max(((p.x() - a.x()) * d.x() + (p.y() - a.y()) * d.y()) / size, 0), 1) if size else 0
    return math.hypot(p.x() - a.x() - d.x() * t, p.y() - a.y() - d.y() * t)


def erase(shape: Shape, a: QPointF, b: QPointF, size: float) -> list[Shape] | None:
    """橡皮从 a 擦到 b 后线条剩下的几段；没有碰到时返回 None。"""
    if shape.kind not in ERASABLE:
        return None
    reach = (size + shape.line_width) / 2
    near = QRectF(a, b).normalized().adjusted(-reach, -reach, reach, reach)
    box = QPolygonF(shape.points).boundingRect().adjusted(-1, -1, 1, 1)  # 横线、竖线的外框没有面积
    if not near.intersects(box):
        return None
    dense = [shape.points[0]]  # 长线段先切细，才能从中间擦断
    for start, end in zip(shape.points, shape.points[1:]):
        steps = max(1, math.ceil(math.hypot(end.x() - start.x(), end.y() - start.y()) / 2))
        dense += [start + (end - start) * (k / steps) for k in range(1, steps + 1)]
    runs: list[list[QPointF]] = [[]]
    for p in dense:
        if _gap(p, a, b) > reach:
            runs[-1].append(p)
        elif runs[-1]:
            runs.append([])
    if len(runs) == 1 and len(runs[0]) == len(dense):
        return None
    return [replace(shape, points=r) for r in runs if len(r) > 1]


def _toward(box: QRectF, target: QPointF, ellipse: bool = False) -> QPointF:
    """从 box 中心指向 target 时，与边框的交点。"""
    d = target - box.center()
    if ellipse:
        return box.center() + d / max(math.hypot(d.x() / (box.width() / 2), d.y() / (box.height() / 2)), 1e-6)
    k = min(box.width() / 2 / max(abs(d.x()), 1e-6), box.height() / 2 / max(abs(d.y()), 1e-6))
    return box.center() + d * k


def place_lens(shape: Shape, area: QRectF) -> Shape:
    """给刚框好的放大镜找位置：右、左、下、上，哪边放得下放哪边；太大时降低倍数。"""
    box, gap = shape.box, 24
    most = min(area.width() * 0.9 / box.width(), area.height() * 0.9 / box.height())
    width = min(shape.width, max(1, int((most - 1) / 0.25)))
    shape = replace(shape, width=width)
    w, h = box.width() * shape.factor, box.height() * shape.factor
    c = box.center()
    spots = [QPointF(box.right() + gap + w / 2, c.y()), QPointF(box.left() - gap - w / 2, c.y()),
             QPointF(c.x(), box.bottom() + gap + h / 2), QPointF(c.x(), box.top() - gap - h / 2)]

    def inside(q: QPointF) -> QPointF:
        x = min(max(q.x(), area.left() + w / 2 + 2), max(area.right() - w / 2 - 2, area.left() + w / 2 + 2))
        y = min(max(q.y(), area.top() + h / 2 + 2), max(area.bottom() - h / 2 - 2, area.top() + h / 2 + 2))
        return QPointF(x, y)

    def overlap(q: QPointF) -> float:
        r = QRectF(q.x() - w / 2, q.y() - h / 2, w, h).intersected(box)
        return r.width() * r.height()

    best = min((inside(q) for q in spots), key=overlap)
    return replace(shape, points=[*shape.points[:2], best])


def _ground(base: QImage, shapes: list[Shape]) -> QImage:
    """画好马赛克和放大内容的底图。放大镜只能取打过码的画面，不能把遮住的内容放大出来。"""
    ground = base.copy()

    def paint(shape: Shape, source: QImage) -> None:
        q = QPainter(ground)
        if shape.kind == "mosaic":
            shape.draw(q, source)
        else:
            k, box = source.devicePixelRatio(), shape.box
            q.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            q.setClipPath(shape.frame(shape.lens))
            q.drawImage(shape.lens, source, QRectF(box.x() * k, box.y() * k, box.width() * k, box.height() * k))
        q.end()

    for shape in shapes:
        if shape.kind == "mosaic":
            paint(shape, base)
    clean = ground.copy()
    lenses: list[QRectF] = []
    for shape in shapes:
        if shape.kind == "magnify" and not shape.lens.isEmpty():
            paint(shape, clean)
            lenses.append(shape.lens)
        elif shape.kind == "mosaic" and any(shape.region().boundingRect().intersects(l) for l in lenses):
            paint(shape, ground.copy())  # 后来在放大图上打的码，要遮住放大的内容
    return ground


def next_number(shapes: list[Shape]) -> str:
    return str(max((int(s.text) for s in shapes if s.kind == "number"), default=0) + 1)


def draw_shapes(p: QPainter, base: QImage, shapes: list[Shape], area: QRectF) -> None:
    """按正确的层次画出全部标注：马赛克在最下，聚光灯压暗其余部分，其他标注保持明亮。"""
    lenses = [s for s in shapes if s.kind == "magnify" and not s.lens.isEmpty()]
    if lenses:
        k = base.devicePixelRatio()
        src = physical(area, k).intersected(base.rect())
        p.drawImage(QRectF(src.x() / k, src.y() / k, src.width() / k, src.height() / k),
                    _ground(base, shapes), QRectF(src))
    else:
        for shape in shapes:
            if shape.kind == "mosaic":
                shape.draw(p, base)
    lights = [s.region() for s in shapes if s.kind == "spotlight"]
    if lights:
        shade, holes = QPainterPath(), QPainterPath()
        shade.addRect(area)
        for light in lights:
            holes = holes.united(light)
        for lens in lenses:
            holes = holes.united(lens.frame(lens.lens))
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillPath(shade.subtracted(holes), QColor(0, 0, 0, 135))
        p.restore()
    for shape in shapes:
        if shape.kind not in ("mosaic", "spotlight"):
            shape.draw(p, base)


def text_size(width: int) -> int:
    return 12 + width * 3


def text_font(width: int) -> QFont:
    font = QFont()
    font.setPixelSize(text_size(width))
    return font


def physical(rect: QRectF, dpr: float) -> QRect:
    x0, y0 = round(rect.left() * dpr), round(rect.top() * dpr)
    x1 = round((rect.left() + rect.width()) * dpr)
    y1 = round((rect.top() + rect.height()) * dpr)
    return QRect(x0, y0, x1 - x0, y1 - y0)


def make_stamp(mode: str) -> str:
    formats = {"datetime": "%Y-%m-%d %H:%M", "date": "%Y-%m-%d"}
    return datetime.now().strftime(formats[mode]) if mode in formats else ""


@dataclass
class Watermark:
    on: bool = False
    text: str = ""
    style: str = "tile"
    opacity: int = 25
    stamp: str = ""  # 截图时的日期时间，跟在文字后面

    @property
    def label(self) -> str:
        return " ".join(t for t in (self.text.strip(), self.stamp) if t)

    def draw(self, p: QPainter, area: QRectF) -> None:
        """画在 area 范围内。平铺用中灰色，深浅背景上都能看见。"""
        text = self.label
        if not self.on or not text:
            return
        p.save()
        p.setClipRect(area, Qt.ClipOperation.IntersectClip)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(min(max(self.opacity, 5), 100) / 100)
        font = QFont()
        font.setPixelSize(16)
        p.setFont(font)
        width = p.fontMetrics().horizontalAdvance(text)
        if self.style == "corner":
            p.setOpacity(min(1.0, p.opacity() * 2))
            box = area.adjusted(8, 6, -10, -8)
            flags = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
            p.setPen(QColor(0, 0, 0))
            p.drawText(box.translated(1, 1), flags, text)
            p.setPen(QColor(255, 255, 255))
            p.drawText(box, flags, text)
        else:
            p.setPen(QColor(128, 128, 128))
            p.translate(area.center())
            p.rotate(-25)
            turn = QTransform().rotate(-25)
            m = width / 2 + 20
            near = QRectF(-area.width() / 2 - m, -area.height() / 2 - m,
                          area.width() + 2 * m, area.height() + 2 * m)
            reach = math.hypot(area.width(), area.height()) / 2
            step_x, step_y = width + 60, 70
            rows, cols = math.ceil(reach / step_y), math.ceil(reach / step_x) + 1
            for r in range(-rows, rows + 1):
                shift = step_x / 2 if r % 2 else 0
                for c in range(-cols, cols + 1):
                    at = QPointF(c * step_x + shift, r * step_y)
                    if near.contains(turn.map(at)):  # 长图很大，只画看得见的
                        p.drawText(at + QPointF(-width / 2, 6), text)
        p.restore()


def stamp_image(image: QImage, mark: Watermark) -> QImage:
    out = image.convertToFormat(QImage.Format.Format_RGB32)
    p = QPainter(out)
    mark.draw(p, QRectF(0, 0, out.width() / out.devicePixelRatio(), out.height() / out.devicePixelRatio()))
    p.end()
    return out


def compose(base: QImage, selection: QRect | QRectF, shapes: list[Shape],
            watermark: Watermark | None = None) -> QImage:
    """裁出选区并画上标注，结果保留原始像素和 devicePixelRatio。"""
    dpr = base.devicePixelRatio()
    src = physical(QRectF(selection), dpr).intersected(base.rect())
    out = base.copy(src).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    out.setDevicePixelRatio(dpr)
    painter = QPainter(out)
    painter.translate(-src.x() / dpr, -src.y() / dpr)
    draw_shapes(painter, base, shapes, QRectF(selection))
    if watermark:
        watermark.draw(painter, QRectF(selection))
    painter.end()
    return out


def bake(image: QImage, shown: QRectF, shapes: list[Shape]) -> QImage:
    """图片缩放后显示在 shown 位置时画的标注，按比例画回原图，原图的清晰度不变。"""
    base = QImage(image)
    base.setDevicePixelRatio(image.width() / shown.width())
    out = base.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    moved = [replace(s, points=[p - shown.topLeft() for p in s.points]) for s in shapes]
    painter = QPainter(out)
    draw_shapes(painter, base, moved, QRectF(QPointF(0, 0), shown.size()))
    painter.end()
    out.setDevicePixelRatio(image.devicePixelRatio())
    return out
