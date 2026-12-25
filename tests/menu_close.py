"""由 test_v8.py 在独立进程里运行：在真实事件循环中用右键菜单关闭贴图，程序不能崩溃。"""
import sys

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QContextMenuEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

app = QApplication([])
app.setQuitOnLastWindowClosed(False)

from miaosnap.app import Controller  # noqa: E402
from miaosnap.config import Config  # noqa: E402
from miaosnap.ocr import Block, Line  # noqa: E402

LABEL, ON_PANEL = sys.argv[1], sys.argv[2] == "panel"
controller = Controller(Config())
image = QImage(300, 200, QImage.Format.Format_RGB32)
image.fill(QColor("white"))
rounds = 0


def pick():
    menu = app.activePopupWidget()
    action = next(a for a in menu.actions() if a.text() == LABEL)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     menu.actionGeometry(action).center())


def step():
    global rounds
    if rounds:
        assert len(controller.pins) == (0 if LABEL == "关闭" else rounds), controller.pins
    rounds += 1
    if rounds > 4:
        print("alive")
        app.quit()
        return
    pin = controller.add_pin(image.copy(), QPoint(50, 50))
    if ON_PANEL:  # 没有文字面板的贴图才会崩溃，所以分开测
        pin.set_text([Block([Line("hello", 10, 10, 90, 30)])])
    target = pin.panel.viewport() if ON_PANEL else pin
    at = QPoint(20, 20)
    QTimer.singleShot(60, pick)
    app.postEvent(target, QContextMenuEvent(QContextMenuEvent.Reason.Mouse, at, target.mapToGlobal(at)))


timer = QTimer()
timer.timeout.connect(step)
timer.start(250)
app.exec()
