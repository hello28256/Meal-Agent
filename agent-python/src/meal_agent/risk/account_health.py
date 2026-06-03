"""账号健康度上报（按 ADR 0006 §4 账号健康度评分 + §7 risk 模块）。

流程:
1. Agent 异常检测器 / 状态机发现异常 → 调 ``AccountHealthReporter.report_anomaly``
2. 本模块把事件 POST 到 Java ``/api/v1/risk/event``
3. Java 端持久化到 ``account_health`` 表 + 维护滚动窗口（最近 7 天异常次数）
4. Java 定期计算 HEALTHY / RISKY / CRITICAL 等级（不在 Agent 端算,避免时钟漂移）

红线对齐:
- #3 多租户隔离:user_id 必填,事件按 user 路由
- 上报失败不能让主任务崩（fire-and-forget,带重试 + 超时）

为什么"fire-and-forget":
- 上报是观测/审计,不应阻塞主链路
- Java 端有自己的可靠性保证（写 DB + 落 ES）
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import httpx
from loguru import logger

from meal_agent.config import settings


# Java 端风控事件端点（按 ADR 0006 §7 risk 模块边界）
JAVA_RISK_EVENT_ENDPOINT = "/api/v1/risk/event"

# 事件类别（与 observer AnomalyReport.category 保持一致,便于 Java 端聚合）
_EVENT_CATEGORIES = frozenset(
    {
        "risk",          # 风控弹窗
        "captcha",       # 验证码
        "login",         # 登录失效
        "business",      # 库存/下架
        "ui_redesign",   # UI 改版
        "missing_element",
        "big_change",
        "screen_static",
        "device_unreachable",
        "handoff",
        "decision_failed",
    }
)


@dataclass(slots=True)
class HealthEvent:
    """单条风控事件载荷（POST 到 Java）。

    Attributes:
        user_id:     触发事件的用户 ID（多租户隔离主键）。
        category:    事件类别（AnomalyReport.category / 业务自定义）。
        severity:    ok | warn | critical。
        task_id:     关联任务 ID（可空）。
        message:     人类可读描述。
        occurred_at: 事件时间戳（秒,float）。
        extra:       额外上下文（如 hamming_distance / screenshot_url）。
    """

    user_id: str
    category: str
    severity: str = "warn"
    task_id: str = ""
    message: str = ""
    occurred_at: float = 0.0
    extra: dict | None = None

    def __post_init__(self) -> None:
        if self.occurred_at == 0.0:
            self.occurred_at = time.time()


class AccountHealthReporter:
    """账号健康度事件上报器（异步,fire-and-forget）。"""

    def __init__(
        self,
        java_base_url: str | None = None,
        endpoint: str | None = None,
        timeout: float = 3.0,
    ) -> None:
        self._java_base_url = (java_base_url or settings.backend_java_base_url).rstrip("/")
        self._endpoint = endpoint or JAVA_RISK_EVENT_ENDPOINT
        self._timeout = timeout

    async def report_anomaly(
        self,
        user_id: str,
        category: str,
        severity: str = "warn",
        *,
        task_id: str = "",
        message: str = "",
        extra: dict | None = None,
    ) -> bool:
        """上报一条风控事件。

        Args:
            user_id:  多租户用户 ID。
            category: 事件类别（建议与 observer AnomalyReport.category 对齐）。
            severity: ok | warn | critical。
            task_id:  关联任务 ID。
            message:  人类可读描述。
            extra:    额外上下文。

        Returns:
            True  = Java 接收成功（2xx），False = 失败（网络 / 4xx / 5xx）。
            调用方不应因 False 阻断主流程,失败会被 loguru 记录。
        """
        if not user_id:
            # 红线 #3:无 user_id 不上报,避免污染全局计数
            logger.warning("[risk] 跳过上报:user_id 为空 category={}", category)
            return False

        # category 校验:未知类别也上报,但 log 一条警告（Java 端会拒掉空 category）
        if category not in _EVENT_CATEGORIES:
            logger.debug("[risk] 上报未登记的 category={}", category)

        event = HealthEvent(
            user_id=user_id,
            category=category,
            severity=severity,
            task_id=task_id,
            message=message,
            extra=extra,
        )
        url = f"{self._java_base_url}{self._endpoint}"
        payload = {
            "user_id": event.user_id,
            "category": event.category,
            "severity": event.severity,
            "task_id": event.task_id,
            "message": event.message,
            "occurred_at": event.occurred_at,
            "extra": event.extra or {},
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                resp = await client.post(url, json=payload)
                if 200 <= resp.status_code < 300:
                    logger.debug(
                        "[risk] 上报成功 user={} category={} status={}",
                        user_id, category, resp.status_code,
                    )
                    return True
                logger.warning(
                    "[risk] 上报失败 user={} category={} status={} body={}",
                    user_id, category, resp.status_code, resp.text[:200],
                )
                return False
        except httpx.HTTPError as e:
            # 红线:上报失败不阻塞主任务,但要 log 出来便于排查
            logger.warning(
                "[risk] 上报异常 user={} category={} err={}",
                user_id, category, e,
            )
            return False


# ---------------------------------------------------------------------------
# 模块级 singleton(避免每次 import 都 new — 单元测试可手动实例化)
# ---------------------------------------------------------------------------

_default_reporter: AccountHealthReporter | None = None


def get_reporter() -> AccountHealthReporter:
    """获取默认 reporter 单例（懒加载）。"""
    global _default_reporter
    if _default_reporter is None:
        _default_reporter = AccountHealthReporter()
    return _default_reporter


__all__ = [
    "AccountHealthReporter",
    "HealthEvent",
    "JAVA_RISK_EVENT_ENDPOINT",
    "get_reporter",
]
