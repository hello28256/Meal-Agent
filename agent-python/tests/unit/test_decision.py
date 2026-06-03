"""Decision 模块单元测试 (router + rule/vlm engine)。

mock 规则层 + VLM 层,验证三层降级链:
- 规则成功 → 立即返回(source=rule)
- 规则失败/无变化 → 降级 VLM(source=vlm)
- VLM 抛 HandoffRequired → 兜底 handoff(source=handoff)
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from meal_agent.decision import (
    HandoffRequired,
    Intent,
    RuleMatch,
)
from meal_agent.decision.router import DecisionRouter
from meal_agent.vlm.prompts import Decision

# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _make_rule_match(
    x: int = 100,
    y: int = 200,
    xpath: str = "//node[@text='搜索']",
    text: str = "搜索",
) -> RuleMatch:
    """构造一个有效的 RuleMatch。"""
    return RuleMatch(
        xpath=xpath,
        text=text,
        x=x,
        y=y,
        bounds=(50, 150, 150, 250),
    )


def _make_vlm_decision(
    action: str = "tap",
    x: int = 300,
    y: int = 400,
    target: str = "搜索按钮",
    confidence: float = 0.9,
) -> Decision:
    """构造一个 VLM 返回的 Decision。"""
    return Decision(
        reasoning="看到了搜索按钮,点击进入",
        confidence=confidence,
        action=action,
        x=x if action == "tap" else None,
        y=y if action == "tap" else None,
        target=target if action == "tap" else None,
        text="hello" if action == "type" else None,
        duration_ms=2000 if action == "wait" else None,
        reason="等待" if action == "wait" else None,
    )


# ---------------------------------------------------------------------------
# 1. RuleEngine — 规则层(不实际连真机,只测 mock 路径)
# ---------------------------------------------------------------------------


class TestRuleEngine:
    """RuleEngine.find — 按 expected_text/xpath 探测 UI。"""

    def test_find_returns_match_when_xpath_hits(
        self, mock_session: MagicMock
    ) -> None:
        """xpath 命中 → 返回 RuleMatch(中心点坐标)。"""
        from meal_agent.decision.rule_engine import RuleEngine

        engine = RuleEngine(session=mock_session)
        intent = Intent(goal="搜索", expected_xpath=("//node[@text='搜索']",))

        result = engine.find(intent)
        assert result is not None
        assert result.x == 60  # (10+110)//2
        assert result.y == 70  # (20+120)//2
        assert result.text == "搜索"

    def test_find_returns_none_when_no_match(
        self, mock_session: MagicMock, mock_device: MagicMock
    ) -> None:
        """xpath/text 都不命中 → 返回 None(降级 VLM)。"""
        from meal_agent.decision.rule_engine import RuleEngine

        # xpath 不存在
        xpath_sel = MagicMock()
        xpath_sel.exists = False
        # text 也不存在
        text_ui = MagicMock()
        text_ui.exists = False
        mock_device.xpath.return_value = xpath_sel
        mock_device.text.return_value = text_ui

        engine = RuleEngine(session=mock_session)
        intent = Intent(goal="搜索", expected_xpath=("//missing",), expected_text=("missing",))
        assert engine.find(intent) is None

    def test_find_prefers_xpath_over_text(
        self, mock_session: MagicMock
    ) -> None:
        """xpath 优先级 > text(架构 ADR 0004 §2)。"""
        from meal_agent.decision.rule_engine import RuleEngine

        engine = RuleEngine(session=mock_session)
        intent = Intent(
            goal="搜索",
            expected_xpath=("//node[@text='搜索']",),
            expected_text=("搜索",),
        )
        result = engine.find(intent)
        assert result is not None
        # xpath 命中,xpath 字段被填
        assert result.xpath == "//node[@text='搜索']"


# ---------------------------------------------------------------------------
# 2. DecisionRouter — 三层降级链
# ---------------------------------------------------------------------------


class TestDecisionRouterRuleSuccess:
    """规则成功立即返回 — 不调 VLM(快 + 省)。"""

    @pytest.mark.asyncio
    async def test_rule_hit_returns_rule_source(self) -> None:
        """规则命中 → source=rule, action 是 tap,x/y 与 RuleMatch 一致。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()

        # 两次规则探测都命中且位置不同(避免 no_change 触发 retry)
        rule_engine.find.side_effect = [
            _make_rule_match(x=100, y=200, xpath="//a"),
            _make_rule_match(x=150, y=250, xpath="//b"),  # 不同位置
        ]
        vlm_engine.decide = AsyncMock()  # 永远不应被调用

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="搜索", expected_text=("搜索",))
        result = await router.decide(intent, screenshot_jpeg=b"fake_jpeg")

        assert result.success is True
        assert result.source == "rule"
        assert result.action is not None
        assert result.action.type == "tap"
        assert result.action.x == 150
        assert result.action.y == 250
        # 关键: 规则成功时,VLM 不应被调
        vlm_engine.decide.assert_not_called()

    @pytest.mark.asyncio
    async def test_rule_single_attempt_returns_immediately(self) -> None:
        """max_rule_attempts=1 时,只探测一次(快速模式)。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        rule_engine.find.return_value = _make_rule_match(x=100, y=200)
        vlm_engine.decide = AsyncMock()

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="搜索", expected_text=("搜索",))
        result = await router.decide(
            intent,
            screenshot_jpeg=b"fake",
            max_rule_attempts=1,
        )

        assert result.source == "rule"
        # 第一次命中 → 只 find 一次
        assert rule_engine.find.call_count == 1
        vlm_engine.decide.assert_not_called()


class TestDecisionRouterNoChangeTriggersVLM:
    """规则两次 no_change → 降级 VLM。"""

    @pytest.mark.asyncio
    async def test_two_identical_hits_trigger_vlm(self) -> None:
        """同一元素两次都命中(位置一致)→ 视为 UI 没变化 → 降级 VLM。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        vlm_decision = _make_vlm_decision()
        vlm_engine.decide = AsyncMock(return_value=vlm_decision)

        # 两次都命中同一坐标
        rule_engine.find.side_effect = [
            _make_rule_match(x=100, y=200, xpath="//same"),
            _make_rule_match(x=100, y=200, xpath="//same"),
        ]

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="搜索", expected_text=("搜索",))
        result = await router.decide(intent, screenshot_jpeg=b"fake")

        # VLM 兜底
        assert result.source == "vlm"
        assert result.success is True
        vlm_engine.decide.assert_awaited_once()


class TestDecisionRouterVLMFallback:
    """规则失败 → VLM 兜底。"""

    @pytest.mark.asyncio
    async def test_rule_miss_falls_back_to_vlm(self) -> None:
        """两次规则都没命中 → 降级 VLM。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        vlm_decision = _make_vlm_decision(action="tap", x=300, y=400, target="搜索按钮")
        vlm_engine.decide = AsyncMock(return_value=vlm_decision)

        rule_engine.find.return_value = None  # 两次都 miss

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="搜索", expected_text=("搜索",))
        result = await router.decide(intent, screenshot_jpeg=b"fake")

        assert result.source == "vlm"
        assert result.action is not None
        assert result.action.type == "tap"
        assert result.action.x == 300
        assert result.action.y == 400
        assert result.confidence == 0.9
        vlm_engine.decide.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_first_hit_second_miss_returns_first(self) -> None:
        """第一次命中第二次没命中 → 返回第一次(UI 抖动,第一次更可信)。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        vlm_engine.decide = AsyncMock()

        rule_engine.find.side_effect = [
            _make_rule_match(x=100, y=200, xpath="//a"),
            None,  # 第二次 miss
        ]

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="搜索", expected_text=("搜索",))
        result = await router.decide(intent, screenshot_jpeg=b"fake")

        # 第一次命中 → 返回 source=rule
        assert result.source == "rule"
        assert result.action is not None
        assert result.action.x == 100
        assert result.action.y == 200
        vlm_engine.decide.assert_not_called()


class TestDecisionRouterHandoffFallback:
    """VLM 抛 HandoffRequired → 兜底 handoff(source=handoff)。"""

    @pytest.mark.asyncio
    async def test_vlm_raises_handoff_returns_handoff_source(self) -> None:
        """VLM 抛 HandoffRequired → source=handoff, success=False。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        vlm_engine.decide = AsyncMock(side_effect=HandoffRequired("预算耗尽"))

        rule_engine.find.return_value = None

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="搜索", expected_text=("搜索",))
        result = await router.decide(intent, screenshot_jpeg=b"fake")

        assert result.source == "handoff"
        assert result.success is False
        assert result.action is None
        assert result.confidence == 0.0
        assert "预算耗尽" in result.reasoning


class TestDecisionRouterVLMActionTypes:
    """VLM 决策的 action 类型映射 — tap / type / wait 都能正确转换。"""

    @pytest.mark.asyncio
    async def test_vlm_tap_action(self) -> None:
        """VLM 返回 tap → Action(type=tap, x, y, target)。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        vlm_engine.decide = AsyncMock(
            return_value=_make_vlm_decision(action="tap", x=500, y=600, target="结算按钮")
        )
        rule_engine.find.return_value = None

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="结算", expected_text=("结算",))
        result = await router.decide(intent, screenshot_jpeg=b"fake")

        assert result.source == "vlm"
        assert result.action is not None
        assert result.action.type == "tap"
        assert result.action.x == 500
        assert result.action.y == 600
        assert result.action.target == "结算按钮"

    @pytest.mark.asyncio
    async def test_vlm_type_action(self) -> None:
        """VLM 返回 type → Action(type=type, text)。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        vlm_engine.decide = AsyncMock(
            return_value=_make_vlm_decision(action="type", x=None, y=None, target=None)
        )
        rule_engine.find.return_value = None

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="输入", expected_text=("搜索",))
        result = await router.decide(intent, screenshot_jpeg=b"fake")

        assert result.source == "vlm"
        assert result.action is not None
        assert result.action.type == "type"
        assert result.action.text == "hello"

    @pytest.mark.asyncio
    async def test_vlm_wait_action(self) -> None:
        """VLM 返回 wait → Action(type=wait, duration_ms, reason)。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        vlm_engine.decide = AsyncMock(
            return_value=_make_vlm_decision(action="wait", x=None, y=None, target=None)
        )
        rule_engine.find.return_value = None

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        intent = Intent(goal="等待", expected_text=("加载",))
        result = await router.decide(intent, screenshot_jpeg=b"fake")

        assert result.source == "vlm"
        assert result.action is not None
        assert result.action.type == "wait"
        assert result.action.duration_ms == 2000


class TestDecisionRouterVLMCallsProperty:
    """vlm_calls 属性 — 透传 VLMEngine 的 vlm_calls 计数。"""

    def test_vlm_calls_delegates_to_vlm_engine(self) -> None:
        """vlm_calls 委托给 VLMEngine(状态机需要这个做预算检查)。"""
        rule_engine = MagicMock()
        vlm_engine = MagicMock()
        vlm_engine.vlm_calls = 2

        router = DecisionRouter(rule_engine=rule_engine, vlm_engine=vlm_engine)
        assert router.vlm_calls == 2


class TestDecisionRouterIsNoChange:
    """_is_no_change — 静态方法,判断两次规则结果是否无变化。"""

    def test_same_xpath_same_coords_is_no_change(self) -> None:
        """同 xpath + 同中心点 → no_change(返回 True)。"""
        a = _make_rule_match(x=100, y=200, xpath="//a")
        b = _make_rule_match(x=100, y=200, xpath="//a")
        assert DecisionRouter._is_no_change(b, a) is True

    def test_same_xpath_different_coords_not_no_change(self) -> None:
        """同 xpath 但坐标不同 → 不是 no_change(UI 移动了)。"""
        a = _make_rule_match(x=100, y=200, xpath="//a")
        b = _make_rule_match(x=150, y=250, xpath="//a")
        assert DecisionRouter._is_no_change(b, a) is False

    def test_different_xpath_not_no_change(self) -> None:
        """不同 xpath → 不是 no_change(命中不同元素)。"""
        a = _make_rule_match(xpath="//a")
        b = _make_rule_match(xpath="//b")
        assert DecisionRouter._is_no_change(b, a) is False

    def test_none_prev_returns_false(self) -> None:
        """prev=None → 不会是 no_change(第一次探测没有"前"可比)。"""
        a = _make_rule_match()
        assert DecisionRouter._is_no_change(a, None) is False
