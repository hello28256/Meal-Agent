"""Integration test fixtures — 完整 mock device/session/redis.

与 tests/conftest.py 的关系:
- 共用: mock_screenshot / screenshot_bytes / reset_ocr_singleton / _seed_random
  (autouse,pytest 自动从父级 conftest 加载)
- 新增: make_mock_device / make_mock_session / reset_device_session_singleton
  (集成测试专用,行为更细)
"""

from __future__ import annotations

import io
import os
from collections.abc import Iterator
from unittest.mock import MagicMock

import pytest
from PIL import Image

# 防止 meal_agent.vlm.VLMClient.__init__ 调到真 API 域。放在最顶部,确保任何
# `from meal_agent...` 之前 env var 已经就位。
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-test-mock-key-for-integration-tests")


def _jpeg_bytes(color: tuple[int, int, int] = (255, 255, 255), size: tuple[int, int] = (100, 100)) -> bytes:
    """构造一个 PIL 可解码的 JPEG 字节流(供 mock screenshot 用)。"""
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


@pytest.fixture
def blank_screenshot() -> bytes:
    """默认 mock 截图 — 100x100 白色 JPEG,各 step 的 _capture_screenshot 都能用。"""
    return _jpeg_bytes()


@pytest.fixture
def reset_device_session_singleton() -> Iterator[None]:
    """DeviceSession 是单例,测试间重置避免状态污染(observer/ocr 已有同名 fixture)。"""
    from meal_agent.device import session as session_mod

    saved = session_mod.DeviceSession._instance
    session_mod.DeviceSession._instance = None
    try:
        yield
    finally:
        session_mod.DeviceSession._instance = saved


@pytest.fixture
def make_mock_device():
    """工厂:返回一个完整 mock 的 uiautomator2 Device。

    默认行为:
    - screenshot(format="raw") 返回 100x100 白色 JPEG(可被 PIL 解码)
    - dump_hierarchy() 返回 "<hierarchy/>"(不含任何 text 节点)
    - xpath().exists / text().exists 都返回 False(强制 VLM 兜底)
    - click / send_keys / swipe / swipe_points / app_start 都是 MagicMock
      (测试可用 assert_called_with 验证调用)

    Returns:
        Callable: ``_make(screenshot_bytes=..., dump_hierarchy_xml=...)``
    """

    def _make(
        *,
        screenshot_bytes: bytes | None = None,
        dump_hierarchy_xml: str = "<hierarchy/>",
    ) -> MagicMock:
        device = MagicMock(name="u2.Device")
        device.screenshot.return_value = screenshot_bytes or _jpeg_bytes()
        device.dump_hierarchy.return_value = dump_hierarchy_xml
        device.info = {"displayWidth": 1080, "displayHeight": 1920}
        device.app_start = MagicMock()
        device.click = MagicMock()
        device.send_keys = MagicMock()
        device.swipe = MagicMock()
        device.swipe_points = MagicMock()

        # RuleEngine 探测默认都不命中 — 让 VLM 路径成为主路径。
        xpath_sel = MagicMock()
        xpath_sel.exists = False
        xpath_sel.all.return_value = []
        device.xpath.return_value = xpath_sel
        text_ui = MagicMock()
        text_ui.exists = False
        text_ui.info = {}
        device.text = MagicMock(return_value=text_ui)
        return device

    return _make


@pytest.fixture
def make_mock_session(make_mock_device):
    """工厂:返回一个 mock DeviceSession,内部包好 mock device。

    状态机的 run_task(task, device, observer) 第二个参数就是 DeviceSession;
    session.device.click / send_keys / app_start 等都被代理到内部 mock。
    """

    def _make(
        *,
        screenshot_bytes: bytes | None = None,
        dump_hierarchy_xml: str = "<hierarchy/>",
    ) -> MagicMock:
        device = make_mock_device(
            screenshot_bytes=screenshot_bytes,
            dump_hierarchy_xml=dump_hierarchy_xml,
        )
        session = MagicMock(name="DeviceSession")
        session.device = device
        session.connect.return_value = None
        return session

    return _make
