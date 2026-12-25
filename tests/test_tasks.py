"""安装脚本：旧版 pip 不认识断点续传参数，要先更新。"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "tasks.py"


@pytest.mark.parametrize("version, update", [("23.0.1", True), ("24.0", True), ("25.0.1", True),
                                             ("25.1", False), ("25.1.1", False), ("26.3.1", False), ("", True)])
def test_old_pip_is_updated(monkeypatch, version, update):
    spec = importlib.util.spec_from_file_location("tasks_script", SCRIPT)
    tasks = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tasks)
    calls = []
    out = f"pip {version} from C:\\x\\pip (python 3.12)" if version else ""
    monkeypatch.setattr(tasks.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out))
    monkeypatch.setattr(tasks, "pip_install", lambda *a: calls.append(a))
    monkeypatch.setattr(tasks, "say", lambda text: None)
    tasks.new_pip()
    assert bool(calls) == update
