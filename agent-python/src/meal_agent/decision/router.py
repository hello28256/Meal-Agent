"""决策路由 — 先试规则 2 次(no_change 触发 retry),失败 VLM 1 次,失败 handoff。

按 ADR 0004 §3 + architecture.md §5 红线 #2:
- 规则成功立即返回(快 + 省成本)。
- 规则连续命中同一元素(no_change)→ 拟人化等待 + 重试,避免误判为"已成功"。
- 规则用尽 2 次仍无进展 → 降级 VLM。
- VLM 异常 / 预算耗尽 → handoff(由 router 转为 ``DecisionResult(source="handoff")``)。

no_change 实现: 同一 ``decide()`` 内连续 2 次探测结果一致 → 视为无进展,降级 VLM。
"""
from __future__ import annotations

import time
from collections.abc import Sequence
from typing import TYPE_CHECKING

from loguru import logger

from meal_agent.decision import (
    Action,
    DecisionResult,
    HandoffRequired,
    Intent,
    RuleMatch,
)
from meal_agent.decision.rule_engine import RuleEngine
from meal_agent.decision.vlm_engine import VLMEngine
from meal_agent.humanize.delay import gaussian_delay_ms
from meal_agent.vlm.prompts import Decision

if TYPE_CHECKING:
    pass


class DecisionRouter:
    """分层决策路由 — 状态机一次调用 = 一次 ``decide``。"""

    def __init__(
        self,
        rule_engine: RuleEngine | None = None,
        vlm_engine: VLMEngine | None = None,
    ) -> None:
        self._rule = rule_engine or RuleEngine()
        self._vlm = vlm_engine or VLMEngine()

    @property
    def vlm_calls(self) -> int:
        return self._vlm.vlm_calls

    @property
    def rule_engine(self) -> RuleEngine:
        return self._rule

    @property
    def vlm_engine(self) -> VLMEngine:
        return self._vlm

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    async def decide(
        self,
        intent: Intent,
        screenshot_jpeg: bytes,
        history_tail: Sequence[DecisionResult] = (),
        *,
        max_rule_attempts: int = 2,
    ) -> DecisionResult:
        """按 规则(2 次,no_change 视为失败) → VLM → handoff 顺序决策。

        Args:
            intent: 状态机本步意图。
            screenshot_jpeg: 当前屏幕 JPEG 字节(供 VLM 兜底用,规则层不需要)。
            history_tail: 最近 N 步决策,供 VLM 参考。
            max_rule_attempts: 规则层最大尝试次数,默认 2(第二次即为 no_change 触发的 retry)。

        Returns:
            ``DecisionResult`` — ``source`` 标识来自哪一层。
        """
        rule_result = self._try_rules(intent, max_rule_attempts)
        if rule_result is not None:
            return rule_result

        # 规则层放弃,降级 VLM
        return await self._vlm_fallback(intent, screenshot_jpeg, history_tail)

    # ------------------------------------------------------------------
    # 内部:规则层
    # ------------------------------------------------------------------

    def _try_rules(self, intent: Intent, max_attempts: int) -> DecisionResult | None:
        """规则层最多探测 ``max_attempts`` 次(no_change 视为无进展)。

        关键点: 两次探测之间用拟人化延迟隔开,给 UI 变化留时间窗(loading 完成等)。
        - 两次都没命中 → 返回 None(降级 VLM)
        - 两次命中且同位置(no_change) → 返回 None(降级 VLM)
        - 命中位置不同 → 返回成功(说明 UI 在两次探测间发生了变化)
        - 第一次命中,第二次没命中 → 返回第一次(可能是 UI 抖动,但第一次更可信)
        """
        if max_attempts < 1:
            return None
        first: RuleMatch | None = self._rule.find(intent)
        if first is None and max_attempts == 1:
            return None
        if max_attempts == 1:
            return self._rule_hit_result(first, attempt=1)
        # max_attempts >= 2: 进入"no_change 触发 retry"分支
        time.sleep(gaussian_delay_ms())  # 拟人化间隔,等 UI 变化
        second: RuleMatch | None = self._rule.find(intent)
        if second is not None and first is not None and self._is_no_change(second, first):
            logger.debug("[Router] 规则两次 no_change -> 降级 VLM")
            return None
        # 优先用第二次的结果(更新的);如果第二次没命中则用第一次
        chosen = second if second is not None else first
        attempt = 2 if second is not None else 1
        return self._rule_hit_result(chosen, attempt=attempt)

    @staticmethod
    def _rule_hit_result(match: RuleMatch | None, *, attempt: int) -> DecisionResult | None:
        if match is None:
            return None
        return DecisionResult(
            success=True,
            action=Action(type="tap", x=match.x, y=match.y, target=match.text),
            confidence=1.0,
            source="rule",
            reasoning=f"规则命中 attempt={attempt}",
        )

    @staticmethod
    def _is_no_change(current: RuleMatch, prev: RuleMatch | None) -> bool:
        """同 xpath 且中心点一致 ⇒ UI 没变化(规则层无法推进)。"""
        if prev is None:
            return False
        return current.xpath == prev.xpath and (current.x, current.y) == (prev.x, prev.y)

    # ------------------------------------------------------------------
    # 内部:VLM 兜底
    # ------------------------------------------------------------------

    async def _vlm_fallback(
        self,
        intent: Intent,
        screenshot_jpeg: bytes,
        history_tail: Sequence[DecisionResult],
    ) -> DecisionResult:
        try:
            vlm_decision = await self._vlm.decide(screenshot_jpeg, intent, history_tail)
        except HandoffRequired as e:
            logger.warning("[Router] 降级到 Handoff: {}", e)
            return DecisionResult(
                success=False,
                action=None,
                confidence=0.0,
                source="handoff",
                reasoning=f"VLM 不可用: {e}",
            )
        return DecisionResult(
            success=True,
            action=self._vlm_to_action(vlm_decision),
            confidence=vlm_decision.confidence,
            source="vlm",
            reasoning=vlm_decision.reasoning,
        )

    @staticmethod
    def _vlm_to_action(d: Decision) -> Action:
        """VLM ``Decision`` → 统一 ``Action``。``require_action_fields`` 已在 VLMClient 内校验。"""
        match d.action:
            case "tap":
                return Action(type="tap", x=d.x, y=d.y, target=d.target)
            case "type":
                return Action(type="type", text=d.text)
            case "wait":
                return Action(
                    type="wait",
                    duration_ms=d.duration_ms or 2000,
                    reason=d.reason,
                )


__all__ = ["DecisionRouter"]
