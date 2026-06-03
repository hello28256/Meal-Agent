"""ADB 设备操控层（按 ADR 0004 §2）。

子模块:
- session: DeviceSession（连接/重连/心跳）
- actions: ActionExecutor（click/swipe/input/back/wait，拟人化集成）
- screenshot: ScreenshotService（PIL + base64 + 预处理）
- watchers: WatcherService（内置 ANR/更新弹窗 + 自定义 hooks）
"""

from meal_agent.device.actions import ActionExecutor
from meal_agent.device.screenshot import ScreenshotService
from meal_agent.device.session import DeviceSession
from meal_agent.device.watchers import WatcherService

__all__ = [
    "ActionExecutor",
    "DeviceSession",
    "ScreenshotService",
    "WatcherService",
]
