"""修改识别出的原文和译文。改完的原文可以只重新翻译那几段。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemDelegate, QFrame, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
                               QPushButton, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
from shiboken6 import isValid

from .settings import STYLE

EXTRA = """
#window { background: #f5f6f8; }
#footer { background: #ffffff; border-top: 1px solid #e6e8ec; }
QTableWidget { background: #ffffff; border: none; gridline-color: #e6e8ec; }
QTableWidget::item { padding: 4px 6px; }
QTableWidget::item:selected { background: #e8f1fd; color: #1f2329; }
QHeaderView::section { background: #f5f6f8; border: none; border-bottom: 1px solid #e6e8ec; padding: 7px; }
QPlainTextEdit { background: #ffffff; border: 2px solid #1a7fe8; }
QPushButton:disabled { color: #b6bcc6; border-color: #e6e8ec; background: #f5f6f8; }
"""


class CellEditor(QStyledItemDelegate):
    """多行编辑，回车完成。"""
    editor: QPlainTextEdit | None = None

    def createEditor(self, parent, _option, _index) -> QWidget:
        self.editor = QPlainTextEdit(parent)
        self.editor.setTabChangesFocus(True)
        return self.editor

    def updateEditorGeometry(self, editor, option, _index) -> None:
        rect = option.rect
        rect.setHeight(max(rect.height(), 64))
        editor.setGeometry(rect)

    def eventFilter(self, editor, event) -> bool:
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.commit()
            return True
        return super().eventFilter(editor, event)

    def commit(self) -> None:
        editor, self.editor = self.editor, None
        if editor is not None and isValid(editor) and editor.isVisible():
            self.commitData.emit(editor)
            self.closeEditor.emit(editor, QAbstractItemDelegate.EndEditHint.NoHint)


class SourceEditor(QWidget):
    translate = Signal(list)  # 要翻译的段落序号
    cancelled = Signal()
    closed = Signal()

    def __init__(self, pin) -> None:
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("window")
        self.setWindowTitle("妙截 修改原文和译文")
        self.setStyleSheet(STYLE + EXTRA)
        self.pin, self.blocks = pin, pin.blocks
        self.dirty: set[int] = set()  # 改过原文、还没重新翻译的段落
        self.busy = False
        self.table = QTableWidget(len(self.blocks), 2)
        self.table.setHorizontalHeaderLabels(["原文", "译文"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setMinimumSectionSize(34)
        self.table.setWordWrap(True)
        self.cells = CellEditor(self.table)
        self.table.setItemDelegate(self.cells)
        for i, b in enumerate(self.blocks):
            self.table.setItem(i, 0, QTableWidgetItem(b.text))
            self.table.setItem(i, 1, QTableWidgetItem(b.translation))
        self.table.itemChanged.connect(self._changed)
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.go = QPushButton()
        self.go.setObjectName("primary")
        self.go.setToolTip("Ctrl+Enter")
        self.go.clicked.connect(self.start)
        self.stop = QPushButton("取消翻译")
        self.stop.setObjectName("plain")
        self.stop.clicked.connect(self.cancel)
        done = QPushButton("完成")
        done.setObjectName("plain")
        done.clicked.connect(self.close)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, self.start)
        foot = QFrame()
        foot.setObjectName("footer")
        line = QHBoxLayout(foot)
        line.setContentsMargins(16, 10, 16, 10)
        line.setSpacing(10)
        line.addWidget(self.status, 1)
        line.addWidget(self.stop)
        line.addWidget(self.go)
        line.addWidget(done)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.table, 1)
        root.addWidget(foot)
        self.resize(760, 460)
        self._sync()

    @property
    def current(self) -> bool:
        """贴图的内容没有被重新识别或标注换掉。"""
        return isValid(self.pin) and self.pin.blocks is self.blocks

    def _sync(self, note: str = "") -> None:
        n = len(self.dirty)
        self.go.setText("翻译中…" if self.busy else f"重新翻译（{n} 段）" if n else "全部翻译")
        self.go.setEnabled(not self.busy)
        self.stop.setVisible(self.busy)
        self.status.setText(note or "双击修改，改动立即显示在贴图上。改过原文的段落标黄，等待重新翻译")

    def _paint_row(self, i: int) -> None:
        self.table.blockSignals(True)
        self.table.item(i, 0).setBackground(QColor("#fff7d6") if i in self.dirty else QColor("#ffffff"))
        self.table.blockSignals(False)

    def _changed(self, item: QTableWidgetItem) -> None:
        if not self.current:
            self.close()
            return
        i, block = item.row(), self.blocks[item.row()]
        text = " ".join(item.text().split())
        if item.column() == 0:
            if text == block.text:
                return
            block.edited = text
            self.dirty.add(i)
            self.pin.refresh_blocks(redraw=False)
        else:
            if text == block.translation:
                return
            block.translation = text
            self.dirty.discard(i)  # 译文已经由用户写好
            self.pin.refresh_blocks()
        self._paint_row(i)
        self._sync()

    def start(self) -> None:
        self.cells.commit()
        if self.busy:
            return
        if not self.current:
            self.close()
            return
        self.busy = True
        self._sync()
        self.asked = {i: self.blocks[i].text for i in (sorted(self.dirty) or range(len(self.blocks)))}
        self.translate.emit(list(self.asked))

    def cancel(self) -> None:
        if self.busy:
            self.cancelled.emit()
            self.fail("已取消")

    def apply(self, results: list[str]) -> None:
        self.busy = False
        if not self.current:
            self.close()
            return
        for (i, asked), text in zip(self.asked.items(), results):
            if self.blocks[i].text != asked:
                continue  # 翻译期间又改了，留着等下一次
            self.blocks[i].translation = text
            self.dirty.discard(i)
            self.table.blockSignals(True)
            self.table.item(i, 1).setText(text)
            self.table.blockSignals(False)
            self._paint_row(i)
        self.table.resizeRowsToContents()
        self.pin.refresh_blocks(show=True)
        self._sync("" if any(results) else "这些内容不需要翻译，也可以直接填写译文")

    def fail(self, message: str) -> None:
        self.busy = False
        self._sync(message)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()

    def closeEvent(self, event) -> None:
        self.cells.commit()
        self.closed.emit()
        super().closeEvent(event)
