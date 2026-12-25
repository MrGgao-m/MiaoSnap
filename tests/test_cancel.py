"""翻译到一半取消。"""
import select
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from PySide6.QtCore import QPoint, Qt, QThreadPool
from PySide6.QtTest import QTest

from miaosnap import translate, worker
from miaosnap.app import Controller
from miaosnap.config import Config
from miaosnap.ocr import Block, Line
from miaosnap.pin import PinWindow
from test_ui import shot, wait


@pytest.fixture
def slow():
    """收到请求后一直不回答，记录客户端有没有断开。"""
    state = {"asked": 0, "gone": 0}
    stop = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            state["asked"] += 1
            while not stop.is_set():
                if select.select([self.connection], [], [], 0.05)[0]:
                    state["gone"] += 1
                    return

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{server.server_port}/v1"
    yield state
    stop.set()
    server.shutdown()
    server.server_close()


@pytest.fixture
def ctl(app, slow, isolated_home, monkeypatch):
    c = Controller(Config(engine="llm", llm_base_url=slow["url"], llm_model="m"))
    monkeypatch.setattr(c.ocr, "recognize", lambda bgr: [Line("Hello world", 10, 10, 200, 30)])
    yield c
    worker.cancel_all()
    for pin in c.pins:
        pin.locked = False
    c.close_pins()
    c.tray.hide()


@pytest.mark.parametrize("how", ["esc", "click", "menu", "close"])
def test_cancel_on_pin(ctl, slow, how):
    pin = ctl.add_pin(shot(), QPoint(20, 20))
    ctl.translate_pin(pin)
    wait(lambda: slow["asked"] == 1)
    pin.grab()
    if how == "esc":
        pin.set_locked(True)  # 锁定时也能取消
        QTest.keyClick(pin, Qt.Key.Key_Escape)
    elif how == "click":
        QTest.mouseClick(pin, Qt.MouseButton.LeftButton, pos=pin._chip()[2].center())
    elif how == "menu":
        next(a for a in pin.build_menu().actions() if a.text() == "取消翻译").trigger()
    else:
        pin.close()
    wait(lambda: slow["gone"] == 1)  # 真正断开，不是只藏起来
    wait(lambda: not worker._active)
    if how != "close":
        assert pin in ctl.pins and not pin.busy and pin.status == "" and not pin.translated
        ctl.translate_pin(pin)  # 可以马上重新翻译
        wait(lambda: slow["asked"] == 2)
        assert pin.busy


def test_cancel_in_source_editor(ctl, slow):
    pin = ctl.add_pin(shot(), QPoint(20, 20))
    pin.set_translation([Block([Line("Hello world", 10, 10, 200, 30)], translation="你好")], shot())
    ctl.edit_source(pin)
    w = ctl.source_editors[pin]
    assert not w.stop.isVisible()
    w.start()
    wait(lambda: slow["asked"] == 1)
    assert w.stop.isVisible()
    w.grab()
    w.stop.click()
    wait(lambda: slow["gone"] == 1)
    assert not w.busy and "已取消" in w.status.text() and pin.blocks[0].translation == "你好"
    w.start()
    wait(lambda: slow["asked"] == 2)
    w.close()  # 关窗口也要停
    wait(lambda: slow["gone"] == 2)


def test_quit_does_not_wait(ctl, slow):
    ctl.translate_pin(ctl.add_pin(shot(), QPoint(20, 20)))
    wait(lambda: slow["asked"] == 1)
    begin = time.monotonic()
    worker.cancel_all()
    assert QThreadPool.globalInstance().waitForDone(3000) and time.monotonic() - begin < 2


def test_too_slow_says_so(slow, monkeypatch):
    monkeypatch.setattr(translate, "TIMEOUT", 0.3)
    cfg = Config(llm_base_url=slow["url"], llm_model="m")
    with pytest.raises(translate.TranslateError, match="还没有结果"):
        translate.LlmTranslator(cfg).translate(["a"], "zh")


def test_chip_fits_and_stops(app):
    pin = PinWindow(shot())
    pin.show()
    pin.set_status("翻译中…")
    text, box, stop = pin._chip()
    assert text == "翻译中" and box.contains(stop) and pin._spinner.isActive()
    QTest.mouseMove(pin, stop.center())
    wait(lambda: pin._over_stop)
    pin.grab()
    pin.set_status("")
    assert not pin._spinner.isActive() and not pin._over_stop
    pin.close()
    tiny = PinWindow(shot().copy(0, 0, 80, 50))
    tiny.show()
    tiny.set_status("识别中…")
    text, box, stop = tiny._chip()
    assert text == "" and tiny.rect().contains(box) and box.contains(stop)
    tiny.close()


def test_local_address_skips_proxy(slow, monkeypatch):
    """系统代理没有排除 127.0.0.1 时，也要直接连本机。"""
    monkeypatch.setattr(translate, "TIMEOUT", 0.3)
    monkeypatch.setattr(translate.urllib.request, "getproxies", lambda: {"http": "http://127.0.0.1:9"})
    monkeypatch.setattr(translate.urllib.request, "proxy_bypass", lambda host: False)
    for host in ("127.0.0.1", "localhost"):
        cfg = Config(llm_base_url=slow["url"].replace("127.0.0.1", host), llm_model="m")
        with pytest.raises(translate.TranslateError, match="还没有结果"):  # 已经连到服务，只是它不回答
            translate.LlmTranslator(cfg).translate(["a"], "zh")
    assert slow["asked"] == 2
    cfg = Config(llm_base_url="http://192.0.2.1/v1", llm_model="m")  # 外面的地址仍然走代理，这里代理没开
    with pytest.raises(translate.TranslateError, match="没有启动"):
        translate.LlmTranslator(cfg).translate(["a"], "zh")
    assert translate.is_local("http://[::1]:11434/v1") and not translate.is_local("http://10.0.0.8/v1")
