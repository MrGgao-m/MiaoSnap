"""固定区域：记住屏幕上的一块位置，以后按快捷键直接截取。"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QGuiApplication, QScreen

ACTIONS = [("copy", "复制"), ("quicksave", "保存"), ("pin", "贴图"), ("translate", "翻译"), ("edit", "标注")]
MOST = 6


@dataclass
class Area:
    name: str
    rect: list[int]  # 在那个屏幕上的 x y 宽 高，实际像素
    size: list[int]  # 那个屏幕的实际像素
    screen: str = ""
    origin: list[int] = field(default_factory=lambda: [0, 0])  # 两个屏幕型号相同时靠它区分
    hotkey: str = ""
    action: str = "copy"

    def dump(self) -> dict:
        return asdict(self)

    @classmethod
    def load(cls, data) -> "Area | None":
        """配置文件可能被手工改过，不对的直接忽略。"""
        try:
            a = cls(str(data["name"])[:20], [int(v) for v in data["rect"]], [int(v) for v in data["size"]],
                    str(data.get("screen", "")), [int(v) for v in data.get("origin", (0, 0))],
                    str(data.get("hotkey", "")), str(data.get("action", "copy")))
            x, y, w, h = a.rect
            sw, sh = a.size
            assert w > 0 and h > 0 and x >= 0 and y >= 0 and x + w <= sw and y + h <= sh and len(a.origin) == 2
            assert a.action in dict(ACTIONS)
        except (KeyError, TypeError, ValueError, AssertionError, AttributeError):
            return None
        return a

    def local(self, dpr: float) -> QRectF:
        """屏幕内的逻辑坐标，可能不是整数。"""
        return QRectF(*(v / dpr for v in self.rect))

    @property
    def file_name(self) -> str:
        return re.sub(r'[\\/:*?"<>|\s]+', "_", self.name).strip("._") or "截图"


def load_areas(items: list) -> list[Area]:
    return [a for a in map(Area.load, items) if a][:MOST]


def pixels(screen: QScreen) -> tuple[int, int]:
    k, size = screen.devicePixelRatio(), screen.geometry().size()
    return round(size.width() * k), round(size.height() * k)


def make_area(screen: QScreen, shot_size: tuple[int, int], rect: QRect, taken: list[Area]) -> Area:
    names = {a.name for a in taken}
    keys = {a.hotkey for a in taken}
    free = range(1, MOST + 2)
    at = screen.geometry().topLeft()
    return Area(next(f"区域 {i}" for i in free if f"区域 {i}" not in names),
                [rect.x(), rect.y(), rect.width(), rect.height()], list(shot_size), screen.name(), [at.x(), at.y()],
                next(f"Ctrl+Alt+{i}" for i in free if f"Ctrl+Alt+{i}" not in keys))


def find_screen(area: Area) -> QScreen | None:
    """找到当时的屏幕。分辨率变了就不能用，位置多半已经对不上。"""
    same = [s for s in QGuiApplication.screens()
            if all(abs(a - b) <= 2 for a, b in zip(pixels(s), area.size))]

    def score(s: QScreen) -> int:
        at = s.geometry().topLeft()
        return 2 * (s.name() == area.screen) + ([at.x(), at.y()] == area.origin)

    return max(same, key=score, default=None)
