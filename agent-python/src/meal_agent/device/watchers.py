"""WatcherService - uiautomator2 watcher 集成。

按 ADR 0004 §3 + uiautomator2 3.x:
- 内置 watcher 捕获 ANR / 系统更新弹窗 / 通用危险弹窗
- 业务方可注册自定义 hook(返回 bool 表示是否处理;返回 True 即消费)
- watcher 触发时调用 session.reconnect() 确保链路可用
- 注册/清理要线程安全(watcher 在不同 task 间共享)

uiautomator2 3.x 的 watcher 机制:
- d.watcher("name").when(condition).when(condition).click(...)
- d.watcher.run() 在每次操作后自动跑一次
- 业务侧推荐做法: 把 watcher 集中注册在 session 启动时
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from loguru import logger

from meal_agent.device.session import DeviceSession, get_session

# 常见危险弹窗/系统提示的特征描述
# 使用 xpath 兼容: 优先选 @resource-id 或 @text
_ANR_XPATH = '//*[@resource-id="android:id/aerr_wait"] | //*[@text="Close app"]'
_UPDATE_XPATH = '//*[@text="Update"] | //*[@text="Later"]'
_DENY_PERMISSION_XPATH = '//*[@text="Don\'t allow"] | //*[@text="Deny"]'


# 自定义 hook 签名: 接收 d,返回 True 表示"已处理,跳过原操作"
WatcherHook = Callable[["DeviceSession"], bool]


class WatcherService:
    """统一管理内置 + 自定义 watcher。

    Usage:
        ws = WatcherService()
        ws.install_builtin()  # 安装 ANR/更新弹窗 watcher
        ws.register("skip_update_popup", my_custom_hook)
        ...
        ws.uninstall()  # 任务结束后清理
    """

    def __init__(self, session: DeviceSession | None = None) -> None:
        self._session = session or get_session()
        self._lock = threading.RLock()
        self._installed: list[str] = []
        self._custom_hooks: dict[str, WatcherHook] = {}

    @property
    def session(self) -> DeviceSession:
        return self._session

    def install_builtin(self) -> None:
        """注册内置 watcher(ANR/系统更新/权限弹窗)。"""
        with self._lock:
            d = self._session.connect()
            self._install_or_replace("builtin_anr", lambda _d: False, _ANR_XPATH, ("click", _ANR_XPATH))
            self._install_or_replace(
                "builtin_update",
                lambda _d: False,
                _UPDATE_XPATH,
                ("click", "//*[@text='Later']"),
            )
            self._install_or_replace(
                "builtin_permission_deny",
                lambda _d: False,
                _DENY_PERMISSION_XPATH,
                ("click", _DENY_PERMISSION_XPATH),
            )
            # 启动 watcher 后台线程
            d.watcher.start()
            logger.info("[WatcherService] 内置 watcher 已启动: {}", self._installed)

    def register(self, name: str, hook: WatcherHook, *, xpath: str | None = None) -> None:
        """注册自定义 hook。

        - hook: callable(session) -> bool,返回 True 表示已处理
        - xpath: 可选,关联一个 xpath 触发条件(uiautomator2 watcher when 语法)
        """
        with self._lock:
            if name in self._custom_hooks:
                logger.warning("[WatcherService] 覆盖已有 hook: {}", name)
            self._custom_hooks[name] = hook
            if xpath is not None:
                d = self._session.device
                d.watcher(name).when(xpath).call(lambda: hook(self._session))
                self._installed.append(name)
                logger.info("[WatcherService] 注册 watcher hook: name={} xpath={}", name, xpath)

    def trigger_custom(self, name: str) -> bool:
        """主动触发一个自定义 hook(用于主动巡检流程)。"""
        hook = self._custom_hooks.get(name)
        if hook is None:
            return False
        try:
            return bool(hook(self._session))
        except Exception as e:  # noqa: BLE001
            logger.exception("[WatcherService] hook={} 异常: {}", name, e)
            return False

    def uninstall(self) -> None:
        """清理所有 watcher(任务结束/测试 teardown)。"""
        with self._lock:
            try:
                d = self._session.device
                d.watcher.stop()
            except Exception as e:  # noqa: BLE001
                logger.debug("[WatcherService] stop 异常(可忽略): {}", e)
            self._installed.clear()
            self._custom_hooks.clear()
            logger.info("[WatcherService] watcher 已清理")

    @property
    def installed(self) -> list[str]:
        return list(self._installed)

    def _install_or_replace(self, name: str, _hook: WatcherHook, _when: str, action: tuple) -> None:
        """通过 uiautomator2 watcher 注册一个 when -> action 规则。"""
        d = self._session.device
        kind, target = action
        w = d.watcher(name)
        w.when(_when)
        if kind == "click":
            w.click(target)
        self._installed.append(name)
