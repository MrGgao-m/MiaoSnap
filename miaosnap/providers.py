"""大模型服务商：接口地址，以及各家关闭思考的写法（2026-12 对照官方文档）。"""
from __future__ import annotations

import urllib.parse
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    url: str
    model: str  # 示例，只用来提示
    hosts: tuple[str, ...] = ()
    off: dict = field(default_factory=dict)  # 请求里加上它就不思考


EFFORT = {"reasoning_effort": "none"}
THINKING = {"thinking": {"type": "disabled"}}
ENABLE = {"enable_thinking": False}

PROVIDERS = [
    Provider("ollama", "本机 Ollama", "http://127.0.0.1:11434/v1", "qwen3.5:9b", (), EFFORT),
    Provider("deepseek", "DeepSeek", "https://api.deepseek.com/v1", "deepseek-flash", ("deepseek.com",), THINKING),
    Provider("bailian", "阿里云百炼（通义千问）", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-flash",
             ("aliyuncs.com",), ENABLE),
    Provider("zhipu", "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", "glm-5.2", ("bigmodel.cn",), THINKING),
    Provider("kimi", "月之暗面 Kimi", "https://api.moonshot.cn/v1", "kimi-k2.6", ("moonshot.cn",), THINKING),
    Provider("ark", "火山方舟（豆包）", "https://ark.cn-beijing.volces.com/api/v3", "doubao-seed-2-2-turbo-261215",
             ("volces.com",), THINKING),
    Provider("siliconflow", "硅基流动", "https://api.siliconflow.cn/v1", "deepseek-ai/DeepSeek-V4-Flash",
             ("siliconflow.cn",), ENABLE),
    Provider("openai", "OpenAI", "https://api.openai.com/v1", "gpt-5.5", ("openai.com",), EFFORT),
    Provider("custom", "其他（OpenAI 兼容）", "", "按服务商的说明填写", (), EFFORT),
]
BY_ID = {p.id: p for p in PROVIDERS}


def get(name: str) -> Provider:
    return BY_ID.get(name, BY_ID["custom"])


def guess(url: str) -> str:
    """旧设置里只有地址，从地址认出是哪家。"""
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError:
        return "custom"
    if not url or (host in ("127.0.0.1", "localhost", "::1") and port == 11434):
        return "ollama"
    for p in PROVIDERS:
        if any(host == h or host.endswith("." + h) for h in p.hosts):
            return p.id
    return "custom"
