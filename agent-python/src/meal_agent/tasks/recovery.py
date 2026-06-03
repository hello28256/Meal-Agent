"""异常 → 自愈动作路由(基于 observer.recovery_router)。

状态机主循环的"决策封装"层:把 recovery_router 的 ActionPlan
按 task 上下文再做一次翻译(主要是重试次数),返回最终给主循环用的 ActionPlan。

设计:
- pure function,只接 AnomalyReport + 上下文(retry_count)。
- 真正的"决策表"在 observer.recovery_router 里;本层只做 task 视角的微调。
- 上层(state_machine.run_task)按 plan.kind 分发:
    - continue:           推进到下一步
    - retry_slow:         sleep 后重试当前 step
    - vlm_fallback:       让 step 自己再走一次(VLM 内部已重试 3 次)
    - handoff_to_user:    标记 PAUSED,runner 推 MQ 通知 Java
    - re_select_merchant: 把 current_step 拨回 SEARCH_KEYWORD,清空 retry
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from meal_agent.observer.recovery_router import ActionPlan, route_anomaly

if TYPE_CHECKING:
    from meal_agent.observer.anomaly_detector import AnomalyReport


def handle_anomaly(
    anomaly: AnomalyReport | None,
    *,
    retry_count: int = 0,
) -> ActionPlan:
    """根据 AnomalyReport 路由出下一步动作。

    Args:
        anomaly: 步骤执行后产出的异常报告(None 视为正常)。
        retry_count: 当前 step 已经 retry 过的次数,用于 retry_slow 升级判断。

    Returns:
        ActionPlan — 主循环按 kind 分发。
    """
    if anomaly is None or anomaly.is_ok:
        return ActionPlan(kind="continue", reason="no anomaly")

    plan = route_anomaly(anomaly, retry_count=retry_count)
    logger.debug(
        "[tasks.recovery] anomaly={} retry={} -> plan={}",
        anomaly.category, retry_count, plan.kind,
    )
    return plan


__all__ = ["handle_anomaly"]
