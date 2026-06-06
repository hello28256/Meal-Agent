"""VLM 客户端（按 ADR 0004 §1）: Anthropic Messages API(官方 + 兼容服务如 MiniMax)。

设计:
- 图像预处理(短边 ≤ 1092px + JPEG q=80 + base64.standard_b64encode)在进程内完成,
  避免反复走存储。
- 强制 JSON: tool_choice 指定 emit_decision,工具带 strict=True + Pydantic schema。
- Prompt caching: system 块 + tool 定义都带 cache_control ephemeral 5m,跨订单复用。
  (Anthropic 兼容服务如 MiniMax 也支持 cache_control 字段,直接复用。)
- 自定义 base_url:通过 ``settings.anthropic_base_url`` 切到兼容服务(如 MiniMax),
  Anthropic SDK 会自动加 ``/v1/messages`` 后缀。空字符串 = 走 Anthropic 官方。
- 重试 3 次:网络抖动 / 5xx / 429(指数退避 1/2/4 秒)。
- 预算预检:发送请求前估算,超红线 #2 立刻 raise,不打 API。
"""

from __future__ import annotations

import base64
import io
from typing import Any

from anthropic import (
    APIConnectionError,
    APITimeoutError,
    AsyncAnthropic,
    InternalServerError,
    RateLimitError,
)
from loguru import logger
from PIL import Image
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from meal_agent.config import settings
from meal_agent.vlm.cost import (
    OrderBudget,
    TokenUsage,
    estimate_image_tokens,
)
from meal_agent.vlm.prompts import (
    EMIT_DECISION_TOOL,
    Decision,
    build_system_prompt,
)

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

_MAX_TOKENS = 512
_TEMPERATURE = 0.0
_IMAGE_MEDIA_TYPE = "image/jpeg"

# 重试目标:网络抖动 / 5xx / 429(4xx 业务错误不重试)
_RETRYABLE = (APIConnectionError, APITimeoutError, InternalServerError, RateLimitError)


# ---------------------------------------------------------------------------
# 图像预处理
# ---------------------------------------------------------------------------


def preprocess_screenshot(
    image_bytes: bytes,
    max_short_edge: int | None = None,
    jpeg_quality: int | None = None,
) -> bytes:
    """缩放到短边 ≤ max_short_edge,JPEG q=jpeg_quality,返回压缩后的 bytes。

    为什么不直接返回 base64 字符串?
    - 调用方需要原始 bytes 上传 / 落盘,base64 仅在 API 调用前一刻编码。
    - 解耦预处理与传输,便于单元测试只验证预处理。
    """
    max_short_edge = max_short_edge or settings.vlm_image_max_short_edge
    jpeg_quality = jpeg_quality or settings.vlm_jpeg_quality

    img = Image.open(io.BytesIO(image_bytes))
    if img.mode != "RGB":
        img = img.convert("RGB")
    w, h = img.size
    short_edge = min(w, h)
    if short_edge > max_short_edge:
        scale = max_short_edge / short_edge
        new_size = (max(1, round(w * scale)), max(1, round(h * scale)))
        img = img.resize(new_size, Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
    return buf.getvalue()


def encode_image_base64(image_bytes: bytes) -> str:
    """标准 base64 编码(Anthropic 要求 standard_b64encode,不要 urlsafe)。"""
    return base64.standard_b64encode(image_bytes).decode("ascii")


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


class VLMClient:
    """VLM 客户端 — 一次实例化对应一个订单,内部维护 OrderBudget。

    通过 ``settings.anthropic_base_url`` 切换 endpoint:
    - 空字符串(默认) → Anthropic 官方 https://api.anthropic.com
    - 非空(如 ``https://api.minimaxi.com/anthropic``) → 走兼容服务,SDK 自动加 /v1/messages
    """

    def __init__(
        self,
        budget: OrderBudget | None = None,
        model: str | None = None,
    ) -> None:
        client_kwargs: dict[str, Any] = {"api_key": settings.anthropic_api_key}
        if settings.anthropic_base_url:
            # 兼容服务走自定义 endpoint;Anthropic SDK 自动在 base_url 末尾拼 /v1/messages
            client_kwargs["base_url"] = settings.anthropic_base_url
        self._client = AsyncAnthropic(**client_kwargs)
        self._model = model or settings.vlm_model
        self._budget = budget or OrderBudget()

    @property
    def budget(self) -> OrderBudget:
        return self._budget

    @property
    def model(self) -> str:
        return self._model

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    async def decide(self, image_bytes: bytes, context: str) -> Decision:
        """根据截图 + 上下文,获取下一步决策。

        Args:
            image_bytes: 模拟器原始截图字节流(uiautomator2 出的 raw bytes)。
            context: 状态机产出的任务上下文(下一步目标、已完成步骤等)。

        Returns:
            校验通过的 Decision。

        Raises:
            BudgetExceededError: 单订单预算耗尽,调用方应触发用户接管。
            anthropic.APIError: API 调用失败(已重试 3 次仍失败)。
            ValueError: 模型输出不符合 schema(极少见,strict 模式应 0 概率)。
        """
        # 1. 图像预处理(同进程 CPU,几十毫秒)
        processed = preprocess_screenshot(image_bytes)
        image_b64 = encode_image_base64(processed)

        # 2. 预算预检(失败立刻抛,不浪费 API 调用)
        projected = self._estimate_cost_yuan()
        self._budget.check(projected)

        # 3. 构造请求
        user_content: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": _IMAGE_MEDIA_TYPE,
                    "data": image_b64,
                },
            },
            {"type": "text", "text": context},
        ]

        # 4. 重试调用
        response = await self._call_with_retry(user_content)

        # 5. 记录用量
        usage = TokenUsage.from_anthropic(response.usage)
        self._budget.record(usage, self._model)
        logger.debug(
            "[VLM] call={} tokens(in={} out={} cache_r={} cache_w={}) cost=¥{:.4f} total=¥{:.4f}/¥{:.3f}",
            self._budget.calls,
            usage.input_tokens,
            usage.output_tokens,
            usage.cache_read_tokens,
            usage.cache_write_tokens,
            usage.cost_yuan(self._model),
            self._budget.total_yuan,
            self._budget.cost_budget_yuan,
        )

        # 6. 解析 emit_decision tool_use input → Decision
        for block in response.content:
            if getattr(block, "type", None) == "tool_use" and block.name == "emit_decision":
                decision = Decision.model_validate(block.input)
                decision.require_action_fields()  # 业务必填校验
                return decision

        raise RuntimeError(
            f"VLM 未调用 emit_decision 工具, stop_reason={response.stop_reason}, "
            f"content_types={[getattr(b, 'type', None) for b in response.content]}"
        )

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    async def _call_with_retry(self, user_content: list[dict[str, Any]]) -> Any:
        # tenacity 的 AsyncRetrying + async for + with attempt 是官方推荐的 async 重试范式:
        # `with attempt:` 内 raise 会触发下一次重试,return 直接退出协程。
        retryer = AsyncRetrying(
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=1, min=1, max=8),
            retry=retry_if_exception_type(_RETRYABLE),
            reraise=True,
        )
        async for attempt in retryer:
            with attempt:
                return await self._client.messages.create(
                    model=self._model,
                    max_tokens=_MAX_TOKENS,
                    temperature=_TEMPERATURE,
                    system=build_system_prompt(),
                    tools=[EMIT_DECISION_TOOL],
                    tool_choice={"type": "tool", "name": "emit_decision"},
                    messages=[{"role": "user", "content": user_content}],
                )
        # 不可达: stop_after_attempt(3) 后 tenacity 会 re-raise,不会自然退出 for 循环。
        raise RuntimeError("unreachable: retry loop exited without return")

    def _estimate_cost_yuan(self) -> float:
        """最坏情况估算(用于预算预检)。

        - 图片按短边上限 1092px 计算(正方形近似)。
        - 系统提示 + tool schema 走 cache_read(同订单内 5m 命中)。
        - context 文本粗估 200 token 输入。
        - 输出按 max_tokens=512 上限。
        """
        image_tokens = estimate_image_tokens(settings.vlm_image_max_short_edge)
        projected = TokenUsage(
            input_tokens=200,  # context
            output_tokens=_MAX_TOKENS,
            cache_read_tokens=image_tokens + 1500,  # 图片 + 系统提示 + tool schema
        )
        return projected.cost_yuan(self._model)


__all__ = ["VLMClient", "preprocess_screenshot", "encode_image_base64"]
