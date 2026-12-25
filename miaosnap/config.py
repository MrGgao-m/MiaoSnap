"""配置读写和日志。日志只记数量和耗时，不记截图里的文字，避免敏感信息落盘。"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import providers

log = logging.getLogger("miaosnap")


def home_dir() -> Path:
    if os.environ.get("MIAOSNAP_HOME"):
        return Path(os.environ["MIAOSNAP_HOME"])
    base = os.environ.get("APPDATA") if sys.platform == "win32" else None
    return Path(base) / "MiaoSnap" if base else Path.home() / ".config" / "miaosnap"


def app_dir() -> Path:
    """打包后是 exe 所在目录，源码运行时是项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


@dataclass
class Config:
    hotkey_capture: str = "F1"
    hotkey_pin: str = "F3"
    hotkey_translate: str = "Ctrl+F1"
    hotkey_restore: str = "Shift+F3"  # 恢复最近关闭的贴图
    hotkey_delay: str = "Shift+F1"  # 延时截图
    hotkey_hide: str = "Ctrl+F3"  # 隐藏或显示全部贴图
    delay_seconds: int = 3
    auto_save: bool = False  # 复制和贴图时自动存一份
    quick_dir: str = ""  # 快速保存和自动保存的文件夹，空表示 图片/MiaoSnap
    engine: str = "offline"  # offline | llm
    target: str = "auto"  # auto | zh | en
    translate_view: str = "cover"  # cover 盖在原图上 | side 显示在旁边
    watermark_on: bool = False
    watermark_text: str = ""
    watermark_time: str = "datetime"  # datetime 日期和时间 | date 仅日期 | none 不带
    watermark_style: str = "tile"  # tile 斜向平铺 | corner 右下角
    watermark_opacity: int = 25  # 百分比
    record_fps: int = 24
    record_delay: int = 0  # 倒计时秒数
    record_system: bool = True
    record_mic: bool = False
    record_mouse: bool = True
    record_keys: bool = False  # 可能录到密码，默认关闭
    record_format: str = "mp4"
    record_quality: str = "high"
    redact_off: str = ""  # 自动打码时不遮的种类，逗号分隔
    redact_words: str = ""  # 自动打码时用户另外指定的内容
    toolbar_marks: str = ""  # 工具栏图标的顺序，带减号的收进“更多”
    toolbar_actions: str = ""
    tool_keys: str = ""  # 截图时选工具的单键快捷键，如 rect=1,arrow=3
    beauty: str = ""  # 美化选项
    sizes: str = ""  # 常用选区尺寸，如 800x600,1920x1080
    areas: list = field(default_factory=list)  # 固定区域，每项见 areas.Area
    web_blocks: bool = True  # 截图时识别网页里的区块
    models_dir: str = ""  # 空表示程序目录下的 models
    llm_provider: str = "ollama"  # 见 providers.py
    llm_base_url: str = providers.get("ollama").url
    llm_model: str = ""
    llm_api_key: str = ""
    llm_saved: dict = field(default_factory=dict)  # 其他服务商填过的内容：{服务商: {url, model, key}}
    llm_think: bool = False  # 翻译用不着思考，关掉快得多
    llm_prompt: str = ""  # 自定义的翻译提示词，空表示用默认的
    save_dir: str = ""

    @property
    def quick_path(self) -> Path:
        if self.quick_dir:
            return Path(self.quick_dir)
        from PySide6.QtCore import QStandardPaths
        return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)) / "MiaoSnap"

    @property
    def models_path(self) -> Path:
        return Path(self.models_dir) if self.models_dir else app_dir() / "models"

    @classmethod
    def load(cls) -> "Config":
        path = home_dir() / "config.json"
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text("utf-8"))
            defaults = asdict(cls())
            if "llm_provider" not in data:  # 旧设置只有地址
                data["llm_provider"] = providers.guess(data.get("llm_base_url") or "")
                data["llm_base_url"] = data.get("llm_base_url") or defaults["llm_base_url"]
            return cls(**{f.name: data[f.name] for f in fields(cls)
                          if isinstance(data.get(f.name), type(defaults[f.name]))})
        except (OSError, ValueError, AttributeError):
            log.exception("配置文件读取失败，使用默认配置")
            return cls()

    def save(self) -> None:
        path = home_dir() / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.touch(mode=0o600)
        tmp.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), "utf-8")
        os.replace(tmp, path)


def setup_logging() -> Path:
    path = home_dir() / "logs" / "miaosnap.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    return path


@contextmanager
def timed(name: str):
    start = time.perf_counter()
    try:
        yield
    except Exception:
        log.warning("%s 失败，耗时 %.0f ms", name, (time.perf_counter() - start) * 1000)
        raise
    log.info("%s 完成，耗时 %.0f ms", name, (time.perf_counter() - start) * 1000)
