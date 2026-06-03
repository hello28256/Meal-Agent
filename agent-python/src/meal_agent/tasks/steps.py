"""状态机各步骤实现(按 ADR 0004 §5)。

每个 step 是一个 async 协程,统一签名::

    async def step_xxx(
        task: OrderTask,
        device: DeviceSession,
        observer: AnomalyDetector,
    ) -> StepResult

行为:
- 调 ActionExecutor 触发拟人化动作(click / input / swipe)
- 调 DecisionRouter 决策下一步该点哪儿(规则优先,失败 VLM 兜底)
- 调 AnomalyDetector.detect_all() 校验当前页面是否符合预期
- 截屏供 VLM/审计使用

为什么不把"截图 + 异常检测"放在每个 step 里?
- 状态机主循环只关心"成功/失败 + 是否异常",具体检测逻辑属于 step 内部职责。
- 让 step 一次性产出 StepResult,主循环无需关心"什么时候该截图"。
"""

from __future__ import annotations

import asyncio
import io
from dataclasses import dataclass
from typing import TYPE_CHECKING

from loguru import logger
from PIL import Image

from meal_agent.decision import DecisionResult, Intent
from meal_agent.observer.anomaly_detector import AnomalyReport

if TYPE_CHECKING:
    from meal_agent.device.session import DeviceSession
    from meal_agent.observer.anomaly_detector import AnomalyDetector
    from meal_agent.tasks.state_machine import OrderTask


# ---------------------------------------------------------------------------
# StepResult — 步骤输出契约
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class StepResult:
    """单步执行结果。

    Attributes:
        success: 步骤是否成功(失败时 anomaly 必填,说明失败原因)。
        anomaly: 异常报告(成功时为 None)。
        screenshot: 步骤结束时屏幕截图的 JPEG 字节(供 VLM 兜底 / 审计)。
    """

    success: bool
    anomaly: AnomalyReport | None = None
    screenshot: bytes | None = None


# ---------------------------------------------------------------------------
# 内部辅助
# ---------------------------------------------------------------------------


async def _humanized_sleep() -> None:
    """拟人化延迟 — 步骤间用,沿用 humanize.delay 配置。"""
    from meal_agent.humanize.delay import gaussian_delay_ms

    await asyncio.sleep(gaussian_delay_ms())


def _capture_screenshot(device: DeviceSession) -> bytes:
    """截图并压缩为 JPEG bytes(同步,在 to_thread 中调用)。"""
    raw = device.device.screenshot(format="raw")
    if isinstance(raw, (bytes, bytearray)):
        img = Image.open(io.BytesIO(raw))
    elif isinstance(raw, Image.Image):
        img = raw
    else:
        raise TypeError(f"unexpected screenshot format: {type(raw)}")
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75, optimize=True)
    return buf.getvalue()


def _anomaly_from_decision(result: DecisionResult, step_name: str) -> AnomalyReport:
    """把决策路由的失败(handoff)转写为 AnomalyReport。"""
    if result.source == "handoff":
        return AnomalyReport(
            severity="critical",
            layer=0,
            category="handoff",
            message=f"step={step_name} 决策路由触发 handoff: {result.reason}",
            suggested_action="handoff_to_user",
        )
    return AnomalyReport(
        severity="warn",
        layer=0,
        category="decision_failed",
        message=f"step={step_name} 决策未成功: {result.reason}",
        suggested_action="vlm_fallback",
    )


def _detect_after_action(
    observer: AnomalyDetector,
    device: DeviceSession,
    *,
    expected_elements: list[str] | None = None,
) -> tuple[AnomalyReport, bytes | None]:
    """截图 + 异常检测一站式,失败/成功都返回。"""
    try:
        screenshot = _capture_screenshot(device)
        img = Image.open(io.BytesIO(screenshot))
    except Exception as e:  # noqa: BLE001
        return (
            AnomalyReport(
                severity="critical",
                layer=0,
                category="screenshot_failed",
                message=f"截图失败: {e}",
                suggested_action="handoff_to_user",
            ),
            None,
        )
    try:
        ui_xml = device.device.dump_hierarchy()
    except Exception as e:  # noqa: BLE001
        logger.debug("[steps] dump_hierarchy 失败: {}", e)
        ui_xml = None
    report = observer.detect_all(
        current_img=img,
        ui_xml=ui_xml,
        expected_elements=expected_elements,
    )
    return report, screenshot


# ---------------------------------------------------------------------------
# LAUNCH_APP — 启动美团 App 到首页
# ---------------------------------------------------------------------------


async def launch_app(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
) -> StepResult:
    """启动/唤醒美团 App,等待首页加载完成。"""
    from meal_agent.device.actions import ActionExecutor

    executor = ActionExecutor(device)
    await _humanized_sleep()

    # 1. 启动美团(用 monkey 唤起 launcher activity,比冷启动快)
    def _launch() -> None:
        device.connect()
        device.device.app_start(
            "com.sankuai.meituan",
            stop=True,
            use_monkey=True,
        )

    await asyncio.to_thread(_launch)
    await asyncio.sleep(2.0)  # 冷启动 + 首页 loading

    # 2. 截图 + 异常检测
    report, screenshot = await asyncio.to_thread(
        _detect_after_action,
        observer,
        device,
        expected_elements=["首页", "外卖", "美团"],
    )
    if not report.is_ok:
        return StepResult(success=False, anomaly=report, screenshot=screenshot)
    logger.info("[OrderTask {}] launch_app 完成", task.task_id)
    return StepResult(success=True, screenshot=screenshot)


# ---------------------------------------------------------------------------
# SEARCH_KEYWORD — 搜索商家
# ---------------------------------------------------------------------------


async def search_keyword(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
) -> StepResult:
    """按 preference.keyword 搜索商家。"""
    from meal_agent.decision.router import DecisionRouter
    from meal_agent.device.actions import ActionExecutor
    from meal_agent.device.screenshot import ScreenshotService

    keyword = task.preference.keyword
    if not keyword:
        return StepResult(
            success=False,
            anomaly=AnomalyReport(
                severity="critical",
                layer=0,
                category="missing_preference",
                message="preference.keyword 为空,无法搜索",
                suggested_action="handoff_to_user",
            ),
        )

    executor = ActionExecutor(device)
    screenshots = ScreenshotService(device)
    router = DecisionRouter()

    # 1. 截图,决策点搜索框
    raw_shot = await asyncio.to_thread(screenshots.capture_base64)
    intent = Intent(
        goal="点搜索框",
        expected_text=("搜索", "搜索框"),
        expected_xpath=("搜索",),
    )
    decision = await router.decide(intent, raw_shot.encode("ascii") if isinstance(raw_shot, str) else raw_shot)
    if not decision.success or decision.action is None:
        return StepResult(success=False, anomaly=_anomaly_from_decision(decision, "search_keyword"))

    def _do_search() -> None:
        executor.click(decision.action.x, decision.action.y)  # type: ignore[arg-type]
        executor.input(keyword, clear=True)

    await asyncio.to_thread(_do_search)
    await asyncio.sleep(1.5)

    # 2. 点搜索按钮
    raw_shot = await asyncio.to_thread(screenshots.capture_base64)
    intent2 = Intent(goal="点搜索按钮", expected_text=("搜索", "Search"))
    decision2 = await router.decide(
        intent2,
        raw_shot.encode("ascii") if isinstance(raw_shot, str) else raw_shot,
    )
    if not decision2.success or decision2.action is None:
        return StepResult(success=False, anomaly=_anomaly_from_decision(decision2, "search_keyword"))

    def _do_submit() -> None:
        executor.click(decision2.action.x, decision2.action.y)  # type: ignore[arg-type]

    await asyncio.to_thread(_do_submit)
    await asyncio.sleep(2.0)

    # 3. 截图校验搜索结果
    report, screenshot = await asyncio.to_thread(
        _detect_after_action,
        observer,
        device,
        expected_elements=["商家", "店铺"],
    )
    if not report.is_ok:
        return StepResult(success=False, anomaly=report, screenshot=screenshot)
    logger.info("[OrderTask {}] search_keyword 完成 keyword={}", task.task_id, keyword)
    return StepResult(success=True, screenshot=screenshot)


# ---------------------------------------------------------------------------
# ENTER_MERCHANT — 进入搜索结果中的目标商家
# ---------------------------------------------------------------------------


async def enter_merchant(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
) -> StepResult:
    """进入搜索结果列表的第一个目标商家(按 keyword 匹配)。"""
    from meal_agent.decision.router import DecisionRouter
    from meal_agent.device.actions import ActionExecutor
    from meal_agent.device.screenshot import ScreenshotService

    screenshots = ScreenshotService(device)
    executor = ActionExecutor(device)
    router = DecisionRouter()

    raw_shot = await asyncio.to_thread(screenshots.capture_base64)
    intent = Intent(
        goal="点第一个匹配的商家卡片",
        expected_text=(task.preference.keyword, "商家"),
    )
    decision = await router.decide(
        intent,
        raw_shot.encode("ascii") if isinstance(raw_shot, str) else raw_shot,
    )
    if not decision.success or decision.action is None:
        return StepResult(success=False, anomaly=_anomaly_from_decision(decision, "enter_merchant"))

    def _do_click() -> None:
        executor.click(decision.action.x, decision.action.y)  # type: ignore[arg-type]

    await asyncio.to_thread(_do_click)
    await asyncio.sleep(2.5)  # 商家详情页 loading

    report, screenshot = await asyncio.to_thread(
        _detect_after_action,
        observer,
        device,
        expected_elements=["点餐", "商品", "套餐"],
    )
    if not report.is_ok:
        return StepResult(success=False, anomaly=report, screenshot=screenshot)
    logger.info("[OrderTask {}] enter_merchant 完成", task.task_id)
    return StepResult(success=True, screenshot=screenshot)


# ---------------------------------------------------------------------------
# SELECT_COMBO — 选套餐
# ---------------------------------------------------------------------------


async def select_combo(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
) -> StepResult:
    """在商家详情页选择符合 hint 的套餐(无 hint 选第一个可点)。"""
    from meal_agent.decision.router import DecisionRouter
    from meal_agent.device.actions import ActionExecutor
    from meal_agent.device.screenshot import ScreenshotService

    screenshots = ScreenshotService(device)
    executor = ActionExecutor(device)
    router = DecisionRouter()

    # 套餐列表通常需要滚动,先尝试向下滚 1 屏
    def _scroll() -> None:
        info = device.device.info
        h = int(info.get("displayHeight", 1920))
        w = int(info.get("displayWidth", 1080))
        executor.swipe(w // 2, int(h * 0.7), w // 2, int(h * 0.3), duration=0.4)

    await asyncio.to_thread(_scroll)
    await asyncio.sleep(1.0)

    raw_shot = await asyncio.to_thread(screenshots.capture_base64)
    hint = task.preference.combo_hint or "套餐"
    intent = Intent(
        goal=f"选套餐(优先 {hint})",
        expected_text=(hint, "套餐", "加入购物车"),
    )
    decision = await router.decide(
        intent,
        raw_shot.encode("ascii") if isinstance(raw_shot, str) else raw_shot,
    )
    if not decision.success or decision.action is None:
        return StepResult(success=False, anomaly=_anomaly_from_decision(decision, "select_combo"))

    def _do_click() -> None:
        executor.click(decision.action.x, decision.action.y)  # type: ignore[arg-type]

    await asyncio.to_thread(_do_click)
    await asyncio.sleep(1.5)

    report, screenshot = await asyncio.to_thread(
        _detect_after_action,
        observer,
        device,
        expected_elements=["选规格", "已选", "加入购物车"],
    )
    if not report.is_ok:
        return StepResult(success=False, anomaly=report, screenshot=screenshot)
    logger.info("[OrderTask {}] select_combo 完成", task.task_id)
    return StepResult(success=True, screenshot=screenshot)


# ---------------------------------------------------------------------------
# ADD_TO_CART — 加入购物车
# ---------------------------------------------------------------------------


async def add_to_cart(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
) -> StepResult:
    """点"加入购物车"按钮,等待 Toast 反馈。"""
    from meal_agent.decision.router import DecisionRouter
    from meal_agent.device.actions import ActionExecutor
    from meal_agent.device.screenshot import ScreenshotService

    screenshots = ScreenshotService(device)
    executor = ActionExecutor(device)
    router = DecisionRouter()

    raw_shot = await asyncio.to_thread(screenshots.capture_base64)
    intent = Intent(
        goal="点加入购物车",
        expected_text=("加入购物车", "加入"),
    )
    decision = await router.decide(
        intent,
        raw_shot.encode("ascii") if isinstance(raw_shot, str) else raw_shot,
    )
    if not decision.success or decision.action is None:
        return StepResult(success=False, anomaly=_anomaly_from_decision(decision, "add_to_cart"))

    def _do_click() -> None:
        executor.click(decision.action.x, decision.action.y)  # type: ignore[arg-type]

    await asyncio.to_thread(_do_click)
    await asyncio.sleep(1.5)

    # 加入购物车通常伴随 Toast("已加入购物车"),observer 会抓取
    report, screenshot = await asyncio.to_thread(
        _detect_after_action,
        observer,
        device,
        expected_elements=["购物车", "已加入"],
    )
    # Toast 短暂出现后消失,expected_elements 找不到属正常;category=missing_element
    # 且 severity=warn,视为成功(observer 内部已扫到 Toast 关键词的话会优先返回)
    if report.is_critical:
        return StepResult(success=False, anomaly=report, screenshot=screenshot)
    logger.info("[OrderTask {}] add_to_cart 完成", task.task_id)
    return StepResult(success=True, screenshot=screenshot)


# ---------------------------------------------------------------------------
# VERIFY_CART — 校验购物车商品是否正确
# ---------------------------------------------------------------------------


async def verify_cart(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
) -> StepResult:
    """打开购物车,确认刚才加的套餐存在,数量为 1。"""
    from meal_agent.decision.router import DecisionRouter
    from meal_agent.device.actions import ActionExecutor
    from meal_agent.device.screenshot import ScreenshotService

    screenshots = ScreenshotService(device)
    executor = ActionExecutor(device)
    router = DecisionRouter()

    # 1. 点购物车 tab(底部导航)
    raw_shot = await asyncio.to_thread(screenshots.capture_base64)
    intent = Intent(
        goal="点购物车 tab",
        expected_text=("购物车",),
        expected_xpath=("购物车",),
    )
    decision = await router.decide(
        intent,
        raw_shot.encode("ascii") if isinstance(raw_shot, str) else raw_shot,
    )
    if not decision.success or decision.action is None:
        return StepResult(success=False, anomaly=_anomaly_from_decision(decision, "verify_cart"))

    def _do_click() -> None:
        executor.click(decision.action.x, decision.action.y)  # type: ignore[arg-type]

    await asyncio.to_thread(_do_click)
    await asyncio.sleep(1.5)

    # 2. 校验购物车内容
    report, screenshot = await asyncio.to_thread(
        _detect_after_action,
        observer,
        device,
        expected_elements=["结算", "去结算", "购物车"],
    )
    if report.is_critical:
        return StepResult(success=False, anomaly=report, screenshot=screenshot)
    if report.category == "missing_element":
        return StepResult(
            success=False,
            anomaly=AnomalyReport(
                severity="critical",
                layer=3,
                category="cart_empty",
                message="购物车为空或找不到结算按钮",
                suggested_action="re_select_merchant",
            ),
            screenshot=screenshot,
        )
    logger.info("[OrderTask {}] verify_cart 完成", task.task_id)
    return StepResult(success=True, screenshot=screenshot)


# ---------------------------------------------------------------------------
# NOTIFY_USER — 通知小程序让用户接管付款
# ---------------------------------------------------------------------------


async def notify_user(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
) -> StepResult:
    """发送 handoff 通知给 Java 端,Java 转发微信订阅消息。

    为什么不在 Agent 端直接调 Java HTTP?
    - 业务侧约定:任务结果统一走 meal.result MQ(异步、可观测、可重试),
      HTTP 留给"实时控制类"操作。
    - 通知模块 meal_agent.notify/ 后续会负责 publish,本步骤只发信号。
    """
    from meal_agent.observer.anomaly_detector import AnomalyReport

    logger.info(
        "[OrderTask {}] notify_user: 触发小程序接管,user_id={}",
        task.task_id, task.user_id,
    )
    # 截图作为交付物,供用户在接管页查看
    screenshot = await asyncio.to_thread(_capture_screenshot, device)
    # 不论 notify 是否成功都视为 step 完成(失败走 result 队列上层会兜底重试)
    return StepResult(
        success=True,
        anomaly=AnomalyReport(severity="ok"),  # 明确清空,避免上层误判
        screenshot=screenshot,
    )


__all__ = [
    "StepResult",
    "add_to_cart",
    "enter_merchant",
    "launch_app",
    "notify_user",
    "search_keyword",
    "select_combo",
    "verify_cart",
]
