"""异常 → 自愈动作路由（按 ADR 0004 §3 自愈动作表）。

5 种动作:
- continue:           正常,继续走状态机
- retry_slow:         等待 8-15s 后重试当前步骤(拟人化沿用)
- vlm_fallback:       UI 改版/找不到按钮,调 VLM 兜底定位
- handoff_to_user:    验证码/风控/登录失效,通知小程序让用户接管
- re_select_merchant: 库存/下架,重新抽商家

设计:
- pure function,只接 AnomalyReport + 上下文(当前步骤/重试次数)。
- 决策表拍在表里,代码只是查表,便于 review。
- 上层(task 状态机)拿到 ActionPlan 后,按 kind 分发:
    - continue: 不做事
    - retry_slow: humanized_sleep + 重新执行当前 step
    - vlm_fallback: 调 VLMClient.decide_next_action()
    - handoff_to_user: 调 notify.handoff.push(...)
    - re_select_merchant: 走 task 状态机的"重新选商家"分支
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from loguru import logger

if TYPE_CHECKING:
    from meal_agent.observer.anomaly_detector import AnomalyReport


ActionKind = Literal[
    "continue",
    "retry_slow",
    "vlm_fallback",
    "handoff_to_user",
    "re_select_merchant",
]

# 拟人化"重试"延迟范围(秒) — 沿用 humanize 模块的 gaussian_delay 风格,
# 但 retry 必须明显比正常动作慢(美团风控对短时间内重复点击更敏感)。
_RETRY_SLOW_MIN_S = 8.0
_RETRY_SLOW_MAX_S = 15.0

# 超过此次数,放弃 retry_slow,升级为 handoff_to_user
MAX_RETRY_BEFORE_HANDOFF = 2


@dataclass(slots=True)
class ActionPlan:
    """自愈动作 — recovery_router 的输出。

    Attributes:
        kind: 动作种类。
        reason: 人类可读的"为什么走这个动作"。
        retry_after_s: kind=retry_slow 时需要等待的秒数,其他动作忽略。
        escalate: 是否在执行后立即升级(给状态机一个"不要再降级回来"的信号)。
    """

    kind: ActionKind
    reason: str = ""
    retry_after_s: float = 0.0
    escalate: bool = False


# ---------------------------------------------------------------------------
# 决策表
# ---------------------------------------------------------------------------

# 优先级:handoff > re_select > vlm > retry > continue
# 验证码/登录/风控 → 一律 handoff(不做 retry,无意义)
# 库存/下架 → re_select(继续 retry 当前商家也没货)
# UI 改版/找不到按钮 → vlm_fallback(重试也找不到)
# 屏静止/网络异常 → retry_slow(可能只是网络抖)
# 其他 → continue

_CATEGORY_TO_KIND: dict[str, ActionKind] = {
    "risk": "handoff_to_user",
    "captcha": "handoff_to_user",
    "login": "handoff_to_user",
    "business": "re_select_merchant",
    "ui_redesign": "vlm_fallback",
    "missing_element": "vlm_fallback",
    "big_change": "vlm_fallback",
    "screen_static": "retry_slow",
}


def route_anomaly(
    report: AnomalyReport,
    *,
    retry_count: int = 0,
) -> ActionPlan:
    """把 AnomalyReport 翻译成 ActionPlan。

    Args:
        report: AnomalyDetector.detect_all() 的输出。
        retry_count: 当前步骤已经 retry 过的次数(供降级决策)。

    Returns:
        ActionPlan — 上层状态机按 kind 分发执行。
    """
    if report.is_ok:
        return ActionPlan(kind="continue", reason="no anomaly")

    category = report.category
    base_kind = _CATEGORY_TO_KIND.get(category, "continue")

    # 决策逻辑
    if base_kind == "handoff_to_user":
        # 验证码/登录/风控:不重试,直接 handoff
        logger.warning(
            "[recovery] handoff 触发: category={} layer={} msg={}",
            category, report.layer, report.message,
        )
        return ActionPlan(
            kind="handoff_to_user",
            reason=f"硬终止条件: {report.message}",
            escalate=True,
        )

    if base_kind == "re_select_merchant":
        logger.info("[recovery] re_select_merchant: {}", report.message)
        return ActionPlan(
            kind="re_select_merchant",
            reason=report.message,
        )

    if base_kind == "vlm_fallback":
        # 改版/缺元素 — 先 VLM 兜底一次,失败再考虑 handoff
        logger.info("[recovery] vlm_fallback: {}", report.message)
        return ActionPlan(
            kind="vlm_fallback",
            reason=report.message,
        )

    if base_kind == "retry_slow":
        # 超过最大重试次数 → 升级为 handoff(避免无限循环)
        if retry_count >= MAX_RETRY_BEFORE_HANDOFF:
            logger.warning(
                "[recovery] retry_slow 升级为 handoff: 重试 {} 次仍异常",
                retry_count,
            )
            return ActionPlan(
                kind="handoff_to_user",
                reason=f"重试 {retry_count} 次仍异常,移交用户: {report.message}",
                escalate=True,
            )
        delay = random.uniform(_RETRY_SLOW_MIN_S, _RETRY_SLOW_MAX_S)
        logger.info(
            "[recovery] retry_slow: 等待 {:.1f}s 后重试(retry={}/{})",
            delay, retry_count, MAX_RETRY_BEFORE_HANDOFF,
        )
        return ActionPlan(
            kind="retry_slow",
            reason=report.message,
            retry_after_s=delay,
        )

    return ActionPlan(kind="continue", reason=report.message)


__all__ = [
    "ActionKind",
    "ActionPlan",
    "MAX_RETRY_BEFORE_HANDOFF",
    "route_anomaly",
]
