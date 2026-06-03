"""决策模块(按 ADR 0004 §3) — 分层决策引擎: 规则 → VLM → handoff。

三层结构:
1. RuleEngine: 用 uiautomator2 探测 UI,按 XPath/text 模板匹配(快/省)。
2. VLMEngine: 包装 VLMClient,加调用次数和成本控制(架构红线 #2)。
3. DecisionRouter: 先试规则 2 次(no_change 触发 retry),失败再 VLM 1 次,失败 handoff。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

__all__ = [
    "Action",
    "DecisionResult",
    "DecisionRouter",
    "HandoffRequired",
    "Intent",
    "RuleEngine",
    "RuleMatch",
    "VLMEngine",
]


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Action:
    """单步动作。``type`` 决定其余字段的语义,与 VLM Decision 对齐。"""

    type: Literal["tap", "type", "wait"]
    x: int | None = None
    y: int | None = None
    target: str | None = None
    text: str | None = None
    duration_ms: int | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class DecisionResult:
    """统一决策结果。``success=False`` + ``source="handoff"`` 表示需用户接管。"""

    success: bool
    action: Action | None
    confidence: float
    source: Literal["rule", "vlm", "handoff"]
    reasoning: str = ""


@dataclass(frozen=True, slots=True)
class Intent:
    """状态机产出的本步意图(供规则层 + VLM 层共用)。"""

    goal: str
    expected_text: tuple[str, ...] = ()
    expected_xpath: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RuleMatch:
    """规则层命中结果。``bounds`` 为 (x1, y1, x2, y2),``(x, y)`` 是中心点。"""

    xpath: str
    text: str | None
    x: int
    y: int
    bounds: tuple[int, int, int, int]


class HandoffRequired(Exception):  # noqa: N818 - 按 ADR 0004 / spec 命名,不加 Error 后缀
    """规则 + VLM 都无法决策,需用户接管(验证码/风控/未知 UI 改版/预算耗尽)。"""


# ---------------------------------------------------------------------------
# 引擎(数据模型定义之后再 import,避免子模块反向 import 未定义符号)
# ---------------------------------------------------------------------------

from meal_agent.decision.router import DecisionRouter  # noqa: E402
from meal_agent.decision.rule_engine import RuleEngine  # noqa: E402
from meal_agent.decision.vlm_engine import VLMEngine  # noqa: E402
