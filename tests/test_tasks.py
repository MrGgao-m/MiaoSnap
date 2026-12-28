"""安装脚本：旧版 pip 不认识断点续传参数，要先更新。"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "tasks.py"


def load():
    spec = importlib.util.spec_from_file_location("tasks_script", SCRIPT)
    tasks = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tasks)
    return tasks


@pytest.mark.parametrize("version, update", [("23.0.1", True), ("24.0", True), ("25.0.1", True),
                                             ("25.1", False), ("25.1.1", False), ("26.3.1", False), ("", True)])
def test_old_pip_is_updated(monkeypatch, version, update):
    tasks = load()
    calls = []
    out = f"pip {version} from C:\\x\\pip (python 3.12)" if version else ""
    monkeypatch.setattr(tasks.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out))
    monkeypatch.setattr(tasks, "pip_install", lambda *a: calls.append(a))
    monkeypatch.setattr(tasks, "say", lambda text: None)
    tasks.new_pip()
    assert bool(calls) == update


def test_unused_libraries_are_dropped(tmp_path, monkeypatch):
    tasks = load()
    monkeypatch.setattr(tasks, "say", lambda text: None)
    names = ["ctranslate2/cudnn64_9.dll", "ctranslate2/ctranslate2.dll", "ctranslate2/libiomp5md.dll",
             "cv2/opencv_videoio_ffmpeg510_64.dll", "cv2/cv2.pyd", "av.libs/avcodec-63.dll"]
    for n in names:
        p = tmp_path / "_internal" / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"")
    tasks.drop_unused(tmp_path)
    left = {p.relative_to(tmp_path / "_internal").as_posix() for p in tmp_path.rglob("*") if p.is_file()}
    assert left == set(names) - {names[0], names[3]}
