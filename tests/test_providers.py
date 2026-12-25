"""大模型服务商：预设、切换、测试连接。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from miaosnap import providers
from miaosnap.config import Config, home_dir
from miaosnap.settings import SettingsDialog
from miaosnap.translate import LlmTranslator, TranslateError
from test_ui import wait


def test_presets():
    assert len({p.id for p in providers.PROVIDERS}) == len(providers.PROVIDERS)
    for p in providers.PROVIDERS:
        assert p.off and (p.id == "custom" or providers.guess(p.url) == p.id)
        assert not p.url.endswith("/")
    assert providers.guess("") == "ollama" and providers.guess("http://10.0.0.8:8000/v1") == "custom"
    assert providers.guess("https://notdeepseek.com/v1") == "custom" and providers.guess("http://x:bad/v1") == "custom"
    assert providers.get("不存在").id == "custom"


@pytest.mark.parametrize("url, want", [("", "ollama"), ("https://api.deepseek.com", "deepseek"), ("http://10.0.0.8/v1", "custom")])
def test_old_settings_get_provider(isolated_home, url, want):
    path = home_dir() / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"engine": "llm", "llm_base_url": url, "llm_model": "m", "llm_api_key": "k"}), "utf-8")
    cfg = Config.load()
    assert (cfg.llm_provider, cfg.llm_model, cfg.llm_api_key) == (want, "m", "k")
    assert cfg.llm_base_url == (url or "http://127.0.0.1:11434/v1")


@pytest.fixture
def server():
    state = {"bodies": [], "code": 200, "reject": False}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["bodies"].append(body)
            code = 400 if state["reject"] and len(body) > 2 else state["code"]
            self.send_response(code)
            self.end_headers()
            good = {"choices": [{"message": {"content": '{"1": "另存为"}'}}]}
            self.wfile.write(json.dumps(good if code == 200 else {"error": {"message": "bad  key"}}).encode())

        def log_message(self, *a):
            pass

    http = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{http.server_port}/v1"
    yield state
    http.shutdown()
    http.server_close()


@pytest.mark.parametrize("p", providers.PROVIDERS, ids=lambda p: p.id)
def test_thinking_off_per_provider(server, p):
    cfg = Config(llm_provider=p.id, llm_base_url=server["url"], llm_model="m")
    llm = LlmTranslator(cfg)
    assert llm.translate(["a"], "zh") == ["另存为"]
    assert {k: v for k, v in server["bodies"][-1].items() if k not in ("model", "messages")} == p.off
    server["reject"], server["bodies"][:] = True, []
    assert llm.translate(["a"], "zh") == ["另存为"] == llm.translate(["b"], "zh")
    assert [len(b) for b in server["bodies"]] == [3, 2, 2]  # 被拒绝过就不再带
    assert p.off  # 预设没有被改掉


@pytest.mark.parametrize("code, words", [(401, "API Key"), (402, "余额"), (404, "模型名"), (429, "额度"), (503, "服务商出错")])
def test_http_errors_are_explained(server, code, words):
    server["code"] = code
    with pytest.raises(TranslateError, match=f"{words}.*HTTP {code}.*bad key"):
        LlmTranslator(Config(llm_base_url=server["url"], llm_model="m")).translate(["a"], "zh")


def test_switch_provider_remembers(app, isolated_home):
    d = SettingsDialog(Config(engine="llm", llm_model="qwen3.5:9b"))
    d.show()
    assert d.provider.text() == "本机 Ollama" and len(d.provider.build().actions()) == len(providers.PROVIDERS)
    d.provider.choose("deepseek")
    assert d.edits["llm_base_url"].text() == "https://api.deepseek.com/v1" and d.edits["llm_model"].text() == ""
    d.edits["llm_model"].setText("ds")
    d.edits["llm_api_key"].setText("k1")
    d.provider.choose("ollama")
    assert (d.edits["llm_model"].text(), d.edits["llm_api_key"].text()) == ("qwen3.5:9b", "")
    d.result_config().save()
    d.close()
    d = SettingsDialog(Config.load())
    d.show()
    assert d.result_config() == Config.load()
    d.provider.choose("deepseek")
    got = d.result_config()
    assert (got.llm_provider, got.llm_model, got.llm_api_key) == ("deepseek", "ds", "k1")
    assert got.llm_saved == {"ollama": {"url": "http://127.0.0.1:11434/v1", "model": "qwen3.5:9b", "key": ""}}
    d.close()


def test_connection_test(app, server):
    d = SettingsDialog(Config(engine="llm", llm_provider="custom", llm_base_url=server["url"]))
    d.show()
    d.test_button.click()
    assert "先填写" in d.test_note.text() and not server["bodies"]
    d.edits["llm_model"].setText("m")
    d.test_button.click()
    assert d.test_button.text() == "取消测试"
    wait(lambda: d.test_job is None)
    assert "连接正常" in d.test_note.text() and "另存为" in d.test_note.text() and d.test_button.text() == "测试连接"
    server["code"] = 401
    d.test_button.click()
    wait(lambda: d.test_job is None)
    assert "API Key" in d.test_note.text()
    d.test_button.click()
    d.reject()  # 测试途中关窗口
    assert d.test_job is None
