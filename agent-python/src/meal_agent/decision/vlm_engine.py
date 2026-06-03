"""VLM 层 — 包装 VLMClient,加调用次数 + 成本控制(架构红线 #2)。

红线 #2: 单订单 VLM 成本 ≤ ¥0.1。本层两道闸门:
1. 次数上限(``vlm_max_calls_per_order``, 默认 3) — 防 VLM 误循环。
2. 金额上限(``vlm_cost_budget_yuan``, 默认 ¥0.1) — VLMClient 内部 OrderBudget 控制。

任一闸门触发即抛 ``HandoffRequired``,由 router 转为 ``DecisionResult(source="handoff")``。
"""
from __future__ import annotations

from collections.abc import Sequence

from loguru import logger

from meal_agent.decision import DecisionResult, HandoffRequired, Intent
from meal_agent.vlm.client import VLMClient
from meal_agent.vlm.cost import BudgetExceededError, OrderBudget
from meal_agent.vlm.prompts import Decision


class VLMEngine:
    """VLM 决策层 — 一次实例对应一个订单,内部复用 VLMClient 的 OrderBudget。"""

    def __init__(self, client: VLMClient | None = None) -> None:
        self._client = client or VLMClient()

    @property
    def vlm_calls(self) -> int:
        return self._client.budget.calls

    @property
    def budget(self) -> OrderBudget:
        return self._client.budget

    @property
    def client(self) -> VLMClient:
        return self._client

    async def decide(
        self,
        screenshot_jpeg: bytes,
        intent: Intent,
        history_tail: Sequence[DecisionResult] = (),
    ) -> Decision:
        """调一次 VLM 决策,预检预算,超限抛 ``HandoffRequired``。

        Args:
            screenshot_jpeg: 当前屏幕 JPEG 字节流。
            intent: 状态机本步意图。
            history_tail: 最近 N 步决策,供 VLM 参考(避免循环)。

        Returns:
            通过 VLM 校验的 ``Decision``(由 VLMClient 内部 Pydantic 校验)。

        Raises:
            HandoffRequired: 预算耗尽 / VLMClient 抛 BudgetExceededError。
        """
        budget = self._client.budget
        if budget.calls >= budget.max_calls:
            raise HandoffRequired(
                f"VLM 调用次数已耗尽 ({budget.calls}/{budget.max_calls})"
            )
        if budget.remaining_yuan <= 0:
            raise HandoffRequired(
                f"VLM 金额预算已耗尽 "
                f"(¥{budget.total_yuan:.4f}/¥{budget.cost_budget_yuan:.3f})"
            )
        context = self._build_context(intent, history_tail)
        try:
            decision = await self._client.decide(screenshot_jpeg, context)
        except BudgetExceededError as e:
            raise HandoffRequired(str(e)) from e
        logger.info(
            "[VLMEngine] call={}/{} cost=¥{:.4f} action={} confidence={:.2f}",
            self.vlm_calls,
            budget.max_calls,
            budget.total_yuan,
            decision.action,
            decision.confidence,
        )
        return decision

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    @staticmethod
    def _build_context(
        intent: Intent,
        history_tail: Sequence[DecisionResult],
    ) -> str:
        """构造 VLM user 消息: 目标 + 预期元素 + 最近决策链。"""
        lines: list[str] = [f"目标: {intent.goal}"]
        if intent.expected_text:
            lines.append("预期文案: " + " | ".join(intent.expected_text))
        if intent.expected_xpath:
            lines.append("预期 XPath: " + " | ".join(intent.expected_xpath))
        if history_tail:
            tail = " -> ".join(
                f"{r.source}:{r.action.type if r.action else 'none'}"
                for r in history_tail
            )
            lines.append(f"最近决策: {tail}")
        return "\n".join(lines)


__all__ = ["VLMEngine"]
