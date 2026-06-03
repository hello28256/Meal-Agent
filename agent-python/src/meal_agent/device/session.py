"""DeviceSession - 模拟器连接的进程级单例。

职责:
- 启动时建立 uiautomator2 连接
- 维护可注入的 device 句柄（便于测试时 mock）
- 暴露 health_check() 心跳（检测 adb 链路 + uiautomator 服务）
- 暴露 reconnect() 重连（被 safe_action 触发时使用）

按 ADR 0004 §2:u2.connect("127.0.0.1:5555") 显式 IP:PORT。
"""

from __future__ import annotations

import threading
import time
from typing import Protocol

import uiautomator2 as u2
from loguru import logger

from meal_agent.config import settings


class DeviceLike(Protocol):
    """设备句柄的鸭子类型（uiautomator2.Device 的子集）。"""

    def screenshot(self, filename: str | None = None, format: str = "pillow"): ...
    def click(self, x: float | int, y: float | int) -> None: ...
    def swipe(self, fx, fy, tx, ty, duration: float | None = None, steps: int | None = None) -> None: ...
    def press(self, key: int | str, meta=None) -> None: ...
    def send_keys(self, text: str, clear: bool = False) -> None: ...
    def xpath(self, xpath: str): ...
    def settings(self): ...
    @property
    def info(self) -> dict: ...
    def dump_hierarchy(self, compressed: bool = False, pretty: bool = False, max_depth: int = 50) -> str: ...


class DeviceSession:
    """uiautomator2 设备连接的单例管理器。

    线程安全：使用 RLock 保护初始化过程。
    异步无关：本身是同步对象；上层 async 路径通过 to_thread 调用。
    """

    _instance: DeviceSession | None = None
    _lock = threading.Lock()

    def __new__(cls) -> DeviceSession:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self._d: DeviceLike | None = None
        self._serial: str = settings.adb_serial
        self._wait_timeout: float = settings.adb_wait_timeout
        self._connect_lock = threading.RLock()
        self._initialized = True

    @property
    def device(self) -> DeviceLike:
        if self._d is None:
            raise RuntimeError("DeviceSession 未连接，请先调用 connect()")
        return self._d

    @property
    def serial(self) -> str:
        return self._serial

    def connect(self) -> DeviceLike:
        """建立 uiautomator2 连接，并配置 operation_delay 拟人化基线。

        Idempotent：重复调用只会重新解析一次。
        """
        with self._connect_lock:
            if self._d is not None:
                return self._d
            logger.info("[DeviceSession] 连接 adb serial={}", self._serial)
            d = u2.connect(self._serial)
            self._apply_humanize_baseline(d)
            self._d = d
            return d

    def reconnect(self) -> DeviceLike:
        """丢弃旧句柄，重新连接。用于 SessionBrokenError 后的恢复。"""
        with self._connect_lock:
            logger.warning("[DeviceSession] 重新连接 serial={}", self._serial)
            self._d = None
            return self.connect()

    def is_alive(self) -> bool:
        """心跳检查：返回 adb 链路是否可达 + uiautomator 服务在跑。"""
        if self._d is None:
            return False
        try:
            info = self._d.info
            return bool(info and "displayWidth" in info and "displaySize" in info)
        except Exception as e:  # noqa: BLE001 - heartbeat 必须宽松捕获
            logger.debug("[DeviceSession] heartbeat fail: {}", e)
            return False

    def health_check(self) -> dict:
        """详细健康状态（供 /health 端点或 watcher 调用）。"""
        alive = self.is_alive()
        return {
            "connected": self._d is not None,
            "alive": alive,
            "serial": self._serial,
            "wait_timeout": self._wait_timeout,
            "checked_at": time.time(),
        }

    def _apply_humanize_baseline(self, d: DeviceLike) -> None:
        """按 ADR 0004 §2 配置 operation_delay 拟人化基线。

        operation_delay_methods 覆盖 click/swipe/drag/press/send_keys 五个方法。
        """
        try:
            d.settings["operation_delay"] = (0.3, 0.5)
            d.settings["operation_delay_methods"] = ["click", "swipe", "drag", "press", "send_keys"]
            d.settings["wait_timeout"] = self._wait_timeout
            logger.info("[DeviceSession] 拟人化基线已应用: operation_delay=(0.3, 0.5)")
        except Exception as e:  # noqa: BLE001 - 设置失败不应阻断连接
            logger.warning("[DeviceSession] 拟人化基线配置失败: {}", e)


def get_session() -> DeviceSession:
    """获取单例。"""
    return DeviceSession()
