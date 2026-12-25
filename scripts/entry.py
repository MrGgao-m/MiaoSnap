"""打包和开机自启的入口，从任何目录启动都能找到程序。"""
import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from miaosnap.app import main  # noqa: E402

sys.exit(main())
