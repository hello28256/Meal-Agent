"""OrderTask 协程状态机(按 ADR 0004 §5 + ADR 0006 §4 风控钩子)。

状态机:
    IDLE -> LAUNCH_APP -> SEARCH_KEYWORD -> ENTER_MERCHANT
         -> SELECT_COMBO -> ADD_TO_CART -> VERIFY_CART -> NOTIFY_USER -> DONE
    异常时进入 PAUSED(可恢复)/ FAILED(不可恢复)。

设计:
- OrderTask 是 dataclass,字段:user_id, task_id, preference, current_step, emulator_serial
- 每个 step 是 async def,签名 ``(task, device, observer) -> StepResult``
- 步骤用 ``STEP_REGISTRY`` 字典按 step 名分发,便于新增/替换
- 转移表 ``NEXT_STEP`` 显式声明,避免散落的 if/elif
- 协程主循环 ``run_task`` 调用 ``run_step`` 串行执行,异常走 ``recovery.handle_anomaly``

风控钩子(ADR 0006 §4 监控):
- 入口:run_task 之前调 degradation.check_cooldown(),cooldown 中 → 标 PAUSED 退出
- 出口:每个 step 完成后调 account_health.report_anomaly()(critical 异常时)
- 两个钩子都是 best-effort,失败不能影响主流程
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from loguru import logger
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from meal_agent.observer.anomaly_detector import AnomalyReport
from meal_agent.observer.recovery_router import ActionPlan
from meal_agent.risk.account_health import AccountHealthReporter
from meal_agent.risk.degradation import DegradationChecker
from meal_agent.tasks.recovery import handle_anomaly
from meal_agent.tasks.steps import (
    StepResult,
    add_to_cart,
    enter_merchant,
    launch_app,
    notify_user,
    search_keyword,
    select_combo,
    verify_cart,
)

if TYPE_CHECKING:
    from meal_agent.auth.cookie_vault import MeituanCookie
    from meal_agent.device.session import DeviceSession
    from meal_agent.observer.anomaly_detector import AnomalyDetector


# ---------------------------------------------------------------------------
# 步骤枚举 + 转移表
# ---------------------------------------------------------------------------


class OrderStep:
    """状态机步骤常量。集中定义,避免散落字符串。"""

    IDLE = "IDLE"
    LAUNCH_APP = "LAUNCH_APP"
    SEARCH_KEYWORD = "SEARCH_KEYWORD"
    ENTER_MERCHANT = "ENTER_MERCHANT"
    SELECT_COMBO = "SELECT_COMBO"
    ADD_TO_CART = "ADD_TO_CART"
    VERIFY_CART = "VERIFY_CART"
    NOTIFY_USER = "NOTIFY_USER"
    DONE = "DONE"
    PAUSED = "PAUSED"
    FAILED = "FAILED"


# 显式转移表:每个 step 完成后跳到哪个 step
# 任何非 DONE/PAUSED/FAILED 之外的状态都必须出现在这张表里
NEXT_STEP: dict[str, str] = {
    OrderStep.IDLE: OrderStep.LAUNCH_APP,
    OrderStep.LAUNCH_APP: OrderStep.SEARCH_KEYWORD,
    OrderStep.SEARCH_KEYWORD: OrderStep.ENTER_MERCHANT,
    OrderStep.ENTER_MERCHANT: OrderStep.SELECT_COMBO,
    OrderStep.SELECT_COMBO: OrderStep.ADD_TO_CART,
    OrderStep.ADD_TO_CART: OrderStep.VERIFY_CART,
    OrderStep.VERIFY_CART: OrderStep.NOTIFY_USER,
    OrderStep.NOTIFY_USER: OrderStep.DONE,
    # 终止态:保持不变
    OrderStep.DONE: OrderStep.DONE,
    OrderStep.PAUSED: OrderStep.PAUSED,
    OrderStep.FAILED: OrderStep.FAILED,
}

# 终止态
_TERMINAL_STEPS: frozenset[str] = frozenset(
    {OrderStep.DONE, OrderStep.PAUSED, OrderStep.FAILED}
)

# 步骤注册表: step 名 -> async 协程
# 协程签名统一: (task, device, observer) -> StepResult
STEP_REGISTRY: dict[str, Any] = {
    OrderStep.LAUNCH_APP: launch_app,
    OrderStep.SEARCH_KEYWORD: search_keyword,
    OrderStep.ENTER_MERCHANT: enter_merchant,
    OrderStep.SELECT_COMBO: select_combo,
    OrderStep.ADD_TO_CART: add_to_cart,
    OrderStep.VERIFY_CART: verify_cart,
    OrderStep.NOTIFY_USER: notify_user,
}


# ---------------------------------------------------------------------------
# 数据类
# ---------------------------------------------------------------------------


@dataclass
class OrderPreference:
    """用户点餐偏好(由 Java 端随 task 消息下发)。"""

    keyword: str = ""  # 商家搜索关键词
    combo_hint: str = ""  # 套餐选择提示(如"最便宜""不含辣")
    address_hint: str = ""  # 配送地址(供 search 后过滤)
    budget_yuan: float = 0.0  # 预算上限(0 表示不限)
    extra: dict = field(default_factory=dict)


@dataclass
class OrderTask:
    """单次点餐任务 — 状态机主语。"""

    user_id: str
    task_id: str
    preference: OrderPreference
    current_step: str = OrderStep.IDLE
    emulator_serial: str = ""
    # 阶段 3 新增:多租户 Pod 分配 + cookie 注入(由 runner 在分发时填充)
    slot_id: str = ""
    cookie: MeituanCookie | None = None
    # 内部运行时状态(不参与 hash/eq)
    started_at: float = field(default_factory=time.time)
    retry_counts: dict[str, int] = field(default_factory=dict)
    history: list[dict] = field(default_factory=list)

    def snapshot(self) -> dict[str, Any]:
        """状态机快照 — 失败转移时写 Redis(key=task:state:<task_id>)。

        cookie 不序列化:它由 Redis vault 单独管理,新 Pod 续跑时按 user_id 重新解密。
        """
        return {
            "task_id": self.task_id,
            "user_id": self.user_id,
            "current_step": self.current_step,
            "slot_id": self.slot_id,
            "emulator_serial": self.emulator_serial,
            "retry_counts": dict(self.retry_counts),
            "history": list(self.history),
            "started_at": self.started_at,
            "snapshot_at": time.time(),
            "preference": {
                "keyword": self.preference.keyword,
                "combo_hint": self.preference.combo_hint,
                "address_hint": self.preference.address_hint,
                "budget_yuan": self.preference.budget_yuan,
                "extra": dict(self.preference.extra),
            },
        }

    @classmethod
    def from_snapshot(cls, data: dict[str, Any]) -> OrderTask:
        """从 Redis 快照恢复 — 用于失败转移后新 Pod 续跑。"""
        pref = OrderPreference(
            keyword=str(data.get("preference", {}).get("keyword", "")),
            combo_hint=str(data.get("preference", {}).get("combo_hint", "")),
            address_hint=str(data.get("preference", {}).get("address_hint", "")),
            budget_yuan=float(data.get("preference", {}).get("budget_yuan", 0.0)),
            extra=dict(data.get("preference", {}).get("extra") or {}),
        )
        return cls(
            user_id=str(data["user_id"]),
            task_id=str(data["task_id"]),
            preference=pref,
            current_step=str(data.get("current_step", OrderStep.IDLE)),
            slot_id=str(data.get("slot_id", "")),
            emulator_serial=str(data.get("emulator_serial", "")),
            started_at=float(data.get("started_at", time.time())),
            retry_counts=dict(data.get("retry_counts") or {}),
            history=list(data.get("history") or []),
        )

    def advance(self) -> str:
        """推进到下一步并返回新 step。终止态保持不变。"""
        if self.current_step in _TERMINAL_STEPS:
            return self.current_step
        nxt = NEXT_STEP.get(self.current_step, OrderStep.FAILED)
        logger.info(
            "[OrderTask {}] step {} -> {}",
            self.task_id, self.current_step, nxt,
        )
        self.current_step = nxt
        return nxt

    def mark_paused(self) -> None:
        self.current_step = OrderStep.PAUSED

    def mark_failed(self) -> None:
        self.current_step = OrderStep.FAILED

    def increment_retry(self, step: str) -> int:
        n = self.retry_counts.get(step, 0) + 1
        self.retry_counts[step] = n
        return n


# ---------------------------------------------------------------------------
# 单步执行 + 重试
# ---------------------------------------------------------------------------

# 协程内可重试异常(设备层瞬时异常,详见 device.actions.safe_action)
_RETRYABLE_EXCEPTIONS: tuple[type[BaseException], ...] = (
    asyncio.TimeoutError,
    ConnectionError,
)


async def run_step(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
) -> StepResult:
    """执行当前 step。

    行为:
    1. 查 STEP_REGISTRY 拿到 step 协程
    2. tenacity 重试 3 次,指数退避(1/2/4 秒),仅对 _RETRYABLE_EXCEPTIONS 重试
    3. 业务异常(返回 success=False)不重试,直接交给 recovery 路由
    """
    step_name = task.current_step
    coro_factory = STEP_REGISTRY.get(step_name)
    if coro_factory is None:
        logger.error("[OrderTask {}] 未注册的 step: {}", task.task_id, step_name)
        return StepResult(
            success=False,
            anomaly=AnomalyReport(
                severity="critical",
                layer=0,
                category="unknown_step",
                message=f"未注册的 step: {step_name}",
                suggested_action="handoff_to_user",
            ),
            screenshot=None,
        )

    retryer = AsyncRetrying(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=4),
        retry=retry_if_exception_type(_RETRYABLE_EXCEPTIONS),
        reraise=True,
    )
    try:
        async for attempt in retryer:
            with attempt:
                logger.debug(
                    "[OrderTask {}] 执行 step={} attempt={}",
                    task.task_id, step_name, attempt.retry_state.attempt_number,
                )
                return await coro_factory(task, device, observer)
    except _RETRYABLE_EXCEPTIONS as e:
        # 设备层瞬时异常耗尽重试 — 视为 critical,移交用户
        logger.error(
            "[OrderTask {}] step={} 重试 3 次仍失败: {}",
            task.task_id, step_name, e,
        )
        return StepResult(
            success=False,
            anomaly=AnomalyReport(
                severity="critical",
                layer=0,
                category="device_unreachable",
                message=f"step={step_name} 重试 3 次仍失败: {e}",
                suggested_action="handoff_to_user",
            ),
            screenshot=None,
        )
    # 不可达:tenacity 总会 return 或 raise
    raise RuntimeError("unreachable: retry loop exited without return")  # pragma: no cover


# ---------------------------------------------------------------------------
# 主循环
# ---------------------------------------------------------------------------


async def run_task(
    task: OrderTask,
    device: DeviceSession,
    observer: AnomalyDetector,
    *,
    degradation_checker: DegradationChecker | None = None,
    health_reporter: AccountHealthReporter | None = None,
) -> OrderTask:
    """状态机主循环 — 串行执行每步,直到进入终止态。

    VLM 预算由 VLMEngine.decide() 内部强制(超限抛 HandoffRequired,被 router 翻译为
    source="handoff" 的 DecisionResult,再由 step 转写为 AnomalyReport)。

    风控钩子(ADR 0006 §4):
        - 入口调 ``degradation_checker.check_cooldown(user_id)``,冷却中 → 标 PAUSED 退出
        - 每个 step 后调 ``health_reporter.report_anomaly(...)``,critical 异常上报
        - 两钩子为 best-effort:Redis/Java 异常不影响主流程

    Args:
        task:                 任务数据(推进 / 终态都写回同一个引用)。
        device:               Android 设备会话(per-user 独占)。
        observer:             异常检测器。
        degradation_checker:  降级检查器(可选,None 时跳过 cooldown 检查)。
        health_reporter:      健康度上报器(可选,None 时跳过异常上报)。

    Returns:
        同一个 task 引用(in-place 推进 current_step),便于调用方读取终态。
    """
    # 入口: 账号健康度冷却检查(ADR 0006 §4 自动降级)
    if degradation_checker is not None and task.current_step == OrderStep.IDLE:
        decision = await degradation_checker.check_cooldown(task.user_id)
        if decision.should_pause:
            logger.warning(
                "[OrderTask {}] user={} 健康度冷却中,跳过任务 reason={} cooldown_until={}",
                task.task_id, task.user_id, decision.reason, decision.cooldown_until,
            )
            task.mark_paused()
            task.history.append(
                {
                    "step": OrderStep.IDLE,
                    "success": False,
                    "category": "cooldown",
                    "reason": decision.reason,
                    "cooldown_until": decision.cooldown_until,
                    "at": time.time(),
                }
            )
            return task

    # 入口校验
    if task.current_step == OrderStep.IDLE:
        task.advance()  # IDLE -> LAUNCH_APP

    while task.current_step not in _TERMINAL_STEPS:
        step_name = task.current_step

        result = await run_step(task, device, observer)

        # 记录历史(供 VLM context / 审计)
        task.history.append(
            {
                "step": step_name,
                "success": result.success,
                "category": result.anomaly.category if result.anomaly else "",
                "at": time.time(),
            }
        )

        # 风控钩子:critical 异常上报到 Java(ADR 0006 §4)
        if (
            health_reporter is not None
            and result.anomaly is not None
            and result.anomaly.is_critical
        ):
            try:
                await health_reporter.report_anomaly(
                    user_id=task.user_id,
                    category=result.anomaly.category,
                    severity=result.anomaly.severity,
                    task_id=task.task_id,
                    message=result.anomaly.message,
                    extra=result.anomaly.extra,
                )
            except Exception as e:  # noqa: BLE001 - 上报失败不能阻塞主流程
                logger.warning(
                    "[OrderTask {}] report_anomaly 异常: {}", task.task_id, e,
                )

        if result.success:
            task.advance()
            continue

        # 失败 — 走 recovery 路由
        plan: ActionPlan = handle_anomaly(result.anomaly, retry_count=task.retry_counts.get(step_name, 0))
        logger.info(
            "[OrderTask {}] step={} 异常 -> plan={} reason={}",
            task.task_id, step_name, plan.kind, plan.reason,
        )

        if plan.kind == "continue":
            task.advance()
            continue
        if plan.kind == "retry_slow":
            await asyncio.sleep(plan.retry_after_s)
            task.increment_retry(step_name)
            # 不 advance,下轮 while 仍执行同一 step
            continue
        if plan.kind == "vlm_fallback":
            # 单步 VLM 兜底由 step 内部调用,这里只标记"再走一次"
            task.increment_retry(step_name)
            continue
        if plan.kind == "re_select_merchant":
            # 跳回搜索,重抽商家
            task.current_step = OrderStep.SEARCH_KEYWORD
            task.retry_counts.clear()
            continue
        if plan.kind == "handoff_to_user":
            task.mark_paused()
            break

        # 兜底:未知 plan → FAILED
        task.mark_failed()
        break

    logger.info(
        "[OrderTask {}] 终止, final_step={} history_len={}",
        task.task_id, task.current_step, len(task.history),
    )
    return task


__all__ = [
    "NEXT_STEP",
    "OrderPreference",
    "OrderStep",
    "OrderTask",
    "STEP_REGISTRY",
    "run_step",
    "run_task",
]
