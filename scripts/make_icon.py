"""生成打包用的程序图标。用法：python scripts/make_icon.py 输出.ico"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtGui import QGuiApplication  # noqa: E402

from miaosnap.logo import write_ico  # noqa: E402

app = QGuiApplication([])
write_ico(Path(sys.argv[1]))
