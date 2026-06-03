"""Toast OCR 包装（按 ADR 0004 §3 Layer 2）。

设计:
- PaddleOCR 进程内单例 — 模型加载 2-3s,绝对不能每次重建。
- use_angle_cls=False — Toast 文字不会倒置,关掉方向分类提速 ~30%。
- lang='ch' — 中文 PP-OCRv3_mobile_slim(~10MB),CPU 200-400ms,F1 ~92%。
- 裁底部 25% — Toast 固定在屏幕底部,裁掉无关像素提速 ~3x。

按 ADR 0004 §3 PaddleOCR 选型理由:
- Tesseract 中文 F1 ~75% 不达标。
- EasyOCR 启动 5-8s + 内存 ~500MB,不适合 7x24 服务。
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import numpy as np
from loguru import logger
from PIL import Image

if TYPE_CHECKING:
    from paddleocr import PaddleOCR  # type: ignore[import-not-found]

# Toast 裁剪比例:固定在屏幕底部 25% 区域(实际美团 Toast 高度 80-120dp,
# 1080p 屏幕下约 12-15% 高度,留 25% 兜底高分辨率机器)。
_TOAST_CROP_RATIO = 0.25


class OCREngine:
    """PaddleOCR 进程内单例 + Toast 裁剪。

    为什么不直接暴露 PaddleOCR 实例?
    - 单例 + 裁剪是固定用法,封一层避免上层重复样板。
    - 裁剪和识别绑定可减少调用方误用(比如传整张图导致慢且噪声大)。
    """

    _instance: OCREngine | None = None
    _lock = threading.Lock()

    def __new__(cls) -> OCREngine:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self._ocr: PaddleOCR | None = None
        self._init_lock = threading.Lock()
        self._initialized = True

    @property
    def engine(self) -> PaddleOCR:
        """惰性加载 PaddleOCR,首次调用时初始化。"""
        if self._ocr is None:
            with self._init_lock:
                if self._ocr is None:
                    logger.info("[OCR] PaddleOCR 首次加载(use_angle_cls=False, lang=ch)")
                    # 延迟导入,避免 import 阶段就拉 ~50MB native 依赖
                    from paddleocr import PaddleOCR  # type: ignore[import-not-found]

                    self._ocr = PaddleOCR(
                        use_angle_cls=False,
                        lang="ch",
                        show_log=False,
                    )
        return self._ocr

    def crop_toast(self, image: Image.Image) -> Image.Image:
        """裁剪屏幕底部 25% 区域 — Toast 出现带位置。

        Args:
            image: 完整屏幕截图(PIL.Image)。

        Returns:
            裁剪后的子图(独立 Image,不动原图)。
        """
        w, h = image.size
        crop_h = int(h * _TOAST_CROP_RATIO)
        top = max(0, h - crop_h)
        return image.crop((0, top, w, h))

    def recognize(self, image: Image.Image) -> list[tuple[str, float]]:
        """识别图片中的文字,返回 [(text, confidence), ...] 列表。

        Args:
            image: PIL.Image(完整截图或 Toast 裁剪后图都可)。

        Returns:
            识别结果列表,每项 (文本, 置信度 0-1)。空列表表示无可识别文字。
        """
        # PIL → numpy array: PaddleOCR 接受 ndarray(BGR 或 RGB)。
        # 内部 PaddleOCR 会自己做颜色空间转换,RGB 直传即可。
        arr = np.array(image.convert("RGB"))
        # cls=False 配合 use_angle_cls=False,再省一次方向分类开销。
        result = self.engine.ocr(arr, cls=False)
        if not result:
            return []
        # result 形状: [ [ [ [box], (text, conf) ], ... ] ]
        # 顶层是 list(支持多页),我们只传单张图,取第一项。
        page = result[0] if isinstance(result[0], list) else result
        out: list[tuple[str, float]] = []
        for line in page:
            if not line:
                continue
            # line 末尾是 (text, confidence) 元组
            payload = line[-1] if isinstance(line[-1], tuple) else None
            if payload is None:
                continue
            text, conf = payload
            out.append((str(text), float(conf)))
        return out

    def recognize_toast(self, image: Image.Image) -> list[tuple[str, float]]:
        """一步到位: 裁 Toast 区域 + 识别。observer 检测层专用入口。"""
        return self.recognize(self.crop_toast(image))


def get_ocr() -> OCREngine:
    """获取 OCREngine 单例。"""
    return OCREngine()


__all__ = ["OCREngine", "get_ocr"]
