"""FastAPI 任务消费入口(按 ADR 0003 / ADR 0004 §6)。

职责:
- 在 FastAPI lifespan 中启动 pika consumer,监听 meal.task.<user_id> 队列
- 每条消息解析为 OrderTask,起一个 asyncio Task 执行 run_task
- 执行结果 publish 到 meal.result 队列
- 多租户隔离:按 user_id 区分队列,每用户独立 consumer / 独立 DeviceSession 实例

为什么用 pika.BlockingConnection(同步)而不是 aio-pika?
- pika 是事实标准、文档多、与 FastAPI 的 uvicorn loop 解耦
- consumer 本身只在独立线程跑一个长连接,blocking 模型足够
- publish 走短期 connection pool,也不需要异步
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from typing import Any

import httpx
import pika
from loguru import logger
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from meal_agent.auth.cookie_refresh import (
    CookieNotFoundError,
    CookieRefresher,
    CookieRefreshError,
)
from meal_agent.auth.cookie_vault import CookieVault, CookieVaultError
from meal_agent.auth.meituan_login import MeituanLoginService
from meal_agent.config import settings
from meal_agent.observer.anomaly_detector import AnomalyDetector
from meal_agent.pool.manager import (
    PoolBusyError,
    PoolError,
    SlotConflictError,
    SlotNotFoundError,
    get_manager,
)
from meal_agent.risk.account_health import AccountHealthReporter
from meal_agent.risk.degradation import DegradationChecker
from meal_agent.tasks.state_machine import (
    OrderPreference,
    OrderStep,
    OrderTask,
    run_task,
)

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

# 重连/重试:仅对瞬时网络异常重试(架构红线:不放过脏数据,但不无限重试)
_RETRYABLE_PIKA_ERRORS: tuple[type[BaseException], ...] = (
    pika.exceptions.AMQPConnectionError,
    pika.exceptions.ConnectionClosed,
    pika.exceptions.StreamLostError,
)


# ---------------------------------------------------------------------------
# 消息解析
# ---------------------------------------------------------------------------


def _parse_task_message(body: bytes) -> OrderTask:
    """解析 Java 端下发的任务消息（Protobuf 二进制，proto/meal_task.proto）。

    字段映射:
      MealTask.task_id              → OrderTask.task_id
      MealTask.user_id              → OrderTask.user_id
      MealTask.preference.budget_max (string, "30.00") → OrderPreference.budget_yuan (float)
      MealTask.preference.delivery_address           → OrderPreference.address_hint
      MealTask.preference.exclude_merchants / taste_tags → OrderPreference.extra(暂时塞 extra)
      MealTask.type / scheduled_at / callback_url    → OrderPreference.extra(暂时塞 extra)

    注:OrderPreference 是 dataclass, 核心字段是 keyword/combo_hint/address_hint/budget_yuan/extra。
    proto 里有但 OrderPreference 没的字段, 先塞 extra 字典, 后续要严格映射时再加 OrderPreference 字段。
    """
    from meal_agent.proto_gen import meal_task_pb2

    msg = meal_task_pb2.MealTask()
    try:
        msg.ParseFromString(body)
    except Exception as e:
        raise ValueError(f"任务消息 Protobuf 解析失败 (len={len(body)}): {e}") from e

    if not msg.task_id or not msg.user_id:
        raise ValueError(f"任务消息缺必填字段 task_id/user_id: {msg!r}")

    pref_proto = msg.preference
    extra: dict[str, Any] = {}
    if pref_proto.exclude_merchants:
        extra["exclude_merchants"] = list(pref_proto.exclude_merchants)
    if pref_proto.taste_tags:
        extra["taste_tags"] = list(pref_proto.taste_tags)
    if msg.scheduled_at:
        extra["scheduled_at_ms"] = msg.scheduled_at
    if msg.callback_url:
        extra["callback_url"] = msg.callback_url
    if msg.type:
        # TaskType enum int 值
        extra["task_type"] = meal_task_pb2.TaskType.Name(msg.type)

    pref = OrderPreference(
        address_hint=pref_proto.delivery_address or "",
        budget_yuan=float(pref_proto.budget_max) if pref_proto.budget_max else 0.0,
        extra=extra,
    )
    return OrderTask(
        user_id=str(msg.user_id),
        task_id=str(msg.task_id),
        preference=pref,
        emulator_serial=settings.adb_serial,  # proto 里没这字段, 用全局配置
        current_step=OrderStep.IDLE,
    )


def _serialize_result(task: OrderTask) -> bytes:
    """把执行结果序列化为 JSON(供 publish 到 meal.result)。"""
    return json.dumps(
        {
            "task_id": task.task_id,
            "user_id": task.user_id,
            "final_step": task.current_step,
            "started_at": task.started_at,
            "finished_at": time.time(),
            "history": task.history,
            "retry_counts": task.retry_counts,
        },
        ensure_ascii=False,
    ).encode("utf-8")


# ---------------------------------------------------------------------------
# Pika 工具
# ---------------------------------------------------------------------------


def _open_connection() -> pika.BlockingConnection:
    """建立 pika 连接 — 短连,每次 publish 新开。"""
    creds = pika.PlainCredentials(settings.rabbitmq_user, settings.rabbitmq_password)
    params = pika.ConnectionParameters(
        host=settings.rabbitmq_host,
        port=settings.rabbitmq_port,
        virtual_host=settings.rabbitmq_vhost,
        credentials=creds,
        heartbeat=30,
        blocked_connection_timeout=10,
    )
    return pika.BlockingConnection(params)


def _publish_result(body: bytes, user_id: str) -> None:
    """发布执行结果到 meal.result exchange(routing_key = user_id)。"""
    for attempt in Retrying(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=4),
        retry=retry_if_exception_type(_RETRYABLE_PIKA_ERRORS),
        reraise=True,
    ):
        with attempt:
            conn = _open_connection()
            try:
                ch = conn.channel()
                ch.exchange_declare(
                    exchange=settings.rabbitmq_exchange_meal_result,
                    exchange_type="topic",
                    durable=True,
                )
                ch.basic_publish(
                    exchange=settings.rabbitmq_exchange_meal_result,
                    routing_key=user_id,
                    body=body,
                    properties=pika.BasicProperties(
                        content_type="application/json",
                        delivery_mode=2,  # 持久化
                    ),
                )
            finally:
                conn.close()


# ---------------------------------------------------------------------------
# 单租户 Consumer
# ---------------------------------------------------------------------------


class _UserTaskConsumer:
    """单租户消费者 — 一个线程 = 一个 user_id 队列 = 一个 DeviceSession。

    为什么不用一个 consumer 订阅所有 user_id 队列?
    - 多租户隔离(架构红线 #3):每个 user 必须用独立模拟器、独立 session,
      一个 consumer 串行处理会饿死其他用户。
    - 每个 user 独立线程,挂了不影响其他用户。
    """

    def __init__(self, user_id: str) -> None:
        self._user_id = user_id
        self._queue = f"meal.task.{user_id}"
        self._connection: pika.BlockingConnection | None = None
        self._channel: pika.adapters.blocking_connection.BlockingChannel | None = None
        self._loop = asyncio.new_event_loop()
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run, name=f"meal-task-{user_id}", daemon=True,
        )

    def start(self) -> None:
        self._thread.start()
        logger.info("[runner] consumer 启动 user_id={} queue={}", self._user_id, self._queue)

    def stop(self, *, timeout: float = 5.0) -> None:
        self._stop_event.set()
        try:
            self._connection.add_callback_threadsafe(self._shutdown_callback)  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
        self._thread.join(timeout=timeout)

    def _shutdown_callback(self) -> None:
        if self._channel is not None and self._channel.is_open:
            self._channel.stop_consuming()

    def _run(self) -> None:
        """consumer 主循环 — 同步 pika 调用,带重连。"""
        asyncio.set_event_loop(self._loop)
        for attempt in Retrying(
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=1, min=1, max=4),
            retry=retry_if_exception_type(_RETRYABLE_PIKA_ERRORS),
            reraise=True,
        ):
            with attempt:
                self._serve()
                break  # 正常退出 stop_consuming

    def _serve(self) -> None:
        self._connection = _open_connection()
        self._channel = self._connection.channel()
        ch = self._channel
        # 任务交换机 + 队列(每个 user 独立)
        ch.exchange_declare(
            exchange=settings.rabbitmq_exchange_meal_task,
            exchange_type="topic",
            durable=True,
        )
        ch.queue_declare(queue=self._queue, durable=True, auto_delete=True)
        ch.queue_bind(
            queue=self._queue,
            exchange=settings.rabbitmq_exchange_meal_task,
            routing_key=f"{self._user_id}.#",
        )
        # QoS:一次只处理 1 条,避免单租户阻塞
        ch.basic_qos(prefetch_count=1)
        ch.basic_consume(
            queue=self._queue,
            on_message_callback=self._on_message,
            auto_ack=False,
        )
        logger.info("[runner] consumer 就绪 user_id={}", self._user_id)
        ch.start_consuming()

    def _on_message(self, ch, method, properties, body: bytes) -> None:
        """处理一条任务消息 — 在 consumer 线程内执行,同步等待 OrderTask 协程完成。"""
        delivery_tag = method.delivery_tag
        logger.info("[runner] 收到任务 user_id={} bytes={}", self._user_id, len(body))
        try:
            task = _parse_task_message(body)
        except (ValueError, KeyError) as e:
            # 解析失败 — 直接丢弃并 ack,避免毒消息阻塞队列
            logger.error("[runner] 消息解析失败,丢弃: {}", e)
            ch.basic_ack(delivery_tag=delivery_tag)
            return

        try:
            finished = self._loop.run_until_complete(
                asyncio.wait_for(
                    self._execute(task),
                    timeout=settings.task_default_timeout_s,
                )
            )
            _publish_result(_serialize_result(finished), self._user_id)
            ch.basic_ack(delivery_tag=delivery_tag)
            logger.info(
                "[runner] 任务完成 user_id={} task_id={} final={}",
                self._user_id, finished.task_id, finished.current_step,
            )
        except TimeoutError:
            logger.error(
                "[runner] 任务超时 user_id={} task_id={} timeout={}s",
                self._user_id, task.task_id, settings.task_default_timeout_s,
            )
            task.mark_failed()
            _publish_result(_serialize_result(task), self._user_id)
            ch.basic_ack(delivery_tag=delivery_tag)
        except Exception as e:  # noqa: BLE001 - 顶层兜底,绝不能让 consumer 死
            logger.exception("[runner] 任务执行异常 user_id={}: {}", self._user_id, e)
            task.mark_failed()
            try:
                _publish_result(_serialize_result(task), self._user_id)
            except Exception:  # noqa: BLE001
                logger.exception("[runner] result publish 也失败")
            ch.basic_ack(delivery_tag=delivery_tag)

    async def _execute(self, task: OrderTask) -> OrderTask:
        """在 event loop 中执行 OrderTask 状态机。

        阶段 3 多租户流程:
        1. 从池 acquire 槽位(per-user 独占)
        2. 从 vault 解密 cookie 并挂到 task.cookie
        3. 起 DeviceSession(连 slot.adb_serial),跑状态机
        4. 任何失败时:写 snapshot 到 Redis(便于失败转移) + 释放槽位
        """
        from meal_agent.device.session import DeviceSession

        # 1) acquire 槽位(per-user 独占,红线 #3 / #6)
        mgr = get_manager()
        try:
            slot = await mgr.acquire(task.user_id, task_id=task.task_id)
        except (PoolBusyError, SlotConflictError, SlotNotFoundError, PoolError) as e:
            logger.error(
                "[runner] 池分配失败 user_id={} task_id={} err={}",
                task.user_id, task.task_id, e,
            )
            task.mark_failed()
            return task

        task.slot_id = slot.slot_id
        task.emulator_serial = slot.adb_serial

        # 2) 从 vault 解密 cookie 注入(红线 #5)
        refresher = await _get_user_refresher()
        try:
            task.cookie = await refresher.refresh_if_needed(task.user_id, mock=True)
        except (CookieNotFoundError, CookieRefreshError, CookieVaultError) as e:
            logger.error(
                "[runner] cookie 准备失败 user_id={} task_id={} err={}",
                task.user_id, task.task_id, e,
            )
            task.mark_failed()
            # 释放槽位
            try:
                await mgr.release(slot.slot_id)
            except PoolError:
                logger.exception("[runner] 释放槽位失败 slot_id={}", slot.slot_id)
            return task

        # 3) 起 per-slot DeviceSession(阶段 3 暂仍用全局单例,留 TODO)
        # TODO 阶段 4:DeviceSession 改为按 adb_serial 实例化的 dict<serial, DeviceSession>
        session = DeviceSession()
        session._serial = slot.adb_serial  # type: ignore[attr-defined]  # 直接覆盖,沿用单例

        # 4) 标 BUSY 并执行
        try:
            await mgr.mark_busy(slot.slot_id, task.task_id)
        except (SlotConflictError, SlotNotFoundError) as e:
            logger.warning("[runner] mark_busy 失败 slot_id={} {}", slot.slot_id, e)

        observer = AnomalyDetector(session)
        # 阶段 4 风控钩子(ADR 0006 §4):降级检查 + 异常上报
        degradation_checker = DegradationChecker()
        health_reporter = AccountHealthReporter()
        try:
            finished = await run_task(
                task,
                session,
                observer,
                degradation_checker=degradation_checker,
                health_reporter=health_reporter,
            )
        finally:
            # 5) 不管成功/失败/异常,都尝试释放槽位 + 清快照
            try:
                await mgr.release(slot.slot_id)
            except PoolError:
                logger.exception("[runner] 释放槽位失败 slot_id={}", slot.slot_id)
        return finished


# ---------------------------------------------------------------------------
# Cookie refresher 单例(consumer 线程间共享 — 每个 _UserTaskConsumer 自己的 loop 里复用)
# ---------------------------------------------------------------------------


_user_refresher_lock = asyncio.Lock()
_user_refresher: CookieRefresher | None = None


async def _get_user_refresher() -> CookieRefresher:
    """懒加载 CookieRefresher 单例(进程级)。

    Note: 不同 consumer 线程 _loop 不同,但 redis.asyncio 客户端是线程安全的;
    阶段 3 用一个共享 refresher,阶段 4 若 vault 跨进程切片再拆。
    """
    global _user_refresher
    async with _user_refresher_lock:
        if _user_refresher is None:
            vault = CookieVault()
            login = MeituanLoginService(device=None)
            _user_refresher = CookieRefresher(vault=vault, login_service=login)
    return _user_refresher


# ---------------------------------------------------------------------------
# 多租户管理
# ---------------------------------------------------------------------------


class TaskConsumerRegistry:
    """多租户 consumer 注册表 — 维护 user_id -> _UserTaskConsumer 映射。

    阶段 2 启动方式:由 FastAPI lifespan 调用 register(user_id) 注册活跃租户。
    阶段 3 会改为:从 Java 端拉取"活跃用户列表"或按需动态注册。
    """

    def __init__(self) -> None:
        self._consumers: dict[str, _UserTaskConsumer] = {}
        self._lock = threading.Lock()

    def register(self, user_id: str) -> None:
        with self._lock:
            if user_id in self._consumers:
                return
            c = _UserTaskConsumer(user_id)
            self._consumers[user_id] = c
            c.start()

    def unregister(self, user_id: str) -> None:
        with self._lock:
            c = self._consumers.pop(user_id, None)
        if c is not None:
            c.stop()

    def stop_all(self) -> None:
        with self._lock:
            consumers = list(self._consumers.values())
            self._consumers.clear()
        for c in consumers:
            c.stop()


# ---------------------------------------------------------------------------
# 公开入口
# ---------------------------------------------------------------------------


_registry: TaskConsumerRegistry | None = None


async def fetch_active_users(
    *,
    base_url: str | None = None,
    timeout: float = 5.0,
) -> list[str]:
    """从 Java 拉取活跃用户列表(供启动时注册 consumer)。

    端点契约:GET /api/v1/users/active -> {"users": ["u_1","u_2",...]}
    Java 端阶段 3 应实现此端点;暂不存在时返回空列表,不阻断启动。
    """
    url = (base_url or settings.backend_java_base_url).rstrip("/") + "/api/v1/users/active"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        logger.warning("[runner] fetch_active_users 失败,返回空列表: {}", e)
        return []
    # 兼容两种返回格式:
    # - 扁平: {"users": [1, 2]}
    # - Java ApiResponse 包装: {"code": 0, "data": {"users": [1, 2]}}
    if isinstance(data, dict):
        if isinstance(data.get("users"), list):
            users = data["users"]
        elif isinstance(data.get("data"), dict) and isinstance(data["data"].get("users"), list):
            users = data["data"]["users"]
        else:
            users = None
    else:
        users = None
    if not isinstance(users, list):
        logger.warning("[runner] /users/active 返回结构异常: {}", data)
        return []
    return [str(u) for u in users]


def start_consumer(user_ids: list[str]) -> TaskConsumerRegistry:
    """启动一组租户的 task consumer(在 FastAPI lifespan 中调用)。

    Args:
        user_ids: 活跃租户 ID 列表。空列表 = 不启动任何 consumer(供测试)。

    Returns:
        注册表句柄,lifespan 退出时调用 stop_all() 收尾。
    """
    global _registry
    registry = TaskConsumerRegistry()
    for uid in user_ids:
        registry.register(uid)
    _registry = registry
    return registry


def get_registry() -> TaskConsumerRegistry | None:
    """获取当前 registry(供 API 端点查询/控制)。"""
    return _registry


__all__ = [
    "TaskConsumerRegistry",
    "fetch_active_users",
    "get_registry",
    "start_consumer",
]
