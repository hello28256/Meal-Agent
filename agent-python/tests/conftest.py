"""公共测试 fixture。

设计原则:
- 全部用本地 mock,不连真机、不发真实网络请求、不依赖 docker。
- mock_screenshot: 用 PIL 构造 100x100 纯色图,提供多种基础图变体。
- mock_device: 用 MagicMock 模拟 u2.Device,支持 xpath/text 探测 API。
- reset_ocr_singleton: observer/ocr.py 是单例,测试间需要重置避免状态污染。
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from PIL import Image


@pytest.fixture
def mock_screenshot() -> Image.Image:
    """100x100 纯红色图 - 默认 mock 截图。"""
    return Image.new("RGB", (100, 100), color=(255, 0, 0))


@pytest.fixture
def mock_screenshot_blue() -> Image.Image:
    """100x100 纯蓝色图 - 与 red 形成 phash 差异。"""
    return Image.new("RGB", (100, 100), color=(0, 0, 255))


@pytest.fixture
def mock_screenshot_white() -> Image.Image:
    """100x100 纯白图 - 用于 to_bytes / 测缩放等。"""
    return Image.new("RGB", (100, 100), color=(255, 255, 255))


@pytest.fixture
def screenshot_bytes() -> bytes:
    """100x100 红色图序列化为 JPEG 字节流(给 VLM 兜底用)。"""
    img = Image.new("RGB", (100, 100), color=(255, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


@pytest.fixture
def mock_device() -> MagicMock:
    """模拟 u2.Device - 支持 xpath()/text() 调用链。

    默认行为:
    - device.xpath("...").exists -> True
    - device.xpath("...").all() -> [node with attrib[bounds/text]]
    - device(text="...").exists -> True
    - device(text="...").info -> {bounds: {left, top, right, bottom}}
    """
    device = MagicMock(name="u2.Device")

    # xpath 返回对象
    xpath_selector = MagicMock(name="xpath_selector")
    xpath_selector.exists = True
    node = MagicMock(name="ui_node")
    node.attrib = {"bounds": "[10,20][110,120]", "text": "搜索"}
    xpath_selector.all.return_value = [node]
    device.xpath.return_value = xpath_selector

    # text 返回对象
    text_ui = MagicMock(name="text_ui")
    text_ui.exists = True
    text_ui.info = {
        "bounds": {"left": 10, "top": 20, "right": 110, "bottom": 120},
        "text": "搜索",
    }
    text_call = MagicMock(return_value=text_ui)
    device.text = text_call  # device(text="...") -> text_ui

    return device


@pytest.fixture
def mock_session(mock_device: MagicMock) -> MagicMock:
    """模拟 DeviceSession - 包装 device,提供 connect() 钩子。"""
    session = MagicMock(name="DeviceSession")
    session.device = mock_device
    session.connect.return_value = None
    return session


@pytest.fixture
def reset_ocr_singleton() -> Iterator[None]:
    """OCREngine 是单例,重置 _instance 防止测试间状态污染。"""
    from meal_agent.observer import ocr

    saved = ocr.OCREngine._instance
    ocr.OCREngine._instance = None
    try:
        yield
    finally:
        ocr.OCREngine._instance = saved


@pytest.fixture(autouse=True)
def _seed_random() -> None:
    """固定随机种子,保证 jitter/mistake/delay 测试可重放。"""
    import random

    random.seed(42)
