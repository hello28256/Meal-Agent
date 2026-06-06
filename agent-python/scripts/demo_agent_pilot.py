"""
端到端 demo：验证 Agent 操控能力
1. uiautomator2 连模拟器
2. 打开 Chrome 加载 example.com
3. 截图
4. 调 VLM（Anthropic Claude Sonnet）分析屏幕
5. 输出 VLM 的判断

证明链路：模拟器 → ADB → uiautomator2 → 截图 → VLM 视觉决策 → 文本输出
"""
from __future__ import annotations

import base64
import io
import sys
import time
from pathlib import Path

import uiautomator2 as u2
from loguru import logger
from PIL import Image

# 用 Anthropic SDK
try:
    from anthropic import AsyncAnthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False

from meal_agent.config import settings

SERIAL = "emulator-5554"
TARGET_URL = "https://example.com"


def main() -> int:
    logger.info("=== Meal-Agent Pilot Demo ===")
    logger.info(f"Serial: {SERIAL}")
    logger.info(f"Target: {TARGET_URL}")

    # 1. 连设备
    logger.info("[1/5] 连接模拟器...")
    d = u2.connect(SERIAL)
    info = d.info
    logger.info(f"  ✓ Connected: {info.get('productName')}")
    logger.info(f"  ✓ Screen: {d.window_size()}")

    # 2. 打开 Chrome
    logger.info("[2/5] 打开 Chrome...")
    d.app_start("com.android.chrome", stop=True)
    time.sleep(3)
    pkg = d.app_current()
    logger.info(f"  ✓ Current: {pkg.get('package')}")

    # 3. 导航到 example.com
    logger.info(f"[3/5] 导航到 {TARGET_URL}...")
    # Chrome 用 intent 或 shell input
    d.shell(f'am start -a android.intent.action.VIEW -d {TARGET_URL}')
    time.sleep(5)

    # 4. 截图
    logger.info("[4/5] 截图...")
    img = d.screenshot()
    logger.info(f"  ✓ Screenshot: {img.size}, mode={img.mode}")

    # 压缩到 1092px 短边 (按 ADR 0004 §1)
    w, h = img.size
    scale = min(1.0, settings.vlm_image_max_short_edge / min(w, h))
    if scale < 1.0:
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=settings.vlm_jpeg_quality)
    jpeg_bytes = buf.getvalue()
    b64 = base64.standard_b64encode(jpeg_bytes).decode()
    logger.info(f"  ✓ JPEG: {len(jpeg_bytes)/1024:.1f} KB (短边 {min(img.size)}px)")

    # 保存一张到磁盘方便查看
    out = Path("/tmp/meal_agent_demo_screenshot.jpg")
    img.save(out, format="JPEG", quality=85)
    logger.info(f"  ✓ Saved: {out}")

    # 5. VLM 分析
    if not ANTHROPIC_AVAILABLE:
        logger.warning("anthropic SDK 不可用, 跳过 VLM 步骤")
        return 0

    if not settings.anthropic_api_key:
        logger.warning("ANTHROPIC_API_KEY 未设, 跳过 VLM 步骤")
        return 0

    logger.info("[5/5] VLM 视觉分析...")
    import asyncio

    async def call_vlm() -> str:
        client = AsyncAnthropic(api_key=settings.anthropic_api_key)
        try:
            resp = await client.messages.create(
                model=settings.vlm_model,
                max_tokens=512,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": "image/jpeg",
                                    "data": b64,
                                },
                            },
                            {
                                "type": "text",
                                "text": "你看到的是 Android 模拟器屏幕截图。请简短描述: 1) 当前显示的是什么页面 2) 页面主要内容 3) 是否有可点击的关键元素。用中文回答, 不超过 100 字。",
                            },
                        ],
                    }
                ],
            )
            # 提取文本
            text_blocks = [b for b in resp.content if b.type == "text"]
            usage = resp.usage
            logger.info(
                f"  ✓ VLM: model={resp.model}, in={usage.input_tokens}t, out={usage.output_tokens}t"
            )
            return "\n".join(b.text for b in text_blocks)
        finally:
            await client.close()

    vlm_output = asyncio.run(call_vlm())
    print("\n" + "=" * 60)
    print("VLM 输出:")
    print("=" * 60)
    print(vlm_output)
    print("=" * 60)

    return 0


if __name__ == "__main__":
    sys.exit(main())
