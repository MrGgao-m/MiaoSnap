"""表格识别结果窗口：上面是原图，下面是可以修改的表格。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QMimeData, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .config import log
from .ocr import OcrEngine
from .render import to_bgr
from .menu import RED, Menu
from .settings import STYLE
from .table import Cell, Table, recognize_table
from .worker import submit
from .xlsx import number, to_html, to_tsv, write_xlsx

DOUBT = 0.8  # 识别把握低于它的格子标黄
BOX, SCORE = Qt.ItemDataRole.UserRole, Qt.ItemDataRole.UserRole + 1
EXTRA = """
#window { background: #f5f6f8; }
#footer { background: #ffffff; border-top: 1px solid #e6e8ec; }
QScrollArea { border: none; background: #e4e7ec; }
QTableWidget { background: #ffffff; border: none; gridline-color: #dfe3e9;
               selection-background-color: #d6e7fb; selection-color: #1f2329; }
QHeaderView::section { background: #f5f6f8; border: none; border-right: 1px solid #dfe3e9;
                       border-bottom: 1px solid #dfe3e9; padding: 4px 8px; color: #7a828e; }
QTableCornerButton::section { background: #f5f6f8; border: none; }
QSplitter::handle { background: #dfe3e9; }
"""


class Source(QWidget):
    """原图，标出当前选中的格子，方便核对。"""

    def __init__(self, image: QImage) -> None:
        super().__init__()
        self.image, self.box = image, QRect()
        size = image.size() / max(image.devicePixelRatio(), 1.0)
        self.setFixedSize(size)

    def mark(self, box: QRect) -> QRect:
        k = max(self.image.devicePixelRatio(), 1.0)
        self.box = QRectF(box.x() / k, box.y() / k, box.width() / k, box.height() / k).toRect()
        self.update()
        return self.box

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.drawImage(QRectF(self.rect()), self.image, QRectF(self.image.rect()))
        if not self.box.isEmpty():
            p.setPen(QPen(QColor("#1a7fe8"), 2))
            p.drawRect(self.box.adjusted(1, 1, -1, -1))


class TableWindow(QWidget):
    closed = Signal()
    saved = Signal(str)  # 保存的文件路径

    def __init__(self, image: QImage, ocr: OcrEngine, folder: Path) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName("window")
        self.setWindowTitle("妙截 表格识别")
        self.setStyleSheet(STYLE + EXTRA)
        self.folder, self.alive = folder, True
        self.source = Source(image)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.source)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.grid = QTableWidget()
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._menu)
        self.grid.itemSelectionChanged.connect(self._selected)
        self.grid.itemChanged.connect(self._edited)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.scroll)
        split.addWidget(self.grid)
        split.setChildrenCollapsible(False)
        self.split = split
        foot = QFrame()
        foot.setObjectName("footer")
        line = QHBoxLayout(foot)
        line.setContentsMargins(16, 10, 16, 10)
        line.setSpacing(10)
        self.status = QLabel("正在识别…")
        self.status.setObjectName("muted")
        line.addWidget(self.status, 1)
        self.copy_btn = self._button("复制表格", "plain", self.copy_all, line)
        self.copy_btn.setToolTip("复制整张表，可以直接粘贴到 Excel 或 WPS")
        self.save_btn = self._button("导出 Excel", "primary", self.save, line)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(split, 1)
        root.addWidget(foot)
        self._enable(False)
        self._fit()
        bgr = to_bgr(image)
        submit(lambda: recognize_table(ocr, bgr), lambda t: self.alive and self.show_table(t),
               lambda message: self.alive and self.status.setText(message))

    def _button(self, text: str, kind: str, slot, line: QHBoxLayout) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName(kind)
        b.setAutoDefault(False)
        b.clicked.connect(slot)
        line.addWidget(b)
        return b

    def _fit(self) -> None:
        area = (QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()).availableGeometry()
        w = min(max(self.source.width() + 60, 720), 1200, area.width() - 32)
        h = min(max(self.source.height() * 2 + 120, 480), 860, area.height() - 56)
        self.resize(w, h)
        self.move(area.center().x() - w // 2, area.top() + max(36, (area.height() - h) // 2))
        above = min(self.source.height() + 8, (h - 60) * 2 // 5)
        self.split.setSizes([above, h - 60 - above])

    def _enable(self, on: bool) -> None:
        self.copy_btn.setEnabled(on)
        self.save_btn.setEnabled(on)

    # ---- 内容 ----
    def show_table(self, table: Table) -> None:
        if not table.cells:
            self.status.setText("没有识别到表格内容")
            return
        g = self.grid
        g.blockSignals(True)
        g.setRowCount(table.rows)
        g.setColumnCount(table.cols)
        for c in table.cells:
            item = QTableWidgetItem(c.text)
            x0, y0, x1, y1 = c.box
            item.setData(BOX, QRect(x0, y0, x1 - x0, y1 - y0))
            item.setData(SCORE, c.score)
            if c.text and c.score < DOUBT:
                item.setBackground(QColor("#fff3c4"))
                item.setToolTip("这一格识别把握不大，请对照原图核对")
            if number(c.text):
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            g.setItem(c.row, c.col, item)
            if c.rowspan * c.colspan > 1:
                g.setSpan(c.row, c.col, c.rowspan, c.colspan)
        g.resizeColumnsToContents()
        for i in range(table.cols):
            g.setColumnWidth(i, min(max(g.columnWidth(i) + 12, 60), 320))
        g.resizeRowsToContents()
        g.blockSignals(False)
        self._enable(True)
        self._summary()

    def _items(self) -> list[QTableWidgetItem]:
        g = self.grid
        return [i for r in range(g.rowCount()) for c in range(g.columnCount()) if (i := g.item(r, c)) is not None]

    def _summary(self) -> None:
        g = self.grid
        doubt = sum(1 for i in self._items() if i.text() and (i.data(SCORE) or 0) < DOUBT)
        text = f"{g.rowCount()} 行 × {g.columnCount()} 列，双击可以修改"
        if doubt:
            text += f"。有 {doubt} 格标黄，请核对"
        self.status.setText(text)

    def _edited(self, item: QTableWidgetItem) -> None:
        if (item.data(SCORE) or 0) < DOUBT:  # 改过就算核对过了
            self.grid.blockSignals(True)
            item.setData(SCORE, 1.0)
            item.setData(Qt.ItemDataRole.BackgroundRole, None)
            item.setToolTip("")
            self.grid.blockSignals(False)
            self._summary()

    def _selected(self) -> None:
        chosen = self.grid.selectedItems()
        if not chosen:
            self.source.mark(QRect())
            self._summary()
            return
        box = QRect()
        for item in chosen:
            box = box.united(item.data(BOX) or QRect())
        at = self.source.mark(box).center()
        self.scroll.ensureVisible(at.x(), at.y(), 80, 40)
        values = [float(i.text().replace(",", "")) for i in chosen if number(i.text()) and "%" not in i.text()]
        if len(values) > 1:
            total = sum(values)
            self.status.setText(f"已选 {len(chosen)} 格，{len(values)} 个数字：求和 {total:,.10g}，"
                                f"平均 {total / len(values):,.6g}" if abs(total) < 1e10 else f"已选 {len(chosen)} 格")
        else:
            self._summary()

    def table(self, area: tuple[int, int, int, int] | None = None) -> Table:
        """界面上现在的内容，area 为 (上, 左, 下, 右)，含两端。"""
        g = self.grid
        top, left, bottom, right = area or (0, 0, g.rowCount() - 1, g.columnCount() - 1)
        cells, covered = [], set()
        for r in range(g.rowCount()):
            for c in range(g.columnCount()):
                if (r, c) in covered:
                    continue
                r1, c1 = r + g.rowSpan(r, c), c + g.columnSpan(r, c)
                covered.update((i, j) for i in range(r, r1) for j in range(c, c1))
                r0, c0, r1, c1 = max(r, top), max(c, left), min(r1, bottom + 1), min(c1, right + 1)
                if r1 > r0 and c1 > c0:
                    item = g.item(r, c)
                    cells.append(Cell(r0 - top, c0 - left, r1 - r0, c1 - c0, item.text() if item else ""))
        return Table(bottom - top + 1, right - left + 1, cells)

    # ---- 操作 ----
    def _menu(self, pos) -> None:
        if not self.grid.rowCount():
            return
        m = Menu(self)
        m.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        m.add("copy", "复制选中的格子", self.copy_selected, "Ctrl+C")
        m.add("table", "取消合并", self.unmerge)
        m.addSeparator()
        m.add("down", "在上方插入一行", lambda: self.grid.insertRow(max(self.grid.currentRow(), 0)))
        m.add("across", "在左侧插入一列", lambda: self.grid.insertColumn(max(self.grid.currentColumn(), 0)))
        m.addSeparator()
        m.add("trash", "删除选中的行", lambda: self._remove(True), color=RED)
        m.add("trash", "删除选中的列", lambda: self._remove(False), color=RED)
        m.popup(self.grid.viewport().mapToGlobal(pos))

    def unmerge(self) -> None:
        for item in self.grid.selectedItems():
            if self.grid.rowSpan(item.row(), item.column()) * self.grid.columnSpan(item.row(), item.column()) > 1:
                self.grid.setSpan(item.row(), item.column(), 1, 1)

    def _remove(self, rows: bool) -> None:
        g = self.grid
        chosen = {i.row() if rows else i.column() for i in g.selectedIndexes()}
        if len(chosen) >= (g.rowCount() if rows else g.columnCount()):
            self.status.setText("不能删除全部内容")
            return
        for n in sorted(chosen, reverse=True):
            g.removeRow(n) if rows else g.removeColumn(n)
        self._summary()

    def _copy(self, table: Table) -> None:
        data = QMimeData()
        data.setText(to_tsv(table))
        data.setHtml(to_html(table))
        QGuiApplication.clipboard().setMimeData(data)
        self.status.setText(f"已复制 {table.rows} 行 × {table.cols} 列，可以粘贴到 Excel")

    def copy_all(self) -> None:
        self._copy(self.table())

    def copy_selected(self) -> None:
        chosen = self.grid.selectedIndexes()
        if not chosen:
            self.copy_all()
            return
        rows, cols = [i.row() for i in chosen], [i.column() for i in chosen]
        self._copy(self.table((min(rows), min(cols), max(rows), max(cols))))

    def save(self) -> None:
        name = datetime.now().strftime("表格_%Y%m%d_%H%M%S.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "导出 Excel", str(self.folder / name), "Excel 工作簿 (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"
        try:
            write_xlsx(self.table(), path)
        except PermissionError:
            self.status.setText("保存失败：文件正在被 Excel 打开，或没有写入权限")
        except OSError:
            log.exception("导出 Excel 失败")
            self.status.setText("保存失败，请检查磁盘空间和保存位置")
        else:
            self.folder = Path(path).parent
            self.saved.emit(path)
            self.status.setText(f"已保存：{path}")

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Copy) and self.save_btn.isEnabled():
            self.copy_selected()
        elif event.matches(QKeySequence.StandardKey.Save) and self.save_btn.isEnabled():
            self.save()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self.alive = False
        self.closed.emit()
        super().closeEvent(event)
