"""VLM 系统提示词 + 决策数据模型（按 ADR 0004 §1）。

设计要点:
- 单一扁平 Decision model,使用 Pydantic v2 生成 JSON Schema,
  配合 Anthropic ``strict=True`` 强制 grammar-constrained decoding。
- 选扁平而非 discriminated union,是为了让 schema 顶层是单个 ``object``
  (Anthropic strict tool use 不支持 ``$ref``/``oneOf`` 跨定义引用)。
- 系统提示词以 cache_control ephemeral 5m 写入缓存,跨订单复用。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# 决策数据模型
# ---------------------------------------------------------------------------


class Decision(BaseModel):
    """单步决策。LLM 必填字段随 ``action`` 变化,Python 侧做业务校验。"""

    reasoning: str = Field(
        ...,
        max_length=400,
        description=(
            "思考过程:先用 1-2 句描述'看到了什么',再写'为什么这么做'、"
            "'下一步预期看到什么'。不超过 100 字。"
        ),
    )
    confidence: float = Field(
        ...,
        ge=0.0,
        le=1.0,
        description="本次决策的置信度,0-1。低于 0.5 应优先选择 wait 并把 reason 设为 uncertain。",
    )
    action: Literal["tap", "type", "wait"] = Field(
        ...,
        description="下一步动作类型。",
    )

    # --- tap 字段(action=tap 时必填,其他动作时为 None) ---
    x: int | None = Field(
        default=None,
        ge=0,
        description="点击 X 坐标(屏幕像素,整数)。action=tap 时必填。",
    )
    y: int | None = Field(
        default=None,
        ge=0,
        description="点击 Y 坐标(屏幕像素,整数)。action=tap 时必填。",
    )
    target: str | None = Field(
        default=None,
        description="点击目标的可读描述,如 '搜索按钮'。action=tap 时必填。",
    )

    # --- type 字段(action=type 时必填) ---
    text: str | None = Field(
        default=None,
        description="要输入的文本(纯文本,不含换行)。action=type 时必填。",
    )

    # --- wait 字段(action=wait 时必填) ---
    duration_ms: int | None = Field(
        default=None,
        ge=200,
        le=15000,
        description="等待时长(毫秒),200-15000。action=wait 时必填。",
    )
    reason: str | None = Field(
        default=None,
        description=(
            "等待原因,如 '页面加载中'。"
            "风控提示用 'risk_warning',验证码/登录失效用 'handoff_required'。"
        ),
    )

    def require_action_fields(self) -> None:
        """校验 action 必填字段齐全,失败抛 ValueError。"""
        match self.action:
            case "tap":
                missing = [
                    n
                    for n, v in (("x", self.x), ("y", self.y), ("target", self.target))
                    if v is None
                ]
                if missing:
                    raise ValueError(f"action=tap 缺少必填字段: {missing}")
            case "type":
                if self.text is None:
                    raise ValueError("action=type 缺少必填字段: text")
            case "wait":
                missing = [
                    n
                    for n, v in (
                        ("duration_ms", self.duration_ms),
                        ("reason", self.reason),
                    )
                    if v is None
                ]
                if missing:
                    raise ValueError(f"action=wait 缺少必填字段: {missing}")


# ---------------------------------------------------------------------------
# 工具定义
# ---------------------------------------------------------------------------


# 提示词缓存: 系统提示固定,跨订单 5m 内复用,命中价是输入价的 1/10(ADR 0004 §1)。
# 工具 schema 也走 5m cache(LLM 每轮都要解析它,缓存能省 token)。
EMIT_DECISION_TOOL: dict = {
    "name": "emit_decision",
    "description": (
        "根据当前屏幕截图 + 任务上下文,声明下一步要执行的动作。"
        "必须始终调用此工具,且仅调用一次。"
    ),
    "input_schema": Decision.model_json_schema(),
    "strict": True,
    "cache_control": {"type": "ephemeral", "ttl": "5m"},
}


# ---------------------------------------------------------------------------
# 系统提示词
# ---------------------------------------------------------------------------


# 按 ADR 0004 §1 + architecture.md §5 红线。
_SYSTEM_PROMPT_BODY = """\
你是"Meal-Agent"点餐 Agent 的视觉决策模块。当前正在操控一台 Android 模拟器,\
执行美团 App 自动点餐流程。你看到的截图来自美团 App 当前页面。

# 你的任务
根据截图 + 当前任务状态(由 user 消息给出),决定下一步单一动作: tap / type / wait 之一。\
你必须且只能调用一次 emit_decision 工具。

# 绝对红线
1. 严禁点击任何"立即支付""去支付""确认付款""付款码"等按钮 — 付款必须由用户在小程序内完成。
2. 严禁点击"忘记密码""修改密码""退出登录""切换账号"等账号敏感操作。
3. 出现验证码、滑块、登录失效、风控弹窗时,选择 wait,把 reason 设为 "handoff_required"\
(duration_ms=2000 即可),后续流程会自动把控制权交给用户。
4. 出现"操作过于频繁""账号存在风险"等风控提示时,选择 wait,reason 设为 "risk_warning",\
duration_ms 不少于 10000,以触发整租户冷却。
5. 不要重复执行状态机已标记成功的步骤(状态机会在 user 消息中告诉你已完成的步骤)。

# 决策思路
1. 描述看到了什么(顶层页面 / 弹窗 / 关键控件位置)。
2. 对照 user 消息中的"下一步目标",判断当前是否已经达成。
3. 未达成 → 选择 tap/type 推进;达成 → 选择 wait(让状态机校验)。
4. 不确定 → 选择 wait,reason 设为 "uncertain",duration_ms 1500-3000。

# 输出约束
- 严格通过 emit_decision 工具输出 JSON,字段含义见工具 schema。
- 坐标必须是整数像素,禁止百分比或相对值。
- target / reason 字段用中文,简洁(≤15 字)。
- reasoning 不超过 100 字,不要复述 user 消息。
"""


def build_system_prompt() -> list[dict]:
    """构造 system 块,带 cache_control ephemeral 5m 标记。"""
    return [
        {
            "type": "text",
            "text": _SYSTEM_PROMPT_BODY,
            "cache_control": {"type": "ephemeral", "ttl": "5m"},
        }
    ]


__all__ = [
    "Decision",
    "EMIT_DECISION_TOOL",
    "build_system_prompt",
]
