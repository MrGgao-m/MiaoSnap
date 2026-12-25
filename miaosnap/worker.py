"""后台执行 OCR 和翻译，结果用信号送回界面线程。"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage

from .config import log
from .ocr import Block, OcrEngine, group_lines
from .render import render_translation, to_bgr
from .translate import Cancelled, TranslateError, current, pick_target, translate_blocks


class Job(QObject):
    done = Signal(object)
    failed = Signal(str)
    dropped = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.cancelled = threading.Event()

    def cancel(self) -> None:
        """不再要结果。能中断的会尽快停下，不能中断的做完后丢弃。"""
        self.cancelled.set()


class _Runner(QRunnable):
    def __init__(self, job: Job, fn) -> None:
        super().__init__()
        self.job, self.fn = job, fn

    def run(self) -> None:
        current.job = self.job
        try:
            result = self.fn()
        except Cancelled:
            log.info("已取消")
            self.job.dropped.emit()
        except TranslateError as e:
            log.warning("翻译失败：%s", e)
            self.job.failed.emit(str(e))
        except Exception:
            log.exception("后台任务出错")
            self.job.failed.emit("处理出错，详情见日志")
        else:
            self.job.done.emit(result)
        finally:
            current.job = None


_active: set[Job] = set()


def cancel_all() -> None:
    """退出程序时调用，否则要等翻译接口返回才能退出。"""
    for job in list(_active):
        job.cancel()


def submit(fn, done, failed) -> Job:
    job = Job()
    _active.add(job)  # 任务结束前保持引用
    job.done.connect(lambda value: None if job.cancelled.is_set() else done(value))
    job.failed.connect(lambda message: None if job.cancelled.is_set() else failed(message))
    job.done.connect(lambda _: _active.discard(job))
    job.failed.connect(lambda _: _active.discard(job))
    job.dropped.connect(lambda: _active.discard(job))
    QThreadPool.globalInstance().start(_Runner(job, fn))
    return job


def ocr_blocks(ocr: OcrEngine, image: QImage):
    return group_lines(ocr.recognize(to_bgr(image)))


def retranslate(blocks, picked: list[int], translator, target: str) -> list[str]:
    """只翻译选中的几段。语言方向按全部内容判断，结果不直接写回，失败时原来的译文还在。"""
    target = pick_target([b.text for b in blocks], target)
    copies = [Block(blocks[i].lines, edited=blocks[i].text) for i in picked]
    translate_blocks(copies, translator, target)
    return [c.translation for c in copies]


def ocr_and_translate(ocr: OcrEngine, translator, image: QImage, target: str):
    """返回 (分段, 译文图)。没有需要翻译的内容时译文图为 None。"""
    blocks = ocr_blocks(ocr, image)
    if blocks:
        translate_blocks(blocks, translator, target)
    if not any(b.translation for b in blocks):
        return blocks, None
    return blocks, render_translation(image, blocks)
