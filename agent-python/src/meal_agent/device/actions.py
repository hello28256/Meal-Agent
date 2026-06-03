"""ActionExecutor - 拟人化设备动作封装。

按 ADR 0004 §2:
- 元素定位优先级: d.xpath() > d(description=...) > d(text=...)
- 拟人化基线: uiautomator2 settings 内的 operation_delay (0.3, 0.5)
- 外层拟人化: 调用 humanize.delay() + 坐标抖动
- safe_action context manager 捕获异常（uiautomator2 3.x 移除了 JsonRpcError,
  故自己实现一个)

设计要点:
- 每个动作前先 humanize_delay()（外层节拍器）
- click/swipe 输入坐标前先 jitter（避免机器特征）
- safe_action 内触发 SessionBrokenError 自动 reconnect
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from contextlib import contextmanager

from loguru import logger
from uiautomator2.exceptions import (
    AdbShellError,
    HierarchyEmptyError,
    SessionBrokenError,
    UiObjectNotFoundError,
    XPathElementNotFoundError,
)

from meal_agent.device.session import DeviceSession, get_session
from meal_agent.humanize.delay import gaussian_delay_ms
from meal_agent.humanize.jitter import jitter_coordinate, jittered_swipe

# 异常白名单：safe_action 捕获后触发 reconnect/重试
_RECOVERABLE_EXCEPTIONS: tuple[type[Exception], ...] = (
    SessionBrokenError,
    AdbShellError,
    HierarchyEmptyError,
)


class ActionError(Exception):
    """动作执行失败（非可恢复）。"""


@contextmanager
def safe_action(session: DeviceSession | None = None) -> Iterator[DeviceSession]:
    """safe_action context manager。

    - 进入时确保 session 已连接
    - 退出时捕获 SessionBrokenError/AdbShellError，触发 reconnect
    - 其他异常透传，由上层 watcher 决策

    uiautomator2 3.x 移除了 JsonRpcError，不需要再捕获它。
    """
    sess = session or get_session()
    if sess._d is None:  # type: ignore[attr-defined]
        sess.connect()
    try:
        yield sess
    except (SessionBrokenError, AdbShellError) as e:
        logger.warning("[safe_action] 会话断开,触发 reconnect: {}", e)
        sess.reconnect()
        raise


class ActionExecutor:
    """拟人化动作执行器。

    所有方法都是同步的；上层 async 路径请用 asyncio.to_thread() 包装。
    """

    def __init__(self, session: DeviceSession | None = None) -> None:
        self._session = session or get_session()

    @property
    def session(self) -> DeviceSession:
        return self._session

    @staticmethod
    def _humanize_delay() -> None:
        """外层节拍器:按 config 范围做高斯分布延迟(同步版)。

        仅在无运行中事件循环的同步上下文里使用;async 路径请走 humanize_delay_async。
        """
        try:
            asyncio.get_running_loop()
            # 已在 async 上下文中:让调用方自己 await humanize_delay_async
            return
        except RuntimeError:
            time.sleep(gaussian_delay_ms())

    @staticmethod
    async def humanize_delay_async() -> None:
        """async 版本的拟人化延迟。"""
        secs = gaussian_delay_ms()
        await asyncio.sleep(secs)

    def click(self, x: int, y: int, *, jitter: bool = True) -> None:
        """点击坐标。jitter=True 时应用 ±5px 抖动。"""
        self._session.connect()  # ensure connected
        if jitter:
            x, y = jitter_coordinate(x, y)
        with safe_action(self._session):
            logger.debug("[click] ({}, {})", x, y)
            self._session.device.click(x, y)

    def swipe(
        self,
        fx: int,
        fy: int,
        tx: int,
        ty: int,
        *,
        duration: float | None = None,
        steps: int = 20,
        jittered: bool = True,
    ) -> None:
        """滑动。jittered=True 时使用带扰动的轨迹。"""
        self._session.connect()
        with safe_action(self._session):
            if jittered:
                trajectory = jittered_swipe((fx, fy), (tx, ty), steps=steps)
                # uiautomator2 不直接接 trajectory;通过 swipe_points 落点
                # 若不可用则回退到带抖动的两点 swipe
                try:
                    self._session.device.swipe_points(trajectory, duration)
                except (AttributeError, TypeError):
                    sx, sy = trajectory[0]
                    ex, ey = trajectory[-1]
                    self._session.device.swipe(sx, sy, ex, ey, duration=duration, steps=steps)
            else:
                self._session.device.swipe(fx, fy, tx, ty, duration=duration, steps=steps)

    def input(self, text: str, *, clear: bool = False) -> None:
        """输入文本。建议先点击输入框获得焦点,再调用本方法。"""
        self._session.connect()
        with safe_action(self._session):
            logger.debug("[input] len={} clear={}", len(text), clear)
            self._session.device.send_keys(text, clear=clear)

    def input_via_xpath(self, xpath_selector: str, text: str, *, timeout: float | None = None) -> None:
        """直接对 xpath 元素 set_text,适用于输入框。"""
        self._session.connect()
        timeout = timeout or self._session._wait_timeout  # type: ignore[attr-defined]
        with safe_action(self._session):
            el = self._session.device.xpath(xpath_selector)
            if not el.wait(timeout=timeout):
                raise UiObjectNotFoundError(xpath_selector, timeout)
            el.set_text(text)

    def back(self) -> None:
        """按返回键。"""
        self._session.connect()
        with safe_action(self._session):
            logger.debug("[back]")
            self._session.device.press("back")

    def home(self) -> None:
        """按 Home 键。"""
        self._session.connect()
        with safe_action(self._session):
            self._session.device.press("home")

    def wait(self, seconds: float) -> None:
        """同步等待(秒)。拟人化场景用 humanize_delay_async 替代。"""
        import time as _time

        _time.sleep(max(0.0, seconds))

    async def wait_async(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    def find_by_xpath(self, xpath: str, *, timeout: float | None = None):
        """xpath 定位 - 优先级最高。"""
        self._session.connect()
        timeout = timeout or self._session._wait_timeout  # type: ignore[attr-defined]
        el = self._session.device.xpath(xpath)
        if not el.wait(timeout=timeout):
            raise XPathElementNotFoundError(xpath, timeout)
        return el

    def find_by_description(self, description: str, *, timeout: float | None = None):
        """content-desc 定位 - 优先级第二。"""
        self._session.connect()
        timeout = timeout or self._session._wait_timeout  # type: ignore[attr-defined]
        ui = self._session.device(description=description)
        if not ui.wait(timeout=timeout):
            raise UiObjectNotFoundError({"description": description}, timeout)
        return ui

    def find_by_text(self, text: str, *, timeout: float | None = None):
        """text 定位 - 优先级最低(易受 i18n/动态文案影响)。"""
        self._session.connect()
        timeout = timeout or self._session._wait_timeout  # type: ignore[attr-defined]
        ui = self._session.device(text=text)
        if not ui.wait(timeout=timeout):
            raise UiObjectNotFoundError({"text": text}, timeout)
        return ui
