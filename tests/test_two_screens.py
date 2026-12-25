import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform == "win32", reason="需要虚拟屏幕")
def test_pin_keeps_pixel_size_across_screens(tmp_path):
    config = tmp_path / "screens.json"
    common = {"logicalDpi": 96, "logicalBaseDpi": 96}
    config.write_text(json.dumps({"screens": [
        {"name": "A", "x": 0, "y": 0, "width": 1280, "height": 720, **common},
        {"name": "B", "x": 1280, "y": 0, "width": 1920, "height": 1080, **common}]}))
    here = Path(__file__).parent
    env = {**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={config}",
           "QT_SCREEN_SCALE_FACTORS": "A=1.5;B=1",  "PYTHONPATH": str(here.parent)}
    r = subprocess.run([sys.executable, str(here / "two_screens.py")], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr
