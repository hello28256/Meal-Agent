"""VLM 决策模块（按 ADR 0004 §1）。

对外暴露:
- VLMClient — 异步 VLM 客户端,一次实例对应一个订单。
- Decision — 单步决策 Pydantic 模型。
- OrderBudget / TokenUsage / BudgetExceededError — 预算控制。
- preprocess_screenshot / encode_image_base64 — 图像预处理(供测试/复用)。
"""

from meal_agent.vlm.client import (
    VLMClient,
    encode_image_base64,
    preprocess_screenshot,
)
from meal_agent.vlm.cost import (
    BudgetExceededError,
    OrderBudget,
    TokenUsage,
    estimate_image_tokens,
)
from meal_agent.vlm.prompts import (
    EMIT_DECISION_TOOL,
    Decision,
    build_system_prompt,
)

__all__ = [
    "BudgetExceededError",
    "Decision",
    "EMIT_DECISION_TOOL",
    "OrderBudget",
    "TokenUsage",
    "VLMClient",
    "build_system_prompt",
    "encode_image_base64",
    "estimate_image_tokens",
    "preprocess_screenshot",
]
