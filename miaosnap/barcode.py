"""二维码和商品条码识别，本机完成。"""
from __future__ import annotations

import cv2
import numpy as np

from .config import timed


def _decode_qr(gray: np.ndarray) -> list[tuple[str, np.ndarray]]:
    for make in (cv2.QRCodeDetector, cv2.QRCodeDetectorAruco):
        found, texts, points, _ = make().detectAndDecodeMulti(gray)
        hits = [(t, p) for t, p in zip(texts, points) if t] if found else []
        if hits:
            return hits
    return []


def _decode_bar(gray: np.ndarray) -> list[tuple[str, np.ndarray]]:
    if not hasattr(cv2, "barcode"):
        return []
    found, texts, points, _ = cv2.barcode.BarcodeDetector().detectAndDecodeMulti(gray)
    return [(t, p) for t, p in zip(texts, points) if t] if found else []


def decode(bgr: np.ndarray) -> list[str]:
    """返回识别到的内容，从上到下、从左到右，去掉重复。"""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.copyMakeBorder(gray, 24, 24, 24, 24, cv2.BORDER_REPLICATE)  # 框得太紧时补出空白边
    with timed(f"二维码识别 {bgr.shape[1]}x{bgr.shape[0]}"):
        hits: list[tuple[str, np.ndarray]] = []
        for scale in (1, 2, 0.5):
            if scale > 1 and max(gray.shape) > 1500 or scale < 1 and min(gray.shape) < 300:
                continue
            image = gray if scale == 1 else cv2.resize(gray, None, fx=scale, fy=scale,
                                                       interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
            for candidate in (image, 255 - image):  # 后者对应深色背景上的浅色码
                hits = _decode_qr(candidate) + _decode_bar(candidate)
                if hits:
                    break
            if hits:
                break
    hits.sort(key=lambda h: (round(float(h[1][..., 1].min()) / 40), float(h[1][..., 0].min())))
    return list(dict.fromkeys(t for t, _ in hits))
