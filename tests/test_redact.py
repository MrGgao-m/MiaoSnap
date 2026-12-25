import re

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from table_samples import DATA, WIDTHS, draw
from test_ui import LEFT, NONE, drag, shot, wait
from test_v4 import draw_loop

from miaosnap.annotate import Shape, compose
from miaosnap.capture import Overlay
from miaosnap.ocr import Line, OcrEngine
from miaosnap.recorder import from_bgr
from miaosnap.redact import find_private
from miaosnap.render import to_bgr

pytestmark = pytest.mark.usefixtures("app")


def hidden(*texts, off=(), words=""):
    """每行一段文字，返回被遮住的字。"""
    lines = [Line(t, 0, i * 30, len(t) * 10, i * 30 + 20,
                  chars=[(c, k * 10.0, k * 10.0 + 9) for k, c in enumerate(t)]) for i, t in enumerate(texts)]
    out = []
    for x0, y0, x1, y1 in find_private(lines, set(off), words):
        t = texts[round(y0 / 30)]
        out.append(t[round((x0 + 3) / 10):round((x1 - 2) / 10)])
    return sorted(out)


def test_patterns():
    assert hidden("电话13800138000转8") == ["13800138000"]
    assert hidden("身份证430102199001011234，备注") == ["430102199001011234"]
    assert hidden("43010219900101123X") == ["43010219900101123X"]
    assert hidden("0731-88881234") == ["0731-88881234"] and hidden("zhang.san@example.com") == ["zhang.san@example.com"]
    assert hidden("会员卡0012345678") == ["0012345678"]
    assert hidden("姓名：欧阳明月，年龄：32") == ["欧阳明月"]
    assert hidden("姓名：张三性别：男住址：长沙市芙蓉路1号") == ["张三", "长沙市芙蓉路1号"]
    for safe in ("2026-12-24 10:30:55", "费用1,280.50元", "123456789.25", "订单 20261224", "姓名", "年龄：45"):
        assert hidden(safe) == [], safe


def test_kinds_can_be_turned_off():
    line = "电话13800138000证430102199001011234卡622202110012345678"
    assert len(hidden(line)) == 3
    assert hidden(line, off=["phone"]) == ["430102199001011234", "622202110012345678"]  # 也不会当成编号遮掉
    assert hidden(line, off=["phone", "id", "number"]) == []
    assert hidden("姓名：张三，住址：长沙", off=["name"]) == ["长沙"]


def test_custom_words():
    assert hidden("经办人李四，单号ZY20261", words="李四, ZY*") == ["ZY20261", "李四"]
    assert hidden("Dr. Smith said", words="dr.smith") == ["Dr. Smith"]  # 忽略大小写和空格
    assert hidden("职业：高级工程师，费用：20", words="职业：") == ["高级工程师"]
    assert hidden("a(b)c+", words="(b)c+") == ["(b)c+"]  # 符号按原样查找
    assert hidden("随便什么 123", words=" ，、*，：") == []  # 空的、只有星号的不算


def test_known_name_is_hidden_everywhere():
    assert hidden("姓名：张三丰", "张三丰今日来访", "李四今日来访") == ["张三丰", "张三丰"]


@pytest.fixture(scope="module")
def ocr():
    import rapidocr
    real = rapidocr.RapidOCR
    rapidocr.RapidOCR = lambda params: real(params={**params, "EngineConfig.onnxruntime.intra_op_num_threads": 6})
    yield OcrEngine()
    rapidocr.RapidOCR = real


def redacted(ocr, monkeypatch, bgr):
    """在截图界面里点自动打码，返回结果图里还能认出的文字。"""
    monkeypatch.setattr(Overlay, "redact_off", set())
    monkeypatch.setattr(Overlay, "redact_words", "")
    monkeypatch.setattr(Overlay, "save_redact", None)
    monkeypatch.setattr(Overlay, "ocr", ocr)
    image = from_bgr(bgr)
    o = Overlay(QApplication.primaryScreen(), image)
    o.setFixedSize(image.size())
    o.show()
    o.sel = QRect(QPoint(0, 0), image.size())
    o._place_bar()
    o.auto_redact()
    assert o.redact_box.isVisible()
    o.auto_redact()  # 再点收起面板，不会重复识别
    assert "正在" in o.message and o.redact_box.isHidden()
    wait(lambda: not o.scanning, 40)
    o.grab()
    text = "\n".join(l.text for l in ocr.recognize(to_bgr(compose(o.shot, o.sel, o.shapes))))
    return o, text


def test_list_page(ocr, monkeypatch):
    o, text = redacted(ocr, monkeypatch, draw(style="rows"))
    for row in DATA[1:]:
        assert row[1] not in text and (not row[4] or row[4] not in text), text
    for keep in ("客户姓名", "市场一部", "客户服务", "1,280.50", "15,300.00", "会员卡号"):
        assert keep in text
    count = len(o.shapes)
    assert count == 9 and "9 处" in o.message
    o.undo()  # 一次撤销全部
    assert o.shapes == []
    o.close()


def test_options_apply_at_once(ocr, monkeypatch):
    o, _ = redacted(ocr, monkeypatch, draw(style="rows"))
    saved = []
    monkeypatch.setattr(Overlay, "save_redact", lambda off, words: saved.append((off, words)))
    o.set_tool("rect")
    drag(o, (300, 180), (340, 200))
    o.auto_redact()
    box = o.redact_box
    assert box.isVisible() and not o.scanning and len(o.shapes) == 10  # 不用再识别，自己画的保留

    def visible():
        return "".join(l.text for l in ocr.recognize(to_bgr(compose(o.shot, o.sel, o.shapes))))

    box.chips["name"].click()
    assert saved[-1] == ({"name"}, "") and len(o.shapes) == 5
    assert "欧阳明月" in visible() and "0012345678" not in visible()
    box.words.setFocus()
    QTest.keyClicks(box.words, "15,300.00")
    box.words.setText("客户服务，费用：")
    QTest.keyClick(box.words, Qt.Key.Key_Return)
    text = visible()
    assert "客户服务" not in text and "1,280.50" not in text and "350.00" not in text and "市场一部" in text
    assert saved[-1][1] == "客户服务，费用：" and o.isVisible()  # 回车没有触发复制
    QTest.keyClick(box.words, Qt.Key.Key_Escape)
    assert not box.isVisible() and o.isVisible()
    o.undo()
    assert "客户服务" in visible()
    again = Overlay(QApplication.primaryScreen(), o.shot)
    assert again.redact_box.off == {"name"} and again.redact_box.words.text() == "客户服务，费用："  # 下次沿用
    o.close()


def test_options_are_saved(isolated_home, monkeypatch):
    from miaosnap.app import Controller
    from miaosnap.config import Config
    for name in ("redact_off", "redact_words", "save_redact", "ocr"):
        monkeypatch.setattr(Overlay, name, getattr(Overlay, name))
    c = Controller(Config())
    try:
        Overlay.save_redact({"name", "email"}, "张三")
    finally:
        c.tray.hide()
    cfg = Config.load()
    assert cfg.redact_off == "email,name" and cfg.redact_words == "张三"
    c = Controller(cfg)
    c.tray.hide()
    assert Overlay.redact_off == {"name", "email"} and Overlay.redact_words == "张三"


def test_form_page(ocr, monkeypatch):
    rows = [["姓名：欧阳明月", "性别：女", "年龄：32岁"], ["联系电话：13900001111", "民族：汉", "部门：市场一部"],
            ["身份证号：430102199001011234", "费用：350.00", "日期：2026-12-24"], ["家庭住址：长沙市天心区芙蓉南路188号", "", ""]]
    o, text = redacted(ocr, monkeypatch, draw(rows, [330, 150, 170], style="plain", size=16))
    for private in ("欧阳", "明月", "1390000", "00001111", "4301021", "19900101", "天心", "芙蓉"):
        assert private not in text, text
    for keep in ("女", "32", "市场一部", "350.00", "2026-12-24"):
        assert keep in text, text
    o.close()


def test_nothing_found_and_closed_early(ocr, monkeypatch):
    o, _ = redacted(ocr, monkeypatch, draw([["部门", "数量"], ["行政后勤", "12"]], [120, 80]))
    assert o.shapes == [] and "没有找到" in o.message
    o.redact_lines = None
    o.auto_redact()
    assert o.scanning
    o.close()
    o.deleteLater()
    QApplication.processEvents()
    QTest.qWait(1500)  # 识别完成时截图已经关闭，不能出错


def test_normal_ocr_after_redact_has_no_char_boxes(ocr):
    assert all(l.chars is None for l in ocr.recognize(draw()))


@pytest.fixture
def overlay(monkeypatch):
    monkeypatch.setattr(Overlay, "last_form", {"spotlight": "rect", "mosaic": "rect"})
    base = shot(1.0, "white")
    for x in range(0, base.width(), 4):  # 细条纹，打码后会变成均匀的灰色
        for dx in (0, 1):
            for y in range(base.height()):
                base.setPixelColor(x + dx, y, QColor("black"))
    o = Overlay(QApplication.primaryScreen(), base)
    o.show()
    drag(o, (5, 5), (700, 500))  # (0, 0) 会被 QTest 当成窗口中心
    o.set_tool("mosaic")
    yield o
    o.close()


def blurred(o, x, y):
    out = compose(o.shot, o.sel, o.shapes)
    x, y = x - o.sel.x(), y - o.sel.y()
    values = [out.pixelColor(x + i, y).lightness() for i in range(4)]
    return max(values) - min(values) < 60


def test_mosaic_ellipse_and_brush(overlay):
    o = overlay
    assert o.forms.isVisible() and not o.forms.buttons["free"].isVisible() and not o.forms.slider.isVisible()
    o.forms.buttons["ellipse"].click()
    drag(o, (100, 100), (300, 200))
    assert blurred(o, 200, 150) and not blurred(o, 104, 104)
    o.forms.buttons["brush"].click()
    assert o.forms.slider.isVisible() and o.tool == "mosaic"
    o.forms.slider.setValue(6)
    draw_loop(o, [(400, 100), (500, 100), (500, 200)])
    s = o.shapes[1]
    assert s.form == "brush" and s.brush == 30
    assert blurred(o, 450, 100) and blurred(o, 500, 150) and not blurred(o, 440, 160)
    o.forms.slider.setValue(20)  # 画完仍选中，直接变粗
    assert o.shapes[1].brush == 72 and blurred(o, 440, 130)
    QTest.mouseClick(o, LEFT, NONE, QPoint(600, 400))  # 点一下涂一个圆点
    assert len(o.shapes) == 3 and blurred(o, 600, 400)
    o.set_tool("spotlight")
    assert o.forms.buttons["free"].isVisible() and not o.forms.buttons["brush"].isVisible()
    o.grab()


def test_brush_point_is_ascii_safe():
    s = Shape("mosaic", QColor(), 4, [QPointF(5, 5)], form="brush")
    assert not s.is_trivial() and s.region().boundingRect().width() == 24
    assert re.match("brush", s.form) and Qt is not None
