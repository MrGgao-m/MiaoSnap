"""画出各种风格的表格截图，用来测试表格识别。"""
import os

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter

from miaosnap.render import to_bgr

DATA = [["序号", "客户姓名", "性别", "年龄", "会员卡号", "部门", "费用"],
        ["1", "张三", "男", "45", "0012345678", "市场一部", "1,280.50"],
        ["2", "李晓梅", "女", "8", "0012345679", "客户服务", "96.00"],
        ["3", "王建国", "男", "67", "0012345680", "产品研发", "15,300.00"],
        ["4", "欧阳明月", "女", "32", "", "信息技术部", "0.00"],
        ["5", "赵六", "男", "5", "0012345682", "行政后勤", "350.00"]]
WIDTHS = [60, 110, 60, 60, 130, 120, 110]


def family():
    path = os.environ.get("MIAOSNAP_TEST_FONT")
    if not path:
        return "Microsoft YaHei"
    return QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(path))[0]


def draw(data=DATA, widths=WIDTHS, style="grid", row=36, size=14, spans=(), pad=(10, 10), dark=False,
         line="#dcdfe6", right=(), title=""):
    """spans：(行, 列, 行数, 列数)。style：grid 全框线，rows 只有横线，zebra 斑马纹，plain 没有线，three 三线表。"""
    x0, y0 = pad
    top = y0 + (40 if title else 0)
    w, h = sum(widths) + 2 * x0, top + row * len(data) + y0
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(QColor("#1f2329" if dark else "white"))
    p = QPainter(img)
    font = QFont(family())
    font.setPixelSize(size)
    p.setFont(font)
    ink = QColor("#e8eaed" if dark else "#303133")
    if title:
        p.setPen(ink)
        p.drawText(QRect(x0, y0, w - 2 * x0, 36), int(Qt.AlignmentFlag.AlignCenter), title)
    xs = [x0 + sum(widths[:i]) for i in range(len(widths) + 1)]
    ys = [top + row * i for i in range(len(data) + 1)]
    if not dark and style in ("grid", "rows", "zebra"):
        p.fillRect(xs[0], ys[0], xs[-1] - xs[0], row, QColor("#f5f7fa"))
    if style == "zebra":
        for i in range(2, len(data), 2):
            p.fillRect(xs[0], ys[i], xs[-1] - xs[0], row, QColor("#fafafa"))
    covered = {(r + i, c + j): (r, c) for r, c, n, m in spans for i in range(n) for j in range(m)}
    big = {(r, c): (n, m) for r, c, n, m in spans}
    for r, cells in enumerate(data):
        for c, text in enumerate(cells):
            if covered.get((r, c), (r, c)) != (r, c):
                continue
            n, m = big.get((r, c), (1, 1))
            box = QRect(xs[c], ys[r], xs[c + m] - xs[c], ys[r + n] - ys[r])
            p.setPen(QColor(line))
            if style == "grid":
                p.drawRect(box)
            elif style == "rows" or style == "three" and r in (0, len(data) - 1):
                p.drawLine(box.left(), ys[r + n], xs[c + m] - 1, ys[r + n])
                if style == "three" and r == 0:
                    p.drawLine(box.left(), ys[0], xs[c + m] - 1, ys[0])
            p.setPen(ink)
            align = Qt.AlignmentFlag.AlignCenter if (r, c) in big or r == 0 else (
                Qt.AlignmentFlag.AlignRight if c in right else Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter
            p.drawText(box.adjusted(8, 0, -8, 0), int(align | Qt.TextFlag.TextWordWrap), text)
    p.end()
    return to_bgr(img)
