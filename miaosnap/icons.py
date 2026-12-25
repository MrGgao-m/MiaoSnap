"""工具栏图标：24x24 线条 SVG，按需要的颜色和像素比渲染。"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

SIZE = 20
SHAPES = {
    "rect": '<rect x="3.5" y="5" width="17" height="14" rx="1"/>',
    "ellipse": '<ellipse cx="12" cy="12" rx="9" ry="7"/>',
    "arrow": '<path d="M5 19L19 5M10 5h9v9"/>',
    "pen": '<path d="M4 20l1-4.5L16.5 4a2 2 0 0 1 3 0l.5.5a2 2 0 0 1 0 3L8.5 19zM14 6.5l3.5 3.5"/>',
    "text": '<path d="M5 7.5V5h14v2.5M12 5v14M9 19h6"/>',
    "mosaic": '<rect x="4" y="4" width="16" height="16"/><path fill="{c}" stroke="none" '
              'd="M4 4h5.3v5.3H4zM14.7 4H20v5.3h-5.3zM9.3 9.3h5.4v5.4H9.3z'
              'M4 14.7h5.3V20H4zM14.7 14.7H20V20h-5.3z"/>',
    "watermark": '<path d="M12 3.5c-3 3.5-6.5 7.5-6.5 11a6.5 6.5 0 0 0 13 0c0-3.5-3.5-7.5-6.5-11z'
                 'M8.8 14.8a3.3 3.3 0 0 0 3 3"/>',
    "keyboard": '<rect x="2.5" y="6" width="19" height="12" rx="2"/>'
                '<path d="M6.5 10h.01M10.2 10h.01M13.8 10h.01M17.5 10h.01M8 14h8"/>',
    "long": '<path d="M6 3.5h12M6 3.5v13M18 3.5v13M12 8v12M8.5 16.5L12 20l3.5-3.5"/>',
    "record": '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4" fill="{c}" stroke="none"/>',
    "play": '<path d="M7.5 5l11 7-11 7z" fill="{c}"/>',
    "pause": '<path d="M8.5 5.5v13M15.5 5.5v13" stroke-width="3"/>',
    "stop": '<rect x="6" y="6" width="12" height="12" rx="1.5" fill="{c}"/>',
    "restart": '<path d="M5 12a7 7 0 1 0 2.2-5.1M4.5 4v4h4"/>',
    "speaker": '<path d="M4 9.5v5h3.5L12 18.5V5.5L7.5 9.5zM15.5 9a4.2 4.2 0 0 1 0 6M18 6.5a8 8 0 0 1 0 11"/>',
    "mic": '<rect x="9" y="3.5" width="6" height="10.5" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/>',
    "mouse": '<rect x="6.5" y="3" width="11" height="18" rx="5.5"/><path d="M12 6.5v3.5"/>',
    "crop": '<path d="M7 3v14h14M3 7h14v14"/>',
    "number": '<circle cx="12" cy="12" r="8.5"/><path d="M10 9.5l2.3-1.7V16.3"/>',
    "marker": '<path d="M9 14.5l-3 3 1.5 1.5H11l1-1zM9 14.5L16.5 5l3.5 3-8 10M4 21.3h16"/>',
    "spotlight": '<path d="M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4"/><circle cx="12" cy="12" r="3.5" fill="{c}"/>',
    "light_rect": '<rect x="4" y="6" width="16" height="12" rx="2.5"/>',
    "light_ellipse": '<ellipse cx="12" cy="12" rx="8.5" ry="6"/>',
    "light_brush": '<path d="M5 16c3-6 5 2 8-4s3-5 6-5" stroke-width="5"/>',
    "redact": '<path d="M4 7h9M4 17h6"/><rect x="4" y="10" width="16" height="4" fill="{c}"/><path d="M17 3l.9 2.1L20 6l-2.1.9L17 9l-.9-2.1L14 6l2.1-.9z"/>',
    "light_free": '<path d="M6 8c2-4 6-1 8-2s6 0 5.5 4-3 3-4 5.5-6 3.5-8.5 1S4.5 11 6 8z"/>',
    "qr": '<path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h2.5v2.5H14zM17.5 17.5H20V20h-2.5z"/>',
    "table": '<path d="M4 5h16v14H4zM4 10h16M4 14.5h16M10 10v9M15 10v9"/>',
    "across": '<path d="M4 7v10M20 7v10M8 12h8M13 9l3 3-3 3"/>',
    "down": '<path d="M7 4h10M7 20h10M12 8v8M9 13l3 3 3-3"/>',
    "magnify": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L20.5 20.5M10.5 8v5M8 10.5h5"/>',
    "more": '<path d="M6 12h.01M12 12h.01M18 12h.01" stroke-width="3"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="1.5"/><path d="M8 11V8a4 4 0 018 0v3"/>',
    "layout": '<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="9" cy="6" r="2" fill="{c}"/><circle cx="15" cy="12" r="2" fill="{c}"/><circle cx="8" cy="18" r="2" fill="{c}"/>',
    "line": '<path d="M4 18l5-10 5 7 6-10"/><circle cx="4" cy="18" r="1.6" fill="{c}"/><circle cx="9" cy="8" r="1.6" fill="{c}"/><circle cx="14" cy="15" r="1.6" fill="{c}"/><circle cx="20" cy="5" r="1.6" fill="{c}"/>',
    "eraser": '<path d="M9.5 19.5L4 14a1.5 1.5 0 0 1 0-2l8-8a1.5 1.5 0 0 1 2 0l5.5 5.5a1.5 1.5 0 0 1 0 2l-8 8zM8.5 8l7 7M9.5 19.5H20"/>',
    "side": '<rect x="3.5" y="5" width="17" height="14" rx="1.5"/><path d="M13 5v14M15.8 9h2M15.8 12h2"/>',
    "cover": '<rect x="3.5" y="5" width="17" height="14" rx="1.5"/><path d="M7 10h10M7 14h6"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    "unlock": '<rect x="5" y="11" width="14" height="9" rx="1.5"/><path d="M8 11V8a4 4 0 0 1 7.6-1.7"/>',
    "thumb": '<path d="M10 4v6H4M14 20v-6h6M10 10L4 4M14 14l6 6"/>',
    "expand": '<path d="M4 10V4h6M20 14v6h-6M4 4l6 6M20 20l-6-6"/>',
    "join": '<rect x="4" y="3.5" width="16" height="7" rx="1"/><rect x="4" y="13.5" width="16" height="7" rx="1"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3A4 4 0 0 0 13 5.300l-1 1M14 10a4 4 0 0 0-5.700 0l-3 3A4 4 0 0 0 11 18.700l1-1"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.500V12l3 2"/>',
    "trash": '<path d="M4.500 6.500h15M9.500 6.500V4h5v2.500M6.500 6.500l.8 13.500h9.400l.8-13.500M10.200 10.500v5.500M13.800 10.500v5.500"/>',
    "gear": '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.500M12 18.500V21M3 12h2.500M18.500 12H21M5.600 5.600l1.800 1.800M16.600 16.600l1.800 1.800M5.600 18.400l1.800-1.800M16.600 7.400l1.800-1.800"/>',
    "exit": '<path d="M12 3.500v8M7 6.300a7.500 7.500 0 1 0 10 0"/>',
    "beauty": '<rect x="3.500" y="3.500" width="17" height="17" rx="4"/><rect x="7.500" y="7.500" width="9" height="9" rx="2" fill="{c}"/>',
    "done": '<path d="M4.5 12.5l5 5L19.5 7"/>',
    "undo": '<path d="M8 4L3.5 8.5L8 13M4 8.5h10.5a5.5 5.5 0 0 1 0 11H9"/>',
    "redo": '<path d="M16 4l4.5 4.5L16 13M20 8.5H9.5a5.5 5.5 0 0 0 0 11H15"/>',
    "translate": '<path d="M3 6h10M8 3.5V6M11 6c-1 4-4 7-7.5 8.5M5 6c1 3.5 3.5 6 6.5 7.5'
                 'M12 20.5l4.5-10.5L21 20.5M13.5 17h6"/>',
    "ocr": '<path d="M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4M8.5 9.5v-1.5h7v1.5M12 8v8M10.5 16h3"/>',
    "pin": '<path d="M9 3.5h6M10 3.5v6L6.5 13v2h11v-2L14 9.5v-6M12 15v6"/>',
    "save": '<path d="M12 3.5v11M7.5 10.5L12 15l4.5-4.5M4 16v4h16v-4"/>',
    "copy": '<rect x="8.5" y="8.5" width="12" height="12" rx="1.5"/>'
            '<path d="M5.5 15.5h-1a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
    "cancel": '<path d="M5.5 5.5l13 13M18.5 5.5l-13 13"/>',
}


def pixmap(name: str, color: str, dpr: float) -> QPixmap:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           f'stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
           f'{SHAPES[name].replace("{c}", color)}</svg>')
    pix = QPixmap(round(SIZE * dpr), round(SIZE * dpr))
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(pix.rect()))
    painter.end()
    pix.setDevicePixelRatio(dpr)
    return pix


def icon(name: str, dpr: float, color: str = "#333a45", checked: str = "#ffffff") -> QIcon:
    result = QIcon(pixmap(name, color, dpr))
    result.addPixmap(pixmap(name, checked, dpr), QIcon.Mode.Normal, QIcon.State.On)
    result.addPixmap(pixmap(name, checked, dpr), QIcon.Mode.Active, QIcon.State.On)
    return result
