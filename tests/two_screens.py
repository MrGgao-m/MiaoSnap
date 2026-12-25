"""在两块缩放比例不同的虚拟屏幕之间拖动贴图。由 test_two_screens.py 在单独的进程里运行。"""
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtWidgets import QApplication

from miaosnap.pin import PinWindow

app = QApplication([])
a, b = app.screens()
assert (a.devicePixelRatio(), b.devicePixelRatio()) == (1.5, 1.0), (a.devicePixelRatio(), b.devicePixelRatio())
image = QImage(600, 300, QImage.Format.Format_RGB32)
image.fill(Qt.GlobalColor.red)
image.setDevicePixelRatio(1.5)  # 在 150% 的屏幕上截的
pin = PinWindow(image, a.geometry().topLeft() + QPoint(100, 100))
pin.show()
app.processEvents()


def pixels():
    k = pin.devicePixelRatioF()
    return round(pin.width() * k), round(pin.height() * k)


def mouse(kind, point, held=Qt.MouseButton.LeftButton):
    button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
    app.sendEvent(pin, QMouseEvent(kind, QPointF(point - pin.pos()), QPointF(point), button, held,
                                   Qt.KeyboardModifier.NoModifier))
    for _ in range(3):
        app.processEvents()


def carry(start, end):
    """抓住图片正中拖过去，返回拖完后鼠标在图片上的相对位置。"""
    mouse(QEvent.Type.MouseButtonPress, start)
    for i in range(1, 21):
        mouse(QEvent.Type.MouseMove, start + (end - start) * i / 20)
    spot = end - pin.pos()
    mouse(QEvent.Type.MouseButtonRelease, end, Qt.MouseButton.NoButton)
    return spot.x() / pin.width(), spot.y() / pin.height()


assert pixels() == (600, 300) and pin.width() == 400, (pixels(), pin.size(), pin.pos(), pin.devicePixelRatioF(),
                                                               pin.screen().name(), a.geometry(), b.geometry())
spot = carry(pin.geometry().center(), b.geometry().center())
assert pin.devicePixelRatioF() == 1.0 and pixels() == (600, 300), (pin.devicePixelRatioF(), pixels())
assert abs(spot[0] - 0.5) < 0.02 and abs(spot[1] - 0.5) < 0.02, spot
pin.zoom(0.5, QPoint(0, 0))
assert pixels() == (300, 150)
spot = carry(pin.geometry().center(), a.geometry().center())
assert pin.devicePixelRatioF() == 1.5 and pixels() == (300, 150), (pin.devicePixelRatioF(), pixels())
assert abs(spot[0] - 0.5) < 0.02
other = PinWindow(image, b.geometry().center())  # 直接在另一块屏幕上出现
other.show()
for _ in range(3):
    app.processEvents()
assert (other.width(), other.height()) == (600, 300)

# 系统在换屏之后又擅自改了大小，也要改回来
pin.resize(pin.width() * 3 // 2, pin.height() * 3 // 2)
for _ in range(3):
    app.processEvents()
assert pixels() == (300, 150), pixels()

# 尺寸不能被 1.5 整除时，图片也必须逐像素照搬，不能拉伸
odd = QImage(301, 200, QImage.Format.Format_RGB32)
for y in range(200):
    for x in range(301):
        odd.setPixelColor(x, y, Qt.GlobalColor.white if (x + y) % 2 else Qt.GlobalColor.black)
sharp = PinWindow(odd, a.geometry().topLeft() + QPoint(30, 30))
sharp.show()
for _ in range(3):
    app.processEvents()
assert sharp.devicePixelRatioF() == 1.5
got = sharp.grab().toImage()
assert got.width() >= 301 and got.height() >= 200
bad = sum(got.pixelColor(x, y) != odd.pixelColor(x, y) for y in range(3, 196) for x in range(3, 297))
assert bad == 0, bad
print("OK")
