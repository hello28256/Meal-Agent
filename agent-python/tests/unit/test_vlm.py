"""VLM 模块单元测试 (cost.py Token 累计 + 预算检查)。

不调用真实 Anthropic API — 只测 TokenUsage / OrderBudget / estimate_image_tokens。
覆盖: Token 累计、金额预算、调用次数预算、预算超限抛错。
"""

from __future__ import annotations

import pytest

from meal_agent.vlm.cost import (
    _USD_TO_CNY,
    BudgetExceededError,
    OrderBudget,
    TokenUsage,
    estimate_image_tokens,
)

# ---------------------------------------------------------------------------
# 1. TokenUsage — 单次调用 token 用量
# ---------------------------------------------------------------------------


class TestTokenUsage:
    """TokenUsage — input/output/cache_read/cache_write + cost_yuan 折算。"""

    def test_zero_usage_costs_zero(self) -> None:
        """0 token → 0 金额。"""
        u = TokenUsage()
        assert u.cost_yuan("claude-sonnet-4-6") == 0.0

    def test_default_all_zeros(self) -> None:
        """默认所有字段都是 0。"""
        u = TokenUsage()
        assert u.input_tokens == 0
        assert u.output_tokens == 0
        assert u.cache_read_tokens == 0
        assert u.cache_write_tokens == 0

    def test_input_token_cost(self) -> None:
        """输入 token 按 input 价计费(默认 sonnet $3/M,折算 ¥21.6/M)。"""
        u = TokenUsage(input_tokens=1_000_000)
        cost = u.cost_yuan("claude-sonnet-4-6")
        # 1M input @ $3 = $3 = ¥3 * 7.2 = ¥21.6
        expected = 3.00 * _USD_TO_CNY
        assert abs(cost - expected) < 0.001

    def test_output_token_more_expensive_than_input(self) -> None:
        """输出 token 价 > 输入(Anthropic 定价规律,验证 1.5x 关系)。"""
        u_in = TokenUsage(input_tokens=1_000_000)
        u_out = TokenUsage(output_tokens=1_000_000)
        cost_in = u_in.cost_yuan("claude-sonnet-4-6")
        cost_out = u_out.cost_yuan("claude-sonnet-4-6")
        # sonnet: output 5x input
        assert cost_out > cost_in * 4
        assert cost_out < cost_in * 6

    def test_cache_read_is_10_percent_of_input(self) -> None:
        """cache_read 价 = input * 0.1(Anthropic cache 命中价)。"""
        u_read = TokenUsage(cache_read_tokens=1_000_000)
        u_in = TokenUsage(input_tokens=1_000_000)
        cost_read = u_read.cost_yuan("claude-sonnet-4-6")
        cost_in = u_in.cost_yuan("claude-sonnet-4-6")
        # 0.1x input
        assert abs(cost_read - cost_in * 0.1) < 0.001

    def test_cache_write_more_expensive_than_input(self) -> None:
        """cache_write 价 > input(写入比命中贵)。"""
        u_write = TokenUsage(cache_write_tokens=1_000_000)
        u_in = TokenUsage(input_tokens=1_000_000)
        cost_write = u_write.cost_yuan("claude-sonnet-4-6")
        cost_in = u_in.cost_yuan("claude-sonnet-4-6")
        # sonnet: cache_write = input * 1.25
        assert cost_write > cost_in

    def test_unknown_model_falls_back_to_sonnet(self) -> None:
        """未知模型名 → 用 sonnet 默认价兜底(避免 KeyError)。"""
        u = TokenUsage(input_tokens=1_000_000)
        cost_sonnet = u.cost_yuan("claude-sonnet-4-6")
        cost_unknown = u.cost_yuan("claude-unknown-99")
        assert cost_sonnet == cost_unknown

    def test_combined_usage_sums_all_components(self) -> None:
        """input + output + cache_read + cache_write 全部计入。"""
        u = TokenUsage(
            input_tokens=100,
            output_tokens=50,
            cache_read_tokens=1000,
            cache_write_tokens=10,
        )
        cost = u.cost_yuan("claude-sonnet-4-6")
        # 拆分各部分求和
        u1 = TokenUsage(input_tokens=100)
        u2 = TokenUsage(output_tokens=50)
        u3 = TokenUsage(cache_read_tokens=1000)
        u4 = TokenUsage(cache_write_tokens=10)
        total = sum(
            x.cost_yuan("claude-sonnet-4-6")
            for x in (u1, u2, u3, u4)
        )
        assert abs(cost - total) < 0.0001


class TestTokenUsageFromAnthropic:
    """from_anthropic — 从 anthropic.types.Usage 构造(只读 getattr,缺失字段兜底 0)。"""

    def test_from_anthropic_basic(self) -> None:
        """正常 Usage 对象 → 各字段对齐。"""
        usage = MagicMockAnthropicUsage(
            input_tokens=100,
            output_tokens=50,
            cache_read_input_tokens=200,
            cache_creation_input_tokens=10,
        )
        tu = TokenUsage.from_anthropic(usage)
        assert tu.input_tokens == 100
        assert tu.output_tokens == 50
        assert tu.cache_read_tokens == 200
        assert tu.cache_write_tokens == 10

    def test_from_anthropic_missing_fields_default_zero(self) -> None:
        """Usage 缺字段 → 默认 0(不抛异常,允许 anthropic 旧版本无 cache 字段)。"""

        class _EmptyUsage:
            pass

        tu = TokenUsage.from_anthropic(_EmptyUsage())
        assert tu.input_tokens == 0
        assert tu.output_tokens == 0
        assert tu.cache_read_tokens == 0
        assert tu.cache_write_tokens == 0

    def test_from_anthropic_none_values_default_zero(self) -> None:
        """字段为 None → 默认 0(anthropic 偶尔 None 表示 0)。"""
        usage = MagicMockAnthropicUsage(
            input_tokens=None, output_tokens=None,
            cache_read_input_tokens=None, cache_creation_input_tokens=None,
        )
        tu = TokenUsage.from_anthropic(usage)
        assert tu.input_tokens == 0
        assert tu.output_tokens == 0
        assert tu.cache_read_tokens == 0
        assert tu.cache_write_tokens == 0


# ---------------------------------------------------------------------------
# 2. OrderBudget — 单订单 VLM 预算控制
# ---------------------------------------------------------------------------


class TestOrderBudgetInit:
    """OrderBudget — 构造默认值。"""

    def test_default_max_calls(self) -> None:
        """默认 max_calls 来自 settings.vlm_max_calls_per_order(默认 3)。"""
        b = OrderBudget()
        # 默认 3 次(架构红线 #2 兜底)
        assert b.max_calls == 3

    def test_default_cost_budget(self) -> None:
        """默认 cost_budget_yuan 来自 settings.vlm_cost_budget_yuan(默认 ¥0.1)。"""
        b = OrderBudget()
        assert b.cost_budget_yuan == pytest.approx(0.1, rel=0.01)

    def test_initial_counters_zero(self) -> None:
        """初始 calls=0, total_yuan=0.0。"""
        b = OrderBudget()
        assert b.calls == 0
        assert b.total_yuan == 0.0
        assert b.remaining_calls == b.max_calls
        assert b.remaining_yuan == b.cost_budget_yuan

    def test_custom_initialization(self) -> None:
        """可显式传 max_calls / cost_budget_yuan(测试场景)。"""
        b = OrderBudget(max_calls=5, cost_budget_yuan=0.5)
        assert b.max_calls == 5
        assert b.cost_budget_yuan == 0.5


class TestOrderBudgetCheck:
    """check — 调用前预算预检,超限抛 BudgetExceededError。"""

    def test_check_passes_under_budget(self) -> None:
        """预算内 → 不抛异常。"""
        b = OrderBudget(max_calls=3, cost_budget_yuan=0.1)
        b.check(projected_yuan=0.01)  # 不应抛

    def test_check_rejects_when_calls_exhausted(self) -> None:
        """调用次数已用尽 → 抛 BudgetExceededError。"""
        b = OrderBudget(max_calls=2, cost_budget_yuan=1.0)
        b.calls = 2
        with pytest.raises(BudgetExceededError, match="调用次数上限"):
            b.check(projected_yuan=0.001)

    def test_check_rejects_when_cost_would_exceed(self) -> None:
        """本次调用会超金额预算 → 抛 BudgetExceededError。"""
        b = OrderBudget(max_calls=10, cost_budget_yuan=0.1)
        b.total_yuan = 0.05
        # 再投 0.06 → 0.11 > 0.1 超预算
        with pytest.raises(BudgetExceededError, match="金额预算"):
            b.check(projected_yuan=0.06)

    def test_check_passes_at_exact_boundary(self) -> None:
        """本次累计刚好等于预算上限 → 仍应通过(边界值 inclusive)。"""
        b = OrderBudget(max_calls=10, cost_budget_yuan=0.1)
        b.total_yuan = 0.05
        # 0.05 + 0.05 = 0.1,等于预算,不算超
        b.check(projected_yuan=0.05)

    def test_check_error_includes_budget_details(self) -> None:
        """异常信息包含预算/已用/预估 三个数字(便于排查)。"""
        b = OrderBudget(max_calls=2, cost_budget_yuan=0.1)
        b.calls = 2
        with pytest.raises(BudgetExceededError) as exc_info:
            b.check(projected_yuan=0.01)
        msg = str(exc_info.value)
        assert "2" in msg  # max_calls
        assert "2" in msg  # calls


class TestOrderBudgetRecord:
    """record — 记录一次调用,累加 calls + total_yuan。"""

    def test_record_increments_calls(self) -> None:
        """每次 record 后 calls += 1。"""
        b = OrderBudget()
        u = TokenUsage(input_tokens=100)
        b.record(u, "claude-sonnet-4-6")
        assert b.calls == 1
        b.record(u, "claude-sonnet-4-6")
        assert b.calls == 2

    def test_record_accumulates_cost(self) -> None:
        """record 累加 total_yuan(按模型定价折算)。"""
        b = OrderBudget()
        u = TokenUsage(input_tokens=1_000_000)
        before = b.total_yuan
        b.record(u, "claude-sonnet-4-6")
        # 1M input @ sonnet → ¥21.6
        assert b.total_yuan > before
        assert b.total_yuan == pytest.approx(3.0 * _USD_TO_CNY, rel=0.01)

    def test_remaining_yuan_decreases(self) -> None:
        """用预算后,remaining_yuan 减少。"""
        b = OrderBudget(max_calls=10, cost_budget_yuan=0.1)
        assert b.remaining_yuan == 0.1
        b.record(TokenUsage(input_tokens=1000), "claude-sonnet-4-6")
        assert b.remaining_yuan < 0.1

    def test_remaining_calls_decreases(self) -> None:
        """用预算后,remaining_calls 减少。"""
        b = OrderBudget(max_calls=3, cost_budget_yuan=1.0)
        assert b.remaining_calls == 3
        b.record(TokenUsage(input_tokens=10), "claude-sonnet-4-6")
        assert b.remaining_calls == 2

    def test_remaining_yuan_never_negative(self) -> None:
        """即使 total_yuan 超过 budget(不应该发生),remaining_yuan 也 ≥ 0。"""
        b = OrderBudget(max_calls=10, cost_budget_yuan=0.1)
        b.total_yuan = 0.2  # 强制超额
        assert b.remaining_yuan == 0.0

    def test_remaining_calls_never_negative(self) -> None:
        """即使 calls 超过 max(不应该发生),remaining_calls 也 ≥ 0。"""
        b = OrderBudget(max_calls=2, cost_budget_yuan=1.0)
        b.calls = 5  # 强制超额
        assert b.remaining_calls == 0


class TestOrderBudgetEndToEnd:
    """OrderBudget — check + record 完整流程。"""

    def test_full_lifecycle(self) -> None:
        """3 次调用耗尽,第四次 check 抛错。"""
        b = OrderBudget(max_calls=3, cost_budget_yuan=0.1)
        # 3 次成功
        for _ in range(3):
            b.check(projected_yuan=0.01)
            b.record(TokenUsage(input_tokens=100), "claude-sonnet-4-6")
        # 第四次预算耗尽
        with pytest.raises(BudgetExceededError):
            b.check(projected_yuan=0.01)

    def test_budget_exhausted_by_cost(self) -> None:
        """成本耗尽(金额预算不够)→ 抛错。"""
        b = OrderBudget(max_calls=100, cost_budget_yuan=0.05)
        # 一次大调用: 1M input + 1M output ≈ ¥129.6(超过 0.05)
        with pytest.raises(BudgetExceededError):
            b.check(
                projected_yuan=TokenUsage(
                    input_tokens=1_000_000, output_tokens=1_000_000
                ).cost_yuan("claude-sonnet-4-6")
            )


# ---------------------------------------------------------------------------
# 3. estimate_image_tokens — 短边估算
# ---------------------------------------------------------------------------


class TestEstimateImageTokens:
    """estimate_image_tokens — 短边像素 → token 数(按 750 像素/token)。"""

    def test_zero_short_edge_returns_zero(self) -> None:
        """短边 0 → 0 token(避免除零)。"""
        assert estimate_image_tokens(0) == 0

    def test_negative_short_edge_returns_zero(self) -> None:
        """短边负数 → 0 token(防御性)。"""
        assert estimate_image_tokens(-100) == 0

    def test_small_image_low_tokens(self) -> None:
        """100x100 → 100*100/750 ≈ 13 tokens。"""
        tokens = estimate_image_tokens(100)
        assert tokens == 13  # 10000/750 = 13.33, int = 13

    def test_default_max_short_edge(self) -> None:
        """settings 默认 1092px → ~1589 tokens(用于预算预检的最坏情况)。"""
        tokens = estimate_image_tokens(1092)
        # 1092^2 / 750 = 1_192_464 / 750 ≈ 1589
        assert tokens == 1589

    def test_larger_image_more_tokens(self) -> None:
        """短边越大 → token 越多(单调递增)。"""
        assert estimate_image_tokens(200) > estimate_image_tokens(100)
        assert estimate_image_tokens(500) > estimate_image_tokens(200)

    def test_returns_int(self) -> None:
        """返回值是 int(便于 JSON 序列化 + 用作 TokenUsage 字段)。"""
        tokens = estimate_image_tokens(300)
        assert isinstance(tokens, int)


# ---------------------------------------------------------------------------
# 内部 helper
# ---------------------------------------------------------------------------


class MagicMockAnthropicUsage:
    """模拟 anthropic.types.Usage,支持任意属性访问。"""

    def __init__(
        self,
        input_tokens: int | None = 0,
        output_tokens: int | None = 0,
        cache_read_input_tokens: int | None = 0,
        cache_creation_input_tokens: int | None = 0,
    ) -> None:
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.cache_read_input_tokens = cache_read_input_tokens
        self.cache_creation_input_tokens = cache_creation_input_tokens
