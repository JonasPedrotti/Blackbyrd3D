"""The .wyrm file icon sits on the same dark tile as the .byrd one, rather
than floating on a transparent background."""

from PySide6.QtGui import QColor

from blackbyrd3d.ui.brand import icon_pixmap, tile_pixmap


def test_the_tile_is_the_app_icons_own(_qapp):
    for px in (16, 32, 256):
        tile = tile_pixmap(px).toImage()
        app = icon_pixmap(px).toImage()
        corner = (px // 8, px - 1 - px // 8)
        for x in corner:
            for y in corner:
                assert tile.pixelColor(x, y).alpha() == 255
        assert QColor(tile.pixelColor(0, 0)).alpha() == \
            QColor(app.pixelColor(0, 0)).alpha()
