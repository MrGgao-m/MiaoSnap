import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if sys.platform != "win32":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def app():
    from PySide6.QtGui import QFont, QFontDatabase
    from PySide6.QtWidgets import QApplication
    application = QApplication.instance() or QApplication([])
    path = os.environ.get("MIAOSNAP_TEST_FONT")
    if path:
        fid = QFontDatabase.addApplicationFont(path)
        application.setFont(QFont(QFontDatabase.applicationFontFamilies(fid)[0]))
    yield application
    application.clipboard().clear()


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    monkeypatch.setenv("MIAOSNAP_HOME", str(tmp_path / "home"))
