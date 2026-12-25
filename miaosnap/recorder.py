"""对屏幕固定区域的连续抓取：长截图，以及录制的控制条。"""
from __future__ import annotations

import sys
import time

import cv2
import numpy as np
from PySide6.QtCore import QObject, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QGuiApplication, QImage, QPainter, QPixmap, QRegion)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from .config import Config, log
from .icons import SIZE, icon
from .pin import beside
from .record_core import MAX_SECONDS, RecordSession, ScreenGrabber
from .render import to_bgr
from .stitch import Stitcher, find_shift, signature, to_gray

FLOATING = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)


def exclude_from_capture(widget: QWidget) -> None:
    """让自己的提示窗口不出现在抓取结果里（Windows 10 2004 及以上）。"""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    fn = ctypes.WinDLL("user32").SetWindowDisplayAffinity
    fn.argtypes = [wintypes.HWND, wintypes.DWORD]
    if not fn(int(widget.winId()), 0x11):
        log.warning("当前系统不支持从截图中排除提示窗口")


def round_corners(widget: QWidget) -> None:
    """Windows 11 由系统画圆角和阴影，更早的系统保持直角。"""
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    value = ctypes.c_int(2)
    ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(wintypes.HWND(int(widget.winId())), wintypes.DWORD(33),
                                                  ctypes.byref(value), wintypes.DWORD(4))


def grab_region(rect: QRect) -> QImage:
    """rect 为桌面逻辑坐标。"""
    screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
    r = rect.translated(-screen.geometry().topLeft())
    return screen.grabWindow(0, r.x(), r.y(), r.width(), r.height()).toImage()


def from_bgr(array: np.ndarray, dpr: float = 1.0) -> QImage:
    data = np.ascontiguousarray(array)
    h, w = data.shape[:2]
    img = QImage(data.data, w, h, w * 3, QImage.Format.Format_BGR888).copy()
    img.setDevicePixelRatio(dpr)
    return img


class RegionFrame(QWidget):
    """区域外的一圈细边框，四角加粗，鼠标可以穿过。"""
    PAD, CORNER = 6, 22

    def __init__(self, region: QRect, color: str) -> None:
        super().__init__(None, FLOATING | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.color = QColor(color)
        n = self.PAD
        self.setGeometry(region.adjusted(-n, -n, n, n))
        box = self.rect()

        def ring(outer: int, inner: int) -> QRegion:
            return (QRegion(box.adjusted(outer, outer, -outer, -outer))
                    .subtracted(QRegion(box.adjusted(inner, inner, -inner, -inner))))

        c = self.CORNER
        corners = QRegion()
        for x in (0, box.width() - c):
            for y in (0, box.height() - c):
                corners = corners.united(QRegion(x, y, c, c))
        # 与区域隔开 1 像素，缩放取整时也不会截进来
        self.setMask(ring(3, n - 1).united(ring(1, n - 1).intersected(corners)))

    def paintEvent(self, _event) -> None:
        QPainter(self).fillRect(self.rect(), self.color)


class Panel(QWidget):
    """区域旁边的控制条，不抢焦点，滚轮仍作用于下面的窗口。"""

    def __init__(self, region: QRect, preview: bool = False) -> None:
        super().__init__(None, FLOATING)
        self.region = region
        self.setObjectName("panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setStyleSheet(PANEL_STYLE)
        root = self.root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)
        self.preview = QLabel() if preview else None
        if self.preview:
            self.preview.setFixedSize(180, 240)
            self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            root.addWidget(self.preview)
        self.label = QLabel()
        self.label.setMinimumWidth(180)
        root.addWidget(self.label)
        self.row = QHBoxLayout()
        self.row.setSpacing(4)
        root.addLayout(self.row)
        self.row.addStretch(1)

    def add(self, name: str, tip: str, slot, color: str = "#333a45") -> QToolButton:
        b = QToolButton(self)
        b.setIcon(icon(name, max(self.devicePixelRatioF(), 1.0), color))
        b.setIconSize(QSize(SIZE, SIZE))
        b.setToolTip(tip)
        b.clicked.connect(slot)
        self.row.addWidget(b)
        return b

    def place(self) -> None:
        self.adjustSize()
        screen = QGuiApplication.screenAt(self.region.center()) or QGuiApplication.primaryScreen()
        self.move(beside(self.region.adjusted(-8, -8, 8, 8), self.size(), screen.availableGeometry()))


class RegionTool(QObject):
    """长截图和录制的共同部分：边框、控制条、定时抓取。"""
    closed = Signal()
    COLOR, INTERVAL, PREVIEW = "#1a7fe8", 60, False

    def __init__(self, region: QRect, parent: QObject | None = None, grab=grab_region) -> None:
        super().__init__(parent)
        self.region, self.grab = region, grab
        self.frame = RegionFrame(region, self.COLOR)
        self.panel = Panel(region, self.PREVIEW)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(self.INTERVAL)
        self.timer.timeout.connect(self.tick)
        self.done = False

    def show(self) -> None:
        self.panel.place()
        for w in (self.frame, self.panel):
            w.show()
            exclude_from_capture(w)
        round_corners(self.panel)

    def tick(self) -> None:
        raise NotImplementedError

    def close(self) -> None:
        if self.done:
            return
        self.done = True
        self.timer.stop()
        for w in (self.frame, self.panel):
            w.close()
            w.deleteLater()
        self.closed.emit()


class AutoScroller:
    """根据每一帧的拼接结果决定何时滚、滚多少。画面停稳后才滚下一次，步长按实测距离调整。

    只往前滚，从不往回滚：页面来回跳会让人以为出了故障。靠小步起滚来避免滚过头。
    """
    STEADY, NO_MOVE, LOST = 2, 12, 30  # 单位是帧
    NOTCH, MOST = 3, 18  # 一格滚轮分成 3 份；一次最多滚 6 格

    def __init__(self, wheel, height: int) -> None:
        self.wheel, self.height = wheel, height  # wheel(n)：n 为滚轮格数，可以是小数，负数向后
        self.units = self.least = 1
        self.sent = 0  # 上次滚了几份，0 表示还没滚
        self.start_pos = 0
        self.idle = self.lost = self.misses = 0
        self.per_unit = 0.0

    def step(self, state: str, pos: int) -> str:
        """返回 run | bottom | stuck。"""
        if state == "lost":
            self.idle = 0
            self.lost += 1  # 可能只是滚动动画或加载中，等一会儿
            if self.lost < self.LOST:
                return "run"
            log.info("长截图对不上：位置 %d，上次滚 %d/3 格，每份 %.0f px，区域高 %d",
                     pos, self.sent, self.per_unit, self.height)
            return "stuck"
        self.lost = 0
        if state != "same":
            self.idle = 0
            return "run"
        self.idle += 1
        distance = pos - self.start_pos
        if self.sent and distance == 0:  # 滚了但没动
            if self.idle < self.NO_MOVE:
                return "run"
            if self.sent < self.NOTCH:  # 有的程序不认小于一格的滚动
                self.units = self.least = self.NOTCH
            else:
                self.misses += 1
                if self.misses >= 2:
                    return "bottom"
        elif self.idle < self.STEADY:
            return "run"
        elif self.sent and distance > 0:
            self.misses = 0
            self.per_unit = max(self.per_unit, distance / self.sent)
            # 一次不超过区域高度的 40%，保证前后两帧有足够的重叠；逐步加大，防止有的程序越滚越快
            wanted = int(self.height * 0.4 / self.per_unit)
            self.units = min(max(wanted, self.least), self.sent * 3, self.MOST)
            if self.units > self.NOTCH:
                self.units -= self.units % self.NOTCH  # 整格滚动，兼容性最好
        self.sent, self.start_pos, self.idle = self.units, pos, 0
        self.wheel(-self.units / self.NOTCH)
        return "run"


def system_wheel():
    """返回模拟滚动的函数；不支持的系统返回 None。作用于鼠标下方的窗口。

    way：down 纵向滚轮；tilt 横向滚轮；bar 直接操作系统滚动条；shift 按住 Shift 滚轮。
    返回 False 表示这种方式对该窗口不适用。
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    event, key = user32.mouse_event, user32.keybd_event
    event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
    event.restype = None
    key.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
    key.restype = None
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    known: dict = {}

    def class_of(hwnd) -> str:
        name = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, name, 128)
        return name.value

    def target() -> tuple:
        """鼠标下方的窗口和它所属的主窗口。"""
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        hwnd = user32.WindowFromPoint(point)
        root = user32.GetAncestor(hwnd, 2) if hwnd else None
        if root and root not in known:
            known[root] = class_of(root)
            log.info("长截图目标窗口：%s / %s", known[root], class_of(hwnd))
        return hwnd, root

    def turn(flag: int, delta: int) -> None:
        """整格逐个发送，不足一格的最后发。"""
        whole, rest = divmod(abs(delta), 120)
        for size in [120] * whole + ([rest] if rest else []):
            event(flag, 0, 0, (size if delta > 0 else -size) & 0xFFFFFFFF, 0)

    def wheel(notches: float, way: str = "down") -> bool:
        delta = round(notches * 120)
        hwnd, root = target()
        if root and root != user32.GetForegroundWindow():
            user32.SetForegroundWindow(root)  # 关闭了“悬停时滚动非活动窗口”的系统只滚当前窗口
        if way == "down":
            turn(0x0800, delta)
        elif way == "tilt":
            turn(0x1000, -delta)  # 横向滚轮的正方向是向右
        elif way == "bar":
            if not hwnd or not user32.GetWindowLongW(hwnd, -16) & 0x00100000:  # 没有系统横向滚动条
                return False
            for _ in range(max(1, round(abs(notches) * 3))):
                user32.PostMessageW(hwnd, 0x0114, 0 if notches > 0 else 1, 0)
        else:
            held = [0x10] + ([0x11] if root and known.get(root) == "XLMAIN" else [])  # Excel 用 Ctrl+Shift
            try:
                for code in held:
                    key(code, 0, 0, 0)
                key(0xE8, 0, 0, 0)  # 中间夹一个无意义的键，避免连按 Shift 弹出“粘滞键”
                key(0xE8, 0, 2, 0)
                turn(0x0800, delta)
                time.sleep(0.03)
            finally:
                for code in reversed(held):
                    key(code, 0, 2, 0)
        return True

    return wheel


class LongShot(RegionTool):
    finished = Signal(str, QImage)  # 动作、拼好的长图
    crop_requested = Signal(object, bool, float)  # 图片数组、是否横向、缩放比例
    PREVIEW = True
    WAYS = ("tilt", "bar", "shift")  # 横向滚动依次尝试的方式

    def __init__(self, region: QRect, parent: QObject | None = None, grab=grab_region,
                 wheel=None) -> None:
        super().__init__(region, parent, grab)
        self.stitcher: Stitcher | None = None
        self.scroller: AutoScroller | None = None
        self.wheel = wheel or system_wheel()
        self.auto = self.wheel is not None
        self.note = ""  # 自动滚动停下的原因
        self.skip_way = False  # 当前的横向滚动方式不适用
        self.dpr = 1.0
        self.across = False  # 横向：把画面转置后用同一套拼接
        self.way = 0  # 正在用第几种横向滚动方式
        self.settling = 0  # 换方式后等画面停稳的帧数
        self.turn_btn = self.panel.add("across", "改为横向滚动（宽表格）", self.turn)
        self.auto_btn = self.panel.add("pause", "", self.toggle_auto)
        self.auto_btn.setVisible(self.auto)
        self.panel.add("crop", "完成并裁剪", self.crop)
        self.panel.add("pin", "完成并贴图", lambda: self.finish("pin"))
        self.panel.add("save", "完成并保存", lambda: self.finish("save"))
        self.panel.add("copy", "完成并复制", lambda: self.finish("copy"))
        self.panel.add("cancel", "取消", self.close, "#d9363e")
        self._sync("")

    def show(self) -> None:
        super().show()
        if self.auto:
            self._enter_region()
        self.timer.start()

    def mouse_inside(self) -> bool:
        return self.region.contains(QCursor.pos())

    def _enter_region(self) -> None:
        """横向时把鼠标放在偏右的位置，冻结列上滚不动。"""
        r = self.region
        if self.across:
            QCursor.setPos(r.x() + r.width() * 3 // 4, r.y() + r.height() * 3 // 5)
        elif not self.mouse_inside():
            QCursor.setPos(r.center())

    def toggle_auto(self) -> None:
        self.auto = not self.auto
        self.note = "" if self.auto else "已暂停"
        self.scroller = None  # 重新测量
        if self.auto:
            self._enter_region()
        self._sync("")

    def turn(self) -> None:
        """换方向，从当前画面重新开始。"""
        self.across = not self.across
        self.stitcher, self.scroller, self.note = None, None, ""
        self.way = self.settling = 0
        self.auto = self.wheel is not None
        if self.auto:
            self._enter_region()
        tip = "改为纵向滚动" if self.across else "改为横向滚动（宽表格）"
        self.turn_btn.setIcon(icon("down" if self.across else "across", max(self.panel.devicePixelRatioF(), 1.0)))
        self.turn_btn.setToolTip(tip)
        self.timer.start()
        self._sync("")

    def _roll(self, notches: int) -> None:
        way = self.WAYS[self.way] if self.across else "down"
        if self.wheel(notches, way) is False:
            self.skip_way = True

    def _next_way(self) -> bool:
        """这种横向滚动方式没有效果，换下一种。都试过了返回 False。"""
        log.info("横向滚动方式 %s 无效", self.WAYS[self.way])
        self.way, self.scroller, self.skip_way = self.way + 1, None, False
        if self.way < len(self.WAYS):
            return True
        self.way = 0
        return False

    def _slipped(self, frame: np.ndarray) -> bool:
        """按住 Shift 滚轮时，有的程序不认 Shift，变成了上下滚动。发现后滚回去。"""
        if self.WAYS[self.way] != "shift" or not self.scroller or not self.scroller.sent or self.grew:
            return False
        old, new = self.stitcher.frame, frame

        def match(a: np.ndarray, b: np.ndarray) -> float:
            """按最可能的位移对齐后的平均差别，没有位移时为无穷大。"""
            a, b = to_gray(a), to_gray(b)
            d = find_shift(a, b, signature(a), signature(b))
            if not d:
                return float("inf")
            if d < 0:
                a, b, d = b, a, -d
            return float(cv2.absdiff(a[d:], b[:len(b) - d]).mean())

        down = match(old.transpose(1, 0, 2), new.transpose(1, 0, 2))
        if down == float("inf") or match(old, new) <= down:
            return False
        self.wheel(self.scroller.sent / self.scroller.NOTCH, "down")
        self.stitcher, self.settling = None, 10
        self._next_way()
        self._stop_auto("没能自动滚动，请拖动横向滚动条")
        return True

    @property
    def grew(self) -> bool:
        return self.stitcher is not None and self.stitcher.length > self.stitcher.h

    @property
    def result(self) -> np.ndarray:
        image = self.stitcher.image
        return np.ascontiguousarray(image.transpose(1, 0, 2)) if self.across else image

    def _stop_auto(self, note: str) -> None:
        self.auto, self.note, self.scroller = False, note, None

    def _sync(self, state: str) -> None:
        length = f"{self.stitcher.length} px" if self.stitcher else ""
        if state == "lost" and not self.auto:
            text = "对不上，请往回滚一点"
        elif self.note:
            text = f"{self.note} {length}"
        elif not self.auto:
            text = f"已截取 {length}" if length else f"请慢慢向{'右' if self.across else '下'}滚动页面"
        elif self.mouse_inside():
            text = f"自动滚动中 {length}"
        else:
            text = "鼠标移回区域内继续"
        self.panel.label.setText(text)
        name, tip = ("pause", "暂停自动滚动") if self.auto else ("play", "继续自动滚动")
        if self.auto_btn.toolTip() != tip:
            self.auto_btn.setIcon(icon(name, max(self.panel.devicePixelRatioF(), 1.0)))
            self.auto_btn.setToolTip(tip)

    def tick(self) -> None:
        image = self.grab(self.region)
        if image.isNull():
            return
        frame = to_bgr(image)
        if self.across:
            frame = np.ascontiguousarray(frame.transpose(1, 0, 2))
        if self.settling:
            self.settling -= 1
            return
        if self.stitcher is not None and self.across and self.auto and self._slipped(frame):
            self._sync("")
            return
        if self.stitcher is None:
            self.dpr = image.devicePixelRatio()
            self.stitcher = Stitcher(frame)
            self._show_preview()
            self._sync("")
            return
        state = self.stitcher.add(frame)
        if state == "grown":
            self._show_preview()
            if self.stitcher.full:
                self.timer.stop()
                self._stop_auto("已到最大长度")
        # 鼠标在区域外时不滚，避免滚到别的窗口，也方便去点按钮
        if self.auto and self.mouse_inside():
            if self.scroller is None:
                self.scroller = AutoScroller(self._roll, self.stitcher.h)
            result = self.scroller.step(state, self.stitcher.pos)
            if self.skip_way:
                result = "bottom"
            if result == "bottom" and self.across and not self.grew and self._next_way():
                pass  # 下一帧用新的方式继续
            elif result == "bottom":
                if self.across:
                    self._stop_auto("已到最右边" if self.grew else "没能自动滚动，请拖动横向滚动条")
                else:
                    self._stop_auto("已到底部" if self.grew else "页面没有滚动")
                log.info("自动滚动结束：%s，%d px", self.note, self.stitcher.length)
            elif result == "stuck":
                self._stop_auto("对不上，请往回滚一点再继续")
                log.info("自动滚动对不上，已停止，%d px", self.stitcher.length)
        elif state in ("grown", "moved") and not self.stitcher.full:
            self.note = ""  # 用户自己在滚
        self._sync(state)

    def _show_preview(self) -> None:
        ratio = max(self.panel.devicePixelRatioF(), 1.0)
        box = self.panel.preview.size() * ratio
        full = self.result
        step = max(1, int(min(full.shape[0] / box.height(), full.shape[1] / box.width())))
        small = from_bgr(full[::step, ::step]).scaled(
            box, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        small.setDevicePixelRatio(ratio)
        self.panel.preview.setPixmap(QPixmap.fromImage(small))

    def finish(self, action: str) -> None:
        if self.stitcher is None:
            return
        image = from_bgr(self.result, self.dpr)
        log.info("长截图完成：%dx%d", image.width(), image.height())
        self.close()
        self.finished.emit(action, image)

    def crop(self) -> None:
        if self.stitcher is not None:
            image = self.result.copy()
            self.close()
            self.crop_requested.emit(image, self.across, self.dpr)


class Countdown(QWidget):
    """区域中间的倒计时数字。"""

    def __init__(self, region: QRect) -> None:
        super().__init__(None, FLOATING | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.text = ""
        box = QRect(0, 0, 120, 120)
        box.moveCenter(region.center())
        self.setGeometry(box)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 170))
        p.drawEllipse(self.rect().adjusted(4, 4, -4, -4))
        font = p.font()
        font.setPixelSize(56)
        p.setFont(font)
        p.setPen(QColor("white"))
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), self.text)


def native_region(rect: QRect) -> tuple[tuple[int, int, int, int], float]:
    """桌面逻辑坐标换算成物理像素 (左, 上, 宽, 高)，以及缩放比例。"""
    screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
    origin, k = screen.geometry().topLeft(), screen.devicePixelRatio()
    r = rect.translated(-origin)
    return (origin.x() + round(r.x() * k), origin.y() + round(r.y() * k),
            round(r.width() * k), round(r.height() * k)), k


class ScreenRecorder(RegionTool):
    """录制的控制条：准备 -> 倒计时 -> 录制（可暂停、重录）-> 停止。"""
    recorded = Signal(object)  # Recording
    settings_changed = Signal()
    COLOR, INTERVAL = "#e5343d", 100
    TOGGLES = (("record_system", "speaker", "系统声音"), ("record_mic", "mic", "麦克风"),
               ("record_mouse", "mouse", "鼠标和点击"), ("record_keys", "keyboard", "键盘按键（注意不要输入密码）"))

    def __init__(self, region: QRect, cfg: Config, parent: QObject | None = None, session=None) -> None:
        super().__init__(region, parent)
        self.cfg = cfg
        self.make_session = session or self._session
        self.session: RecordSession | None = None
        self.count_until = 0.0
        self.sure_until = 0.0
        self.countdown = Countdown(region)
        p = self.panel
        self.save_after = False  # 停止后直接弹出保存对话框
        self.options = self._options()
        p.root.insertWidget(0, self.options)
        # 状态和按钮放在同一行
        p.root.removeWidget(p.label)
        p.label.setMinimumWidth(104)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        p.row.insertWidget(0, self.dot)
        p.row.insertSpacing(1, 4)
        p.row.insertWidget(2, p.label)
        self.start_btn = p.add("record", "开始录制", self.start, "#ffffff")
        self.start_btn.setObjectName("go")
        self.pause_btn = p.add("pause", "暂停", self.toggle_pause)
        self.restart_btn = p.add("restart", "重新录制", self.restart)
        self.save_btn = p.add("save", "停止并保存", self.stop_and_save)
        self.stop_btn = p.add("stop", "停止并预览、剪辑", self.stop, "#ffffff")
        self.stop_btn.setObjectName("go")
        self.cancel_btn = p.add("cancel", "放弃", self.cancel, "#d9363e")
        self._show_state()

    def _session(self) -> RecordSession:
        c = self.cfg
        box, scale = native_region(self.region)
        sound = c.record_format == "mp4"  # GIF 和 WebP 没有声音，不去打开麦克风
        return RecordSession(lambda: ScreenGrabber(*box), scale, c.record_fps, sound and c.record_system,
                             sound and c.record_mic, c.record_mouse, c.record_keys)

    def _options(self) -> QWidget:
        from .settings import Segmented
        holder = QWidget()
        grid = QVBoxLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)

        def row(text: str, key: str, options: list[tuple[str, str]]) -> None:
            line = QHBoxLayout()
            label = QLabel(text)
            label.setObjectName("name")
            label.setFixedWidth(48)
            seg = Segmented(str(getattr(self.cfg, key)), options)
            kind = type(getattr(self.cfg, key))
            seg.changed.connect(lambda: self._set(key, kind(seg.value())))
            line.addWidget(label)
            line.addWidget(seg)
            line.addStretch(1)
            grid.addLayout(line)

        row("格式", "record_format", [("mp4", "MP4 视频"), ("gif", "GIF 动图"), ("webp", "WebP 动图")])
        row("帧率", "record_fps", [(str(n), str(n)) for n in (5, 16, 24, 30, 60)])
        row("倒计时", "record_delay", [("0", "无"), *((str(n), f"{n}秒") for n in (1, 2, 3, 5, 10))])
        line = QHBoxLayout()
        label = QLabel("录入")
        label.setObjectName("name")
        label.setFixedWidth(48)
        line.addWidget(label)
        self.toggles = {}
        for key, name, tip in self.TOGGLES:
            b = QToolButton()
            b.setObjectName("toggle")
            b.setCheckable(True)
            b.setChecked(getattr(self.cfg, key))
            b.setIcon(icon(name, max(self.panel.devicePixelRatioF(), 1.0), "#9aa1ab", "#1a7fe8"))
            b.setIconSize(QSize(SIZE, SIZE))
            b.clicked.connect(lambda on, k=key: self._set(k, on))
            self.toggles[key] = (b, tip)
            line.addWidget(b)
        line.addStretch(1)
        grid.addLayout(line)
        rule = QWidget()
        rule.setObjectName("rule")
        rule.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        rule.setFixedHeight(1)
        grid.addWidget(rule)
        self._tips()
        holder.setStyleSheet(PANEL_EXTRA)
        return holder

    def _tips(self) -> None:
        silent = self.cfg.record_format != "mp4"
        for key, (b, tip) in self.toggles.items():
            muted = silent and key in ("record_system", "record_mic")
            b.setEnabled(not muted)
            b.setToolTip(f"{tip}：动图没有声音" if muted else f"{tip}：{'录制' if b.isChecked() else '不录制'}")

    def _set(self, key: str, value) -> None:
        setattr(self.cfg, key, value)
        self._tips()
        self.settings_changed.emit()

    # ---- 状态 ----
    def show(self) -> None:
        super().show()
        self.timer.start()

    @property
    def paused(self) -> bool:
        return self.session is not None and not self.session.clock.running

    def _show_state(self) -> None:
        recording, counting = self.session is not None, bool(self.count_until)
        self.options.setVisible(not recording and not counting)
        self.start_btn.setVisible(not recording and not counting)
        for b in (self.pause_btn, self.restart_btn, self.save_btn, self.stop_btn):
            b.setVisible(recording)
        name, tip = ("play", "继续") if self.paused else ("pause", "暂停")
        self.pause_btn.setIcon(icon(name, max(self.panel.devicePixelRatioF(), 1.0)))
        self.pause_btn.setToolTip(tip)
        self.tick()
        self.panel.place()

    def tick(self) -> None:
        now = time.monotonic()
        if self.count_until:
            left = self.count_until - now
            if left <= 0:
                self._begin()
                return
            if left <= 0.15:
                self.countdown.hide()  # 提前一拍消失，避免录进第一帧
            self.countdown.text = str(int(left) + 1)
            self.countdown.update()
            text = "即将开始"
        elif self.session is None:
            text = "准备录制"
        elif self.session.failed:
            text = self.session.failed
        else:
            seconds = self.session.clock.time()
            text = f"{'已暂停' if self.paused else '正在录制'} {int(seconds) // 60:02d}:{int(seconds) % 60:02d}"
            if self.session.rec.problems:
                text = self.session.rec.problems[0] + "\n" + text
            if seconds >= MAX_SECONDS:
                self.stop()
                return
        live = self.session is not None and not self.paused and not self.session.failed
        # 录制时红点闪烁，暂停为橙色，其余为灰色
        color = ("#e5343d" if now % 1 < 0.6 else "#f6c4c7") if live else "#f08a24" if self.paused else "#b6bcc6"
        if self.dot.property("color") != color:
            self.dot.setProperty("color", color)
            self.dot.setStyleSheet(f"background: {color}; border-radius: 5px;")
        if now < self.sure_until:
            text = "再点一次确认放弃"
        if self.panel.label.text() != text:
            self.panel.label.setText(text)
            self.panel.adjustSize()

    def start(self) -> None:
        if self.session or self.count_until:
            return
        if self.cfg.record_delay > 0:
            self.count_until = time.monotonic() + self.cfg.record_delay
            self.countdown.text = str(self.cfg.record_delay)
            self.countdown.show()
            self._show_state()
        else:
            self._begin()

    def _begin(self) -> None:
        self.count_until = 0.0
        self.countdown.hide()
        self.session = self.make_session()
        self.session.start()
        self._show_state()

    def toggle_pause(self) -> None:
        if self.session:
            self.session.pause(not self.paused)
            self._show_state()

    def restart(self) -> None:
        if self.session:
            self.session.discard()
            self.session = None
            self.start()

    def stop_and_save(self) -> None:
        self.save_after = True
        self.stop()

    def stop(self) -> None:
        if not self.session:
            return
        session, self.session = self.session, None
        rec = session.stop()
        if session.failed or not rec.times:
            rec.delete()
            self.save_after = False
            self._show_state()
            self.panel.label.setText(session.failed or "没有录到画面")
            self.timer.stop()  # 让提示停留在界面上
            return
        self.close()
        self.recorded.emit(rec)

    def cancel(self) -> None:
        """录了内容时要点两次，防止误触。"""
        if self.session and not self.session.failed and time.monotonic() >= self.sure_until:
            self.sure_until = time.monotonic() + 3
            self.tick()
            return
        if self.session:
            self.session.discard()
            self.session = None
        self.close()

    def close(self) -> None:
        if not self.done:
            self.countdown.close()
            self.countdown.deleteLater()
        super().close()


PANEL_STYLE = """
#panel { background: #ffffff; border: 1px solid #dfe3e9; }
QLabel { color: #1f2329; font-size: 13px; }
QToolButton { border: none; border-radius: 6px; padding: 6px; }
QToolButton:hover { background: #eef1f5; }
#go { background: #e5343d; padding: 6px 14px; }
#go:hover { background: #cf2a33; }
QToolTip { color: #222; background: #fff; border: 1px solid #c9ced6; padding: 3px; font-size: 12px; }
"""
PANEL_EXTRA = """
#name { color: #7a828e; }
#rule { background: #eceef2; }
#segments { background: #f0f2f5; border-radius: 7px; }
#segment { border: none; border-radius: 5px; padding: 4px 10px; font-size: 13px; background: transparent; color: #4a4f57; }
#segment:checked { background: #ffffff; color: #1a7fe8; font-weight: 600; }
#toggle:checked { background: #e8f1fd; }
"""
