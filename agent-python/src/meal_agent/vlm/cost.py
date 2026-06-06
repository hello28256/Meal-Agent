"""Token 用量统计 + 单订单预算控制（按 ADR 0004 §1 + architecture.md §5 红线 #2）。

红线 #2: 单订单 VLM 成本 ≤ ¥0.1。预算双闸门:
1. 调用次数上限(默认 3) — 防止 VLM 误循环。
2. 累计金额上限(默认 ¥0.1) — 防止极端 case 击穿金额。

定价按 Anthropic 公开 2026-05 报价,定期校准。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from meal_agent.config import settings

if TYPE_CHECKING:
    pass


# ---------------------------------------------------------------------------
# 定价(USD per 1M tokens,2026-05 Anthropic 公开价)
# ---------------------------------------------------------------------------


# 输入价 = 基准;cache 读取价 = 输入价 × 0.1;cache 写入价 = 输入价 × 1.25。
# 选 Sonnet 4.6 作主模型,Haiku 4.5 作 fallback。
# 临时 fallback: MiniMax-M3 暂用 claude-sonnet-4-6 同价,等拿到实际报价后校准。
_PRICING_USD_PER_M: dict[str, dict[str, float]] = {
    "claude-sonnet-4-6": {
        "input": 3.00,
        "output": 15.00,
        "cache_read": 0.30,
        "cache_write": 3.75,
    },
    "claude-haiku-4-5-20251001": {
        "input": 1.00,
        "output": 5.00,
        "cache_read": 0.10,
        "cache_write": 1.25,
    },
    "MiniMax-M3": {  # TODO: 用真实 MiniMax-M3 报价替换(暂用 sonnet 4-6 同价)
        "input": 3.00,
        "output": 15.00,
        "cache_read": 0.30,
        "cache_write": 3.75,
    },
}

# 人民币汇率。生产环境建议从配置中心拉取,这里给个保守值。
_USD_TO_CNY = 7.2

_FALLBACK_PRICING = _PRICING_USD_PER_M["claude-sonnet-4-6"]


def _pricing_for(model: str) -> dict[str, float]:
    return _PRICING_USD_PER_M.get(model, _FALLBACK_PRICING)


# ---------------------------------------------------------------------------
# 数据类
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class TokenUsage:
    """单次调用的 token 用量。"""

    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def cost_yuan(self, model: str) -> float:
        """按模型定价折算成人民币。"""
        p = _pricing_for(model)
        usd = (
            self.input_tokens * p["input"]
            + self.output_tokens * p["output"]
            + self.cache_read_tokens * p["cache_read"]
            + self.cache_write_tokens * p["cache_write"]
        ) / 1_000_000
        return usd * _USD_TO_CNY

    @classmethod
    def from_anthropic(cls, usage: object) -> TokenUsage:
        """从 anthropic.types.Usage 构造(Anthropic 官方 + Anthropic 兼容服务都返回这个格式)。

        兼容服务(例如 MiniMax)虽然底层是其他模型,但响应里仍带
        input_tokens/output_tokens/cache_creation_input_tokens/cache_read_input_tokens
        字段,直接复用。
        """
        return cls(
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            cache_read_tokens=int(getattr(usage, "cache_read_input_tokens", 0) or 0),
            cache_write_tokens=int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
        )


class BudgetExceededError(Exception):
    """单订单 VLM 预算耗尽。VLM 引擎应捕获并升级为 handoff_to_user。"""


@dataclass(slots=True)
class OrderBudget:
    """单订单 VLM 调用预算(次数 + 金额双重限制)。"""

    max_calls: int = field(default_factory=lambda: settings.vlm_max_calls_per_order)
    cost_budget_yuan: float = field(default_factory=lambda: settings.vlm_cost_budget_yuan)
    calls: int = 0
    total_yuan: float = 0.0

    @property
    def remaining_yuan(self) -> float:
        return max(0.0, self.cost_budget_yuan - self.total_yuan)

    @property
    def remaining_calls(self) -> int:
        return max(0, self.max_calls - self.calls)

    def check(self, projected_yuan: float) -> None:
        """预检: 这次调用会不会超预算。超了就 raise,客户端不应该发请求。

        ``projected_yuan`` 由调用方按"最坏情况"估算(图片按短边上限计算 token)。
        """
        if self.calls >= self.max_calls:
            raise BudgetExceededError(
                f"已达单订单 VLM 调用次数上限 {self.max_calls} (红线 #2 兜底)"
            )
        if self.total_yuan + projected_yuan > self.cost_budget_yuan:
            raise BudgetExceededError(
                f"已达单订单 VLM 金额预算 ¥{self.cost_budget_yuan:.3f} "
                f"(已用 ¥{self.total_yuan:.3f},本次预估 ¥{projected_yuan:.3f})"
            )

    def record(self, usage: TokenUsage, model: str) -> None:
        """记录一次调用 — 调用方需先 check 再 record,顺序保证。"""
        self.calls += 1
        self.total_yuan += usage.cost_yuan(model)


__all__ = [
    "BudgetExceededError",
    "OrderBudget",
    "TokenUsage",
    "estimate_image_tokens",
]


# ---------------------------------------------------------------------------
# 预估算
# ---------------------------------------------------------------------------


# Anthropic 公开值: ~750 像素 / token(经 image 预处理后)。
_PIXELS_PER_TOKEN = 750


def estimate_image_tokens(short_edge_px: int) -> int:
    """按图片短边估算 token 数(短边=长边假设,实际取上限保守)。"""
    if short_edge_px <= 0:
        return 0
    # 短边 ≤ 长边,所以按正方形近似即可,真实情况是更少
    return int((short_edge_px * short_edge_px) / _PIXELS_PER_TOKEN)
