import pytest
from PySide6.QtGui import QColor, QImage

from miaosnap.logo import SIZES, app_icon, pixmap, write_ico

pytestmark = pytest.mark.usefixtures("app")


def test_ico_holds_every_size(tmp_path):
    image_module = pytest.importorskip("PIL.Image")
    write_ico(tmp_path / "a.ico")
    with image_module.open(tmp_path / "a.ico") as ico:
        assert ico.info["sizes"] == {(n, n) for n in SIZES}
        ico.size = (256, 256)
        ico.load()
        assert ico.getpixel((0, 0))[3] == 0


@pytest.mark.parametrize("size", SIZES)
def test_clear_at_every_size(size):
    img = pixmap(size).toImage().convertToFormat(QImage.Format.Format_ARGB32)
    white = sum(img.pixelColor(x, y).lightness() > 215 and img.pixelColor(x, y).alpha() > 200
                for x in range(size) for y in range(size))
    assert 0.08 < white / size**2 < 0.4 and img.pixelColor(size // 2, size // 5 * 4 if size > 32 else size - 2).alpha() > 200
    assert app_icon().actualSize(img.size()).width() == size
