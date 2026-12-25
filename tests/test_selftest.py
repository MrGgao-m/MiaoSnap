import threading

import pytest

from miaosnap import selftest

pytestmark = pytest.mark.usefixtures("app")


def test_quick_checks_pass(tmp_path):
    for name, check in selftest.CHECKS:
        if name not in ("提取文字", "离线翻译"):  # 这两项较慢，别的测试已经覆盖
            assert check(tmp_path), name


def test_in_thread():
    assert selftest._in_thread(lambda: threading.current_thread() is not threading.main_thread())
    with pytest.raises(OSError, match="线程模式"):
        selftest._in_thread(lambda: (_ for _ in ()).throw(OSError("线程模式")))


def test_waiting_keeps_answering():
    """线程里的工作要等主线程应答时，不能互相卡住。"""
    from PySide6.QtCore import QObject, Qt, Signal

    class Asker(QObject):
        ask = Signal()

    asker, answered = Asker(), threading.Event()
    asker.ask.connect(answered.set, Qt.ConnectionType.QueuedConnection)

    def work():
        asker.ask.emit()
        return answered.wait(3)

    assert selftest._in_thread(work) is True
    with pytest.raises(TimeoutError, match="停在"):
        selftest._in_thread(lambda: threading.Event().wait(2), 0.2)


@pytest.mark.parametrize("stage", ["create", "query"])
def test_browser_check(monkeypatch, stage, tmp_path):
    class Broken:
        def __init__(self):
            if stage == "create":
                raise OSError("没有这个接口")

        def root(self, _):
            raise OSError("没有响应")

    import ctypes
    from types import SimpleNamespace
    monkeypatch.setattr("miaosnap.uia.Uia", Broken)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=SimpleNamespace(GetDesktopWindow=lambda: 1)), raising=False)
    monkeypatch.setattr(selftest, "CHECKS", [("网页区块", selftest._browser)])
    monkeypatch.setattr(selftest, "WINDOWS", [])
    bad = selftest.run(str(tmp_path / "r"))
    text = (tmp_path / "r").read_text("utf-8")
    assert (bad, "[失败]" in text, "[提醒]" in text) == ((1, True, False) if stage == "create" else (0, False, True))


def test_report_names_the_broken_part(tmp_path, monkeypatch):
    def broken(_):
        raise ImportError("少了组件")

    monkeypatch.setattr(selftest, "CHECKS", [("甲", lambda _: "好"), ("乙", broken), ("丙", lambda _: "好")])
    monkeypatch.setattr(selftest, "WINDOWS", [])
    report = tmp_path / "r.txt"
    assert selftest.run(str(report)) == 1
    text = report.read_text("utf-8")
    assert "[通过] 甲" in text and "[失败] 乙" in text and "少了组件" in text and "[通过] 丙" in text and "1 项没通过" in text
