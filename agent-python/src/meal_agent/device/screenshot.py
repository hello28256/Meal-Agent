"""ScreenshotService - 截图 + 编码 + 预处理。

按 ADR 0004 §2:
- 截图: d.screenshot(format="raw") + PIL 解码(比 opencv 快 10-30%)
- 编码: base64.standard_b64encode
- 预处理: 缩放到短边 ≤ vlm_image_max_short_edge + JPEG q=screenshot_jpeg_quality

注意:VLM 上传前还会再做一次更激进的压缩(走 VLM 模块的 client),
本服务只做"通用传输"质量的预处理。
"""

from __future__ import annotations

import base64
import io

from loguru import logger
from PIL import Image

from meal_agent.config import settings
from meal_agent.device.session import DeviceSession, get_session


class ScreenshotService:
    """截图 + base64 编码 + 尺寸/JPEG 预处理。"""

    def __init__(self, session: DeviceSession | None = None) -> None:
        self._session = session or get_session()
        self._jpeg_quality: int = settings.screenshot_jpeg_quality
        self._max_short_edge: int = settings.vlm_image_max_short_edge

    @property
    def session(self) -> DeviceSession:
        return self._session

    def capture(self) -> Image.Image:
        """截取当前屏幕,返回 PIL.Image(原始分辨率)。"""
        self._session.connect()
        raw = self._session.device.screenshot(format="raw")
        # raw 是 JPEG 字节流(3.x 行为),用 PIL 解码
        if isinstance(raw, (bytes, bytearray)):
            img = Image.open(io.BytesIO(raw))
            img.load()
            return img
        if isinstance(raw, Image.Image):
            return raw
        raise TypeError(f"unexpected screenshot format: {type(raw)}")

    def capture_base64(
        self,
        *,
        max_short_edge: int | None = None,
        jpeg_quality: int | None = None,
    ) -> str:
        """截屏 -> 预处理 -> base64 字符串。

        Args:
            max_short_edge: 短边最大值,默认 vlm_image_max_short_edge。
            jpeg_quality: JPEG 压缩质量 1-100,默认 screenshot_jpeg_quality。
        """
        img = self.capture()
        processed = self.preprocess(img, max_short_edge=max_short_edge, jpeg_quality=jpeg_quality)
        return self.to_base64_jpeg(processed, quality=jpeg_quality)

    def preprocess(
        self,
        img: Image.Image,
        *,
        max_short_edge: int | None = None,
        jpeg_quality: int | None = None,
    ) -> Image.Image:
        """缩放 + 转 RGB(返回新 Image,不动原图)。"""
        max_short_edge = max_short_edge or self._max_short_edge
        w, h = img.size
        short_edge = min(w, h)
        if short_edge > max_short_edge:
            scale = max_short_edge / short_edge
            new_size = (int(w * scale), int(h * scale))
            img = img.resize(new_size, Image.LANCZOS)
        if img.mode != "RGB":
            img = img.convert("RGB")
        return img

    @staticmethod
    def to_base64_jpeg(img: Image.Image, *, quality: int | None = None) -> str:
        """PIL.Image -> JPEG bytes -> base64 string。"""
        q = quality if quality is not None else settings.screenshot_jpeg_quality
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=True)
        return base64.standard_b64encode(buf.getvalue()).decode("ascii")

    @staticmethod
    def from_base64(b64: str) -> Image.Image:
        """base64 string -> PIL.Image(调试/回放用)。"""
        raw = base64.b64decode(b64)
        img = Image.open(io.BytesIO(raw))
        img.load()
        return img

    def save(self, path: str, *, jpeg_quality: int | None = None) -> str:
        """截屏并保存到文件,返回写入路径。"""
        img = self.capture()
        processed = self.preprocess(img, jpeg_quality=jpeg_quality)
        q = jpeg_quality if jpeg_quality is not None else self._jpeg_quality
        if path.lower().endswith((".jpg", ".jpeg")):
            processed.save(path, format="JPEG", quality=q, optimize=True)
        else:
            processed.save(path, format="PNG")
        logger.debug("[screenshot] saved {} ({}x{})", path, *processed.size)
        return path
