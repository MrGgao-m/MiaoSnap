"""识别网页里的区块：通过 Windows 界面自动化接口，查询鼠标下的元素。

查询在单独的线程里进行。浏览器没有响应、缺少组件或出错时，只是没有网页区块，截图照常使用。
"""
from __future__ import annotations

import sys
import threading
import time

from PySide6.QtCore import QObject, QRect, Signal

from .config import log

BROWSERS = ("Chrome_WidgetWin_", "MozillaWindowClass")  # Chrome、Edge 和同内核的程序、Firefox


class Node:
    def __init__(self, rect: QRect, handle) -> None:
        self.rect, self.handle = rect, handle
        self.kids: list["Node"] | None = None  # 还没查过


def descend(node: Node, x: int, y: int, children, deadline: float) -> list[QRect]:
    """从窗口往里逐层找包含这一点的元素，返回从外到里的矩形。children(handle) 返回 [(矩形, handle)]。"""
    chain: list[QRect] = []
    for _ in range(60):
        if time.monotonic() > deadline:
            break
        if node.kids is None:
            node.kids = [Node(r, h) for r, h in children(node.handle)]
        inside = [k for k in node.kids if k.rect.contains(x, y)]
        if not inside:
            break
        node = min(inside, key=lambda k: k.rect.width() * k.rect.height())  # 浮层通常比下面的内容小
        chain.append(node.rect)
    if not node.kids:
        node.kids = None  # 浏览器刚开始准备内容时是空的，下次再查
    return chain


class Uia:
    """真正的系统接口，只能在创建它的线程里使用。"""

    def __init__(self) -> None:
        sys.coinit_flags = 0  # 多线程模式，查询时不需要消息循环
        import comtypes.client
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as api
        self.api = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                                interface=api.IUIAutomation)
        self.cache = self.api.CreateCacheRequest()
        self.cache.AddProperty(30001)  # 位置
        self.every = self.api.CreateTrueCondition()

    def root(self, hwnd: int):
        return self.api.ElementFromHandleBuildCache(hwnd, self.cache)

    def children(self, element) -> list[tuple[QRect, object]]:
        found = element.FindAllBuildCache(2, self.every, self.cache)  # 只取下一层
        out = []
        for i in range(min(found.Length, 5000)):
            kid = found.GetElement(i)
            r = kid.CachedBoundingRectangle
            out.append((QRect(r.left, r.top, r.right - r.left, r.bottom - r.top), kid))
        return out


class Probe(QObject):
    """后台查询。只处理最近一次请求，鼠标移动很快时不会排队。"""
    found = Signal(object, object)  # 窗口句柄、矩形列表（桌面物理像素）
    TRIES, PAUSE, LIMIT = 13, 0.15, 1.5

    def __init__(self, make=Uia) -> None:
        super().__init__()
        self.make = make
        self.lock = threading.Condition()
        self.wanted: tuple[int, int, int] | None = None
        self.fresh = True  # 新的一次截图，之前查到的内容作废
        self.broken = False
        self.thread: threading.Thread | None = None

    def begin(self) -> None:
        with self.lock:
            self.fresh, self.wanted = True, None

    def ask(self, hwnd: int, x: int, y: int) -> None:
        if self.broken:
            return
        with self.lock:
            self.wanted = (hwnd, x, y)
            self.lock.notify()
        if self.thread is None:
            self.thread = threading.Thread(target=self._work, name="uia", daemon=True)
            self.thread.start()

    def _work(self) -> None:
        try:
            system = self.make()
        except ImportError:
            self.broken = True
            log.info("没有安装 comtypes，不能识别网页区块；运行 install.bat 可以补上")
            return
        except Exception:
            self.broken = True
            log.exception("界面自动化不可用，不能识别网页区块")
            return
        roots: dict[int, Node] = {}
        warm: set[int] = set()  # 已经给出过网页内容的窗口
        while True:
            with self.lock:
                while self.wanted is None:
                    self.lock.wait()
                (hwnd, x, y), self.wanted = self.wanted, None
                if self.fresh:
                    roots, self.fresh = {}, False
            try:
                start = time.monotonic()
                for attempt in range(self.TRIES):
                    if hwnd not in roots:
                        roots[hwnd] = Node(QRect(), system.root(hwnd))
                    chain = descend(roots[hwnd], x, y, system.children, time.monotonic() + self.LIMIT)
                    if chain:
                        self.found.emit(hwnd, chain)
                    if len(chain) > 6 and hwnd not in warm:
                        warm.add(hwnd)
                        log.info("网页区块：%d 层，耗时 %d ms", len(chain), (time.monotonic() - start) * 1000)
                    if attempt == self.TRIES - 1:
                        log.info("网页区块：只查到 %d 层，浏览器没有给出页面内容", len(chain))
                    # 浏览器第一次被查询时才开始准备页面内容，等一等再查
                    if hwnd in warm or self.wanted is not None or attempt == self.TRIES - 1:
                        break
                    time.sleep(self.PAUSE)
            except Exception as e:  # 窗口已关闭、元素已失效等
                roots.pop(hwnd, None)
                log.info("网页区块查询失败：%s", e)


_probe: Probe | None = None


def probe() -> Probe | None:
    """整个程序共用一个查询线程；不是 Windows 时返回 None。"""
    global _probe
    if sys.platform != "win32":
        return None
    if _probe is None:
        _probe = Probe()
    return None if _probe.broken else _probe
