"""截图历史。只放在内存里，退出程序就清空，避免把敏感画面留在磁盘上。"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRect, QThreadPool
from PySide6.QtGui import QImage

from .annotate import Shape

LIMIT = 20


@dataclass
class Entry:
    size: tuple[int, int]  # 屏幕截图的像素尺寸，只能在同样大小的屏幕上恢复
    dpr: float
    sel: QRect
    shapes: list[Shape]
    image: QImage | None  # 压缩完成后释放
    data: QByteArray | None = None

    def load(self) -> QImage:
        image = self.image  # 后台线程可能随时把它换成压缩数据，先取一份
        if image is None:
            image = QImage.fromData(self.data, "PNG")
            image.setDevicePixelRatio(self.dpr)
        return image

    def compress(self) -> None:
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if self.image.save(buffer, "PNG", 85):  # 质量值越大压缩越快
            buffer.close()
            self.data = data
            self.image = None


class History:
    def __init__(self) -> None:
        self.entries: list[Entry] = []  # 最新的在前

    def add(self, shot: QImage, sel: QRect, shapes: list[Shape]) -> None:
        entry = Entry((shot.width(), shot.height()), shot.devicePixelRatio(), QRect(sel), list(shapes), shot)
        self.entries.insert(0, entry)
        del self.entries[LIMIT:]
        QThreadPool.globalInstance().start(entry.compress)

    def matching(self, shot: QImage) -> list[Entry]:
        size = (shot.width(), shot.height())
        return [e for e in self.entries if e.size == size and e.dpr == shot.devicePixelRatio()]

    def clear(self) -> None:
        self.entries.clear()
