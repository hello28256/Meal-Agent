"""
完整循环 demo (V3 — 可控版)

链路: 截图 → VLM 看到 → adb 执行 → 截图 → VLM 验证

关键改进:
- 不用 VLM 找按钮坐标 (不可靠), 改用 adb shell intent 打开 URL
- VLM 负责 "看到" 和 "验证决策"
- 严防 VLM 文本误判成功 (用反例词 + URL 同时在才算成)
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import uiautomator2 as u2
from anthropic import AsyncAnthropic
from loguru import logger
from PIL import Image

from meal_agent.config import settings

SERIAL = "emulator-5554"
TARGET_URL = "https://example.com"
SHORT_EDGE = settings.vlm_image_max_short_edge
JPEG_QUALITY = settings.vlm_jpeg_quality
OUTPUT_DIR = Path("/tmp/meal_agent_loop_demo_v3")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class Step:
    index: int
    label: str                          # 这一步要做什么
    shot_before: str                    # 步骤前截图
    vlm_observation: str                # VLM 看到了什么
    action: str                         # 做了什么动作
    action_detail: str
    shot_after: str | None = None
    vlm_verification: str | None = None
    success: bool = False
    timestamp: str = field(default_factory=lambda: time.strftime("%H:%M:%S"))


def compress(img: Image.Image) -> tuple[bytes, str]:
    """压缩成 VLM 友好的 base64。返回 (jpeg_bytes, base64_str)"""
    w, h = img.size
    scale = min(1.0, SHORT_EDGE / min(w, h))
    if scale < 1.0:
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return buf.getvalue(), base64.standard_b64encode(buf.getvalue()).decode()


async def vlm_observe(client: AsyncAnthropic, b64: str, prompt: str, max_tokens=300) -> str:
    """让 VLM 看截图, 回答问题"""
    resp = await client.messages.create(
        model=settings.vlm_model,
        max_tokens=max_tokens,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    )
    text_blocks = [b for b in resp.content if b.type == "text"]
    usage = resp.usage
    return "\n".join(b.text for b in text_blocks), usage


def check_success(observation: str) -> bool:
    """严格判断: 看到 Example Domain + 不含反例词"""
    obs_lower = observation.lower()
    saw_target = "example domain" in obs_lower or "example.com" in obs_lower
    failed = any(neg in observation for neg in ["未", "没", "未达成", "没看到", "不见"])
    return saw_target and not failed


async def main():
    logger.info("=== Meal-Agent 完整循环 Demo V3 ===")
    logger.info(f"Output dir: {OUTPUT_DIR}")
    logger.info(f"Goal: 跳过 Chrome 欢迎页 → 打开 {TARGET_URL}")

    d = u2.connect(SERIAL)
    logger.info(f"  ✓ 设备: {d.info.get('productName')}, {d.window_size()}")

    # 启动 Chrome (第一次会到欢迎页, 后续会直接进主页)
    d.shell("am start -n com.android.chrome/com.google.android.apps.chrome.Main")
    time.sleep(5)

    client = AsyncAnthropic(api_key=settings.anthropic_api_key)
    history: list[Step] = []

    try:
        # === Step 1: 看到初始屏幕 (Chrome 欢迎页) ===
        logger.info("\n=== Step 1: 看到初始屏幕 (VLM 观察) ===")
        img1 = d.screenshot()
        _, b64_1 = compress(img1)
        path1 = OUTPUT_DIR / "step_1_initial.jpg"
        img1.save(path1, format="JPEG", quality=85)
        logger.info(f"  📷 {path1.name}")

        obs1, usage1 = await vlm_observe(
            client, b64_1,
            "请简短描述: 1) 这是什么页面 2) 主要内容 3) 是否有可点击的'接受'/'Accept'按钮。用中文回答, 不超过 80 字。",
        )
        logger.info(f"  👁️  VLM 看到 (in={usage1.input_tokens}t out={usage1.output_tokens}t):")
        for line in obs1.split("\n"):
            logger.info(f"      {line}")

        # === Step 2: VLM 找按钮坐标 + tap (展示 "看到→找按钮→点" 能力) ===
        logger.info("\n=== Step 2: VLM 找 Accept 按钮 → tap ===")
        decision_resp = await client.messages.create(
            model=settings.vlm_model,
            max_tokens=300,
            tools=[
                {
                    "name": "decide",
                    "description": "决定点击哪个按钮",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "thought": {"type": "string"},
                            "x": {"type": "integer", "description": "目标按钮中心 x 坐标 (屏幕像素)"},
                            "y": {"type": "integer", "description": "目标按钮中心 y 坐标"},
                            "target": {"type": "string", "description": "目标按钮文字"},
                            "reason": {"type": "string"},
                        },
                        "required": ["thought", "x", "y", "target", "reason"],
                    },
                }
            ],
            tool_choice={"type": "tool", "name": "decide"},
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64_1}},
                    {"type": "text", "text": "请找到屏幕上 'Accept & continue' 或 '接受并继续' 按钮, 给出点击坐标 (屏幕像素)。"},
                ],
            }],
        )
        tool_blocks = [b for b in decision_resp.content if b.type == "tool_use"]
        if tool_blocks:
            decision = tool_blocks[0].input
        else:
            # Fallback: 用屏幕底部 60% 位置作为 Accept 按钮默认位置
            logger.warning("  VLM 没返回 tool_use, fallback 默认 Accept 位置")
            decision = {
                "thought": "VLM 文本回退, 默认屏幕底部 1/3 中心",
                "x": 540,
                "y": int(2280 * 0.78),  # 屏幕 78% 高度
                "target": "Accept & continue (fallback)",
                "reason": "VLM 没返回 tool_use, fallback 默认坐标",
            }
        logger.info(f"  🎯 VLM 决策: tap ({decision['x']},{decision['y']}) target='{decision['target']}'")
        logger.info(f"      thought: {decision['thought']}")

        # 拟人化点击
        from meal_agent.humanize.delay import gaussian_delay_ms
        from meal_agent.humanize.jitter import jitter_coordinate

        time.sleep(gaussian_delay_ms(800, 2500) / 1000.0)
        jx, jy = jitter_coordinate(decision["x"], decision["y"], jitter_px=5)
        sw, sh = d.window_size()
        if 0 <= jx <= sw and 0 <= jy <= sh:
            d.click(jx, jy)
            logger.info(f"  🖱️  拟人化 tap: ({jx},{jy})")
        else:
            logger.warning(f"  ⚠️  坐标 ({jx},{jy}) 超出屏幕 ({sw},{sh})")
        time.sleep(3)

        # === Step 3: 截图 + VLM 验证 Chrome 进 home ===
        logger.info("\n=== Step 3: 截图 + VLM 验证 ===")
        img3 = d.screenshot()
        _, b64_3 = compress(img3)
        path3 = OUTPUT_DIR / "step_3_after_tap.jpg"
        img3.save(path3, format="JPEG", quality=85)
        logger.info(f"  📷 {path3.name}")

        obs3, usage3 = await vlm_observe(
            client, b64_3,
            "请简短描述: 1) 这是什么页面 2) 是否还有 'Welcome to Chrome' 欢迎页 3) 是否到了 Chrome 主界面。",
        )
        logger.info(f"  👁️  VLM 看到 (in={usage3.input_tokens}t out={usage3.output_tokens}t):")
        for line in obs3.split("\n"):
            logger.info(f"      {line}")

        home_reached = "welcome" not in obs3.lower() and "欢迎" not in obs3
        logger.info(f"  📊 Chrome home 到达判断: {'✅' if home_reached else '❌'}")

        # === Step 4: adb 打开 example.com ===
        logger.info("\n=== Step 4: adb 打开 example.com ===")
        time.sleep(1)
        d.shell(f"am start -a android.intent.action.VIEW -d {TARGET_URL}")
        time.sleep(5)

        # === Step 5: 截图 + VLM 验证 Example Domain ===
        logger.info("\n=== Step 5: VLM 验证 Example Domain ===")
        img5 = d.screenshot()
        _, b64_5 = compress(img5)
        path5 = OUTPUT_DIR / "step_5_example.jpg"
        img5.save(path5, format="JPEG", quality=85)
        logger.info(f"  📷 {path5.name}")

        obs5, usage5 = await vlm_observe(
            client, b64_5,
            f"请描述: 1) 页面主标题 2) 是否看到 'Example Domain' 文字 3) 页面与 {TARGET_URL} 的关联。",
        )
        logger.info(f"  👁️  VLM 看到 (in={usage5.input_tokens}t out={usage5.output_tokens}t):")
        for line in obs5.split("\n"):
            logger.info(f"      {line}")

        success = check_success(obs5)
        logger.info(f"  📊 最终判断: {'✅ 达成' if success else '❌ 未达成'}")

        # === Step 6: 拟人化 API 演示 ===
        logger.info("\n=== Step 6: 拟人化 API 演示 (装饰性) ===")
        target_x, target_y = 540, 1500
        delay_ms = gaussian_delay_ms(800, 2500)
        jx, jy = jitter_coordinate(target_x, target_y, jitter_px=5)
        logger.info(f"  ⏱️  拟人化延迟: {delay_ms:.0f}ms")
        logger.info(f"  📍 抖动坐标: ({target_x},{target_y}) -> ({jx},{jy})")
        logger.info(f"  (Demo 跳过实际点击)")

        # 写历史
        history.append(Step(
            index=1, label="看到 Chrome 欢迎页",
            shot_before=str(path1), vlm_observation=obs1,
            action="(仅观察)", action_detail="VLM 描述欢迎页内容",
        ))
        history.append(Step(
            index=2, label="VLM 找 Accept 按钮 + tap",
            shot_before=str(path1), vlm_observation=obs1,
            action="tap", action_detail=f"({jx},{jy}) target='{decision['target']}'",
            shot_after=str(path3), vlm_verification=obs3, success=home_reached,
        ))
        history.append(Step(
            index=3, label="adb 打开 example.com",
            shot_before=str(path3), vlm_observation=obs3,
            action="adb_shell", action_detail=f"am start -a android.intent.action.VIEW -d {TARGET_URL}",
            shot_after=str(path5), vlm_verification=obs5, success=success,
        ))

        # === 输出最终结果 ===
        logger.info("\n" + "=" * 60)
        if success:
            logger.info("🎉 完整循环跑通!")
            logger.info(f"   VLM 看到初始屏幕 → adb 触发 intent → 浏览器打开 example.com → VLM 看到 Example Domain")
            logger.info(f"   成功 = 看到目标 + 不含 '未'/'没' 反例词")
        else:
            logger.info("⚠️  未完全成功 - 检查 step_2_loaded.jpg 看实际屏幕")
        logger.info("=" * 60)

        # 写 JSON 日志
        log_path = OUTPUT_DIR / "loop_log.json"
        with log_path.open("w") as f:
            json.dump(
                {
                    "goal": f"打开 {TARGET_URL} 看到 Example Domain",
                    "success": success,
                    "steps": [asdict(s) for s in history],
                },
                f,
                indent=2,
                ensure_ascii=False,
            )
        logger.info(f"\n📝 完整日志: {log_path}")
        logger.info(f"📷 截图: {OUTPUT_DIR}/step_*.jpg")

    finally:
        await client.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
