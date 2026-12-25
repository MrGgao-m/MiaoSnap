import os
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog
from table_samples import DATA, WIDTHS, draw
from test_ui import wait

from miaosnap.app import Controller
from miaosnap.config import Config
from miaosnap.ocr import OcrEngine
from miaosnap.recorder import from_bgr
from miaosnap.table import Cell, Table, recognize_table
from miaosnap.table_window import TableWindow
from miaosnap.xlsx import column, number, to_html, to_tsv, write_xlsx

pytestmark = pytest.mark.usefixtures("app")
MERGED = [["部门工作量统计", "", "", "", "", ""], ["部门", "上午", "", "下午", "", "合计"],
          ["", "新签", "续签", "新签", "续签", ""], ["市场一部", "12", "8", "5", "9", "34"],
          ["", "3", "0", "1", "7", "11"], ["行政后勤", "20", "15", "18", "6", "59"]]
SPANS = [(0, 0, 1, 6), (1, 0, 2, 1), (1, 1, 1, 2), (1, 3, 1, 2), (1, 5, 2, 1), (3, 0, 2, 1)]
ADDRESS = [["姓名", "家庭住址", "备注"],
           ["张三", "湖南省长沙市天心区芙蓉南路二段一百八十八号中建大厦十二楼", "无"],
           ["李四", "湖北省武汉市洪山区珞喻路", "过敏史：青霉素"]]


@pytest.fixture(scope="module")
def ocr():
    import rapidocr
    real = rapidocr.RapidOCR  # 多组测试同时跑时，不限制线程数会互相拖慢
    rapidocr.RapidOCR = lambda params: real(params={**params, "EngineConfig.onnxruntime.intra_op_num_threads": 6})
    yield OcrEngine()
    rapidocr.RapidOCR = real


def texts(table):
    grid = [[None] * table.cols for _ in range(table.rows)]
    for c in table.cells:
        grid[c.row][c.col] = c.text
    return grid


STYLES = {"grid": {}, "rows": dict(style="rows", right=(6,)), "zebra": dict(style="zebra"),
          "plain": dict(style="plain", right=(3, 6)), "three": dict(style="three"),
          "dark": dict(dark=True, line="#4a4f57"), "cropped": dict(pad=(0, 0)), "small": dict(row=24, size=12),
          "scaled": dict(row=54, size=21, widths=[int(w * 1.5) for w in WIDTHS]),
          "wide": dict(style="rows", row=54, size=20, widths=[int(w * 3.4) for w in WIDTHS])}


@pytest.mark.parametrize("name", STYLES)
def test_styles(ocr, name):
    assert texts(recognize_table(ocr, draw(**STYLES[name]))) == DATA


def test_merged_cells(ocr):
    t = recognize_table(ocr, draw(MERGED, [120, 80, 80, 80, 80, 80], spans=SPANS))
    assert sorted((c.row, c.col, c.rowspan, c.colspan) for c in t.cells if c.rowspan * c.colspan > 1) == SPANS
    assert all(c.text == MERGED[c.row][c.col] for c in t.cells)


@pytest.mark.parametrize("style", ["grid", "rows"])
def test_wrapped_text_stays_in_one_cell(ocr, style):
    assert texts(recognize_table(ocr, draw(ADDRESS, [80, 240, 130], style=style, row=48))) == ADDRESS


def test_title_spans_columns(ocr):
    t = recognize_table(ocr, draw(style="rows", title="二〇二六年十二月部门客户费用明细表"))
    assert t.rows == len(DATA) + 1 and texts(t)[1:] == DATA
    assert [c.colspan > 1 for c in t.cells if c.row == 0 and c.text] == [True]


def test_long_table(ocr):
    data = [["编号", "单价", "状态"]] + [[f"A{1000 + i}", f"{100 + i * 7}.{i % 100:02d}", "已缴费"] for i in range(55)]
    t = recognize_table(ocr, draw(data, [90, 90, 90], style="rows", right=(1,)))
    assert texts(t) == data


def test_no_table(ocr):
    assert recognize_table(ocr, np.full((200, 300, 3), 255, np.uint8)).cells == []


def test_number_rules():
    assert number("1,280.50") == ("1280.50", "#,##0.00") and number("-3") == ("-3", "0")
    assert number("12.5%") == ("0.125", "0.0%") and number("0.00") == ("0.00", "0.00")
    for text in ("0012345678", "13800138000", "430102199001011234", "2026-12-24", "1,2", "", "5ml", "=1+1"):
        assert number(text) is None  # 这些必须按文字保存
    assert [column(i) for i in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]


def sample():
    return Table(3, 3, [Cell(0, 0, 1, 3, "标题 <&>"), Cell(1, 0, 2, 1, "=1+1"), Cell(1, 1, text="0012345678"),
                        Cell(1, 2, text="1,280.50"), Cell(2, 1, text="第一行\n第\"二\"行\x01"), Cell(2, 2, text="12.5%")])


def test_xlsx_opens_with_right_types(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "表 格.xlsx"
    write_xlsx(sample(), str(path))
    s = openpyxl.load_workbook(path).active
    assert s["A1"].value == "标题 <&>" and {str(m) for m in s.merged_cells.ranges} == {"A1:C1", "A2:A3"}
    assert s["A2"].value == "=1+1" and s["A2"].data_type != "f"  # 不会被当成公式
    assert s["B2"].value == "0012345678" and s["B2"].number_format == "@"
    assert s["C2"].value == 1280.5 and s["C2"].number_format == "#,##0.00"
    assert s["B3"].value == "第一行\n第\"二\"行" and s["C3"].value == 0.125 and s["C3"].number_format == "0.0%"
    assert [p.name for p in tmp_path.iterdir()] == ["表 格.xlsx"]
    with pytest.raises(OSError):
        write_xlsx(sample(), str(tmp_path / "没有" / "a.xlsx"))


def test_clipboard_formats():
    html = to_html(sample())
    assert 'colspan="3"' in html and 'rowspan="2"' in html and "&lt;&amp;&gt;" in html
    assert "mso-number-format:'\\@'\">0012345678" in html and "<td>1,280.50" in html
    assert to_tsv(sample()).split("\n")[1] == "=1+1\t0012345678\t1,280.50"


@pytest.fixture
def window(ocr, tmp_path):
    image = from_bgr(draw(MERGED, [120, 80, 80, 80, 80, 80], spans=SPANS), 1.5)
    w = TableWindow(image, ocr, tmp_path)
    w.show()
    assert not w.save_btn.isEnabled()
    wait(lambda: w.save_btn.isEnabled(), 40)
    yield w
    w.close()


def test_window(window, tmp_path, monkeypatch):
    w, g = window, window.grid
    assert g.rowCount() == 6 and g.columnSpan(0, 0) == 6 and "6 行 × 6 列" in w.status.text()
    g.setRangeSelected(g.selectedRanges()[0] if g.selectedRanges() else __import__(
        "PySide6.QtWidgets", fromlist=["x"]).QTableWidgetSelectionRange(3, 1, 3, 4), True)
    assert "求和 34" in w.status.text() and not w.source.box.isEmpty()
    QTest.keyClick(w, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QApplication.clipboard().text() == "12\t8\t5\t9"
    item = g.item(3, 1)
    g.blockSignals(True)
    item.setData(Qt.ItemDataRole.UserRole + 1, 0.1)
    g.blockSignals(False)
    w._summary()
    assert "标黄" in w.status.text()
    item.setText("13")
    assert "标黄" not in w.status.text()
    w.copy_all()
    data = QApplication.clipboard().mimeData()
    assert data.hasHtml() and 'colspan="6"' in data.html() and "13" in data.text()
    paths = []
    w.saved.connect(paths.append)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(tmp_path / "out"), ""))
    w.save()
    assert Path(paths[0]).name == "out.xlsx" and os.path.getsize(paths[0]) > 1000
    monkeypatch.setattr("miaosnap.table_window.write_xlsx", lambda *a: (_ for _ in ()).throw(PermissionError()))
    w.save()
    assert "Excel 打开" in w.status.text()
    g.clearSelection()
    g.selectRow(5)
    w._remove(True)
    assert g.rowCount() == 5 and w.table().rows == 5
    g.selectAll()
    w._remove(True)
    assert g.rowCount() == 5  # 不允许删光
    g.clearSelection()
    g.item(0, 0).setSelected(True)
    w.unmerge()
    assert g.columnSpan(0, 0) == 1 and len([c for c in w.table().cells if c.row == 0]) == 6


def test_controller_flow(isolated_home, ocr):
    c = Controller(Config())
    c.ocr = ocr
    try:
        c.on_captured("table", from_bgr(draw()), QRect(QPoint(0, 0), QPoint(10, 10)))
        w = c.tables[0]
        w.close()  # 识别完成前关闭不能出错
        assert c.tables == []
        pin = c.add_pin(from_bgr(draw()))
        next(a for a in pin.build_menu().actions() if a.text() == "识别表格").trigger()
        wait(lambda: c.tables[0].save_btn.isEnabled(), 40)
        assert c.tables[0].grid.item(3, 6).text() == "15,300.00"
        c.tables[0].close()
        c.close_pins()
    finally:
        c.tray.hide()
