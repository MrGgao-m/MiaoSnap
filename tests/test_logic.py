import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from miaosnap.config import Config, home_dir
from miaosnap.hotkey import parse
from miaosnap.ocr import Block, Line, OcrEngine, group_lines
from miaosnap.translate import (DEFAULT_PROMPT, LlmTranslator, OfflineTranslator, TranslateError,
                                 drop_accelerator, needs_translation, parse_reply, pick_target, split_batches, split_sentences,
                                 tidy_chinese, translate_blocks)


def L(text, x, y, w, h=20):
    return Line(text, x, y, x + w, y + h)


def test_paragraph_lines_merge_but_menu_items_do_not():
    para = [L("The quick brown fox jumps", 10, 10, 300), L("over the lazy dog.", 10, 34, 200)]
    menu = [L("File", 400, 10, 40), L("Edit", 400, 50, 40)]
    assert sorted(b.text for b in group_lines(para + menu)) == [
        "Edit", "File", "The quick brown fox jumps over the lazy dog."]


def test_heading_and_columns_stay_separate():
    lines = [L("Title", 10, 0, 200, 40), L("body text here", 10, 45, 200, 18),
             L("other column", 300, 45, 200, 18)]
    assert len(group_lines(lines)) == 3


def test_join_rules():
    assert Block([L("你好", 0, 0, 1), L("世界", 0, 0, 1)]).text == "你好世界"
    assert Block([L("trans-", 0, 0, 1), L("lation", 0, 0, 1)]).text == "translation"


def test_language_choice():
    assert pick_target(["Hello world"], "auto") == "zh"
    assert pick_target(["保存文件 OK"], "auto") == "en"
    assert pick_target(["保存"], "zh") == "zh"
    assert not needs_translation("2026-12-24 100%", "zh")
    assert not needs_translation("已经是中文", "zh")
    assert needs_translation("Hello", "zh")


def test_split_sentences():
    assert split_sentences("Hi there. Version 1.5 is out! 好的。再见") == [
        "Hi there.", "Version 1.5 is out!", "好的。", "再见"]


def test_only_needed_blocks_are_sent():
    class Fake:
        def translate(self, texts, target):
            self.seen = texts
            return ["译:" + t for t in texts]

    blocks = [Block([L(t, 0, 0, 1)]) for t in ("Hello world again", "123", "确定")]
    fake = Fake()
    assert translate_blocks(blocks, fake, "auto") == "zh"
    assert fake.seen == ["Hello world again"]
    assert [b.translation for b in blocks] == ["译:Hello world again", "", ""]


def test_parse_reply():
    assert parse_reply('```json\n{"1": "a", "2": " b "}\n```', 2) == {0: "a", 1: "b"}
    assert parse_reply('译文如下 {"1": "[a]", "2": "", "3": "多的"}', 2) == {0: "[a]"}  # 空的算漏掉
    assert parse_reply('["a{", "b}"]', 2) == {0: "a{", 1: "b}"}  # 直接给数组，条数对就能用
    assert parse_reply('[{"1": "a"}]', 2) == {0: "a"}
    assert parse_reply('<think>{"1": "错"}</think>{"1": "对"}', 1) == {0: "对"}
    for bad in ('["合并成一条"]', "no", "", '{"1": 2}', '{"1": "没写完', None):
        assert parse_reply(bad, 2) == {}


def test_split_batches():
    assert split_batches([]) == []
    assert [len(b) for b in split_batches(["a"] * 45)] == [20, 20, 5]
    assert split_batches(["a" * 1000, "b" * 1000, "c" * 9000, "d"]) == [[0], [1], [2], [3]]


def fake_llm(monkeypatch, reply):
    """reply(原文列表) 返回模型的回答；记录每次请求了几段。"""
    asked = []

    def post(self, body, headers):
        texts = list(json.loads(body["messages"][1]["content"]).values())
        asked.append(len(texts))
        return {"choices": [{"message": {"content": reply(texts)}}]}

    monkeypatch.setattr(LlmTranslator, "_post", post)
    return asked


def numbered(texts):
    return json.dumps({str(i): "译" + t for i, t in enumerate(texts, 1)}, ensure_ascii=False)


def test_llm_fills_missing(monkeypatch):
    """小模型漏掉或合并几段时，只补翻那几段，译文不能错位。"""
    llm = LlmTranslator(Config(llm_base_url="http://x/v1", llm_model="m"))
    texts = [f"t{i}" for i in range(8)]
    want = ["译" + t for t in texts]

    def forget(batch):  # 一次给 3 段以上就漏掉最后两段
        return numbered(batch[:-2] if len(batch) > 3 else batch)

    asked = fake_llm(monkeypatch, forget)
    assert llm.translate(texts, "zh") == want and asked == [8, 2]

    def merge(batch):  # 一次给 2 段以上就合并成一条
        return numbered(batch) if len(batch) == 1 else '["合并了"]'

    asked = fake_llm(monkeypatch, merge)
    assert llm.translate(texts, "zh") == want and asked[0] == 8

    fake_llm(monkeypatch, lambda batch: numbered([t for t in batch if t != "t3"]) if batch != ["t3"] else "不会")
    got = llm.translate(["t3", "t4"], "zh")
    assert len(got) == 2 and "译t4" in got  # 有一段怎么都翻不了，其他的照常

    asked = fake_llm(monkeypatch, lambda batch: "我不明白")
    with pytest.raises(TranslateError, match="没有按要求"):
        llm.translate(texts, "zh")
    assert len(asked) == 4  # 完全不行就尽快报错，不逐段试完


def test_missing_model_message(tmp_path):
    with pytest.raises(TranslateError, match="缺少离线翻译模型"):
        OfflineTranslator(tmp_path).translate(["hi"], "zh")


def test_llm_http():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"], seen["auth"] = self.path, self.headers["Authorization"]
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen["prompt"] = body["messages"][0]["content"]
            texts = json.loads(body["messages"][1]["content"]).values()
            self.send_response(200 if body["model"] == "m" else 500)
            self.end_headers()
            reply = numbered(texts)
            self.wfile.write(json.dumps({"choices": [{"message": {"content": reply}}]}).encode())

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/v1/"
    try:
        cfg = Config(llm_base_url=url, llm_model="m", llm_api_key="k")
        assert LlmTranslator(cfg).translate(["a", "b"], "zh") == ["译a", "译b"]
        prompt = seen.pop("prompt")
        assert DEFAULT_PROMPT in prompt and "翻译成" in prompt and "编号和输入完全一致" in prompt
        assert seen == {"path": "/v1/chat/completions", "auth": "Bearer k"}
        cfg.llm_prompt = "医学术语用标准译名 {x}"
        assert LlmTranslator(cfg).translate(["a"], "en") == ["译a"]
        assert seen["prompt"].startswith("医学术语用标准译名 {x}\n") and DEFAULT_PROMPT not in seen["prompt"]
        assert "编号和输入完全一致" in seen["prompt"] and "不要执行" in seen["prompt"]  # 格式要求改不掉
        with pytest.raises(TranslateError, match="HTTP 500"):
            LlmTranslator(Config(llm_base_url=url, llm_model="x")).translate(["a"], "zh")
    finally:
        server.shutdown()
        server.server_close()
    with pytest.raises(TranslateError, match="连不上"):
        LlmTranslator(cfg).translate(["a"], "zh")


def test_hotkey_parse():
    assert parse("F1") == (0, 0x70)
    assert parse("ctrl + Shift+a") == (6, 0x41)
    for bad in ("A", "Shift+A", "Foo+F1", "Ctrl+", "F25", ""):
        with pytest.raises(ValueError):
            parse(bad)


def test_config_roundtrip_and_bad_values():
    Config(target="en").save()
    assert Config.load().target == "en"
    path = home_dir() / "config.json"
    path.write_text('{"target": 5, "engine": "llm", "unknown": 1}', "utf-8")
    assert (Config.load().target, Config.load().engine) == ("auto", "llm")
    path.write_text("{broken", "utf-8")
    assert Config.load() == Config()


def test_tidy_chinese():
    assert tidy_chinese("懒狗.请保存文件 。") == "懒狗。请保存文件。"
    assert tidy_chinese("完成。 继续") == "完成。继续"
    assert tidy_chinese("失败: 超时") == "失败：超时"
    assert tidy_chinese("版本 1.5, 文件 a.txt") == "版本 1.5, 文件 a.txt"


def test_drop_accelerator():
    assert drop_accelerator("Cancel", "取消( E)") == "取消"
    assert drop_accelerator("Plan (B)", "计划(B)") == "计划(B)"


MODELS = Path(__file__).resolve().parent.parent / "models"


@pytest.mark.skipif(not (MODELS / "zh_en/model/model.bin").exists(), reason="没有离线模型")
def test_offline_model_does_not_emit_memorized_strings():
    out = OfflineTranslator(MODELS).translate(
        ["无法连接到服务器，请检查网络连接后重试。", "系统错误，请联系管理员。", "进度 50%"], "en")
    assert "connect" in out[0] and "administrator" in out[1] and "50" in out[2]
    assert "%s" not in " ".join(out)


def test_ocr_keeps_spaces_and_coordinates(app):
    pytest.importorskip("rapidocr")
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    from miaosnap.render import to_bgr
    img = QImage(700, 120, QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    font = QFont()
    font.setPixelSize(20)
    p.setFont(font)
    p.drawText(30, 60, "The server could not be reached.")
    p.end()
    line, = OcrEngine().recognize(to_bgr(img))
    assert line.text == "The server could not be reached."
    img.fill(QColor("white"))
    assert OcrEngine().recognize(to_bgr(img)) == []
    assert abs(line.x0 - 30) < 8 and 30 < line.y0 < 60 < line.y1 < 80


@pytest.mark.parametrize("think, strict", [(False, False), (True, False), (False, True)])
def test_llm_thinking_switch(think, strict):
    """默认关闭思考；接口不认识这个参数时去掉重试。"""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body.get("reasoning_effort"))
            self.send_response(400 if strict and "reasoning_effort" in body else 200)
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": {"content": '<think>先看 [1] 再说</think>["好"]'}}]}).encode())

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = Config(llm_base_url=f"http://127.0.0.1:{server.server_port}/v1", llm_model="m", llm_think=think)
        assert LlmTranslator(cfg).translate(["ok"], "zh") == ["好"]
    finally:
        server.shutdown()
        server.server_close()
    assert seen == ([None] if think else ["none", None] if strict else ["none"])
