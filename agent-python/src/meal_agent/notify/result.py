"""任务结果回写 RabbitMQ meal.result exchange(按 ADR 0003 / ADR 0004 §6)。

流向:Agent -> RabbitMQ meal.result exchange(topic) -> Java 消费
- exchange:    ``meal.result``(topic,durable)
- routing key: ``meal.result.<status>.<user_id>``
  - 例: ``meal.result.success.user_123``
  - 例: ``meal.result.handed_off.user_123``
- payload:     JSON(UTF-8)

状态机语义:
- success:     全流程跑完,等待用户付款(仍红线 #1 —— Agent 不付款)
- handed_off:  切给用户接管了(验证码/登录失效/风控)
- failed:      不可恢复的失败
- paused:      外部触发暂停(Java -> HTTP /tasks/{id}/pause)
- cancelled:   外部触发取消(Java -> HTTP /tasks/{id}/cancel)
"""

from __future__ import annotations

import enum
import json
import time
from dataclasses import asdict, dataclass, field
from typing import Any

import pika
from loguru import logger

from meal_agent.config import settings


class TaskResultStatus(str, enum.Enum):
    """任务结果状态 —— 与 Java 端枚举对齐(topic routing key 也会用到)。"""

    SUCCESS = "success"
    FAILED = "failed"
    HANDED_OFF = "handed_off"
    PAUSED = "paused"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class TaskResult:
    """任务结果 —— 发到 meal.result exchange 的载荷。

    Attributes:
        task_id:      任务 ID(Java 下发时给的)。
        user_id:      多租户隔离的最小粒度。
        status:       结果状态(枚举)。
        merchant_name: 抽中的商家名(若已选定)。
        combo_name:   选定的套餐名(若已加购)。
        cart_url:     美团购物车 URL(供小程序跳转付款;红线 #1 —— 永远只跳,Agent 不付)。
        screenshot_key: MinIO object key(关联现场截图,供审计/客服查证)。
        error:        失败原因(success 时为 None)。
        finished_at:  完成时间戳(秒)。
        extra:        业务自定义扩展字段(VLM 累计 cost / 实际耗时 / ...)。
    """

    task_id: str
    user_id: str
    status: TaskResultStatus
    merchant_name: str | None = None
    combo_name: str | None = None
    cart_url: str | None = None
    screenshot_key: str | None = None
    error: str | None = None
    finished_at: float = field(default_factory=time.time)
    extra: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> bytes:
        """序列化为 JSON bytes(UTF-8),发给 RabbitMQ 用。"""
        d = asdict(self)
        # 枚举 -> 原值字符串
        d["status"] = self.status.value
        return json.dumps(d, ensure_ascii=False).encode("utf-8")


class ResultPublisher:
    """同步任务结果发布器(pika BlockingConnection)。

    为什么同步而不是异步?
    - pika 的 BlockingConnection 在发布场景下最稳定,且不依赖额外事件循环;
    - aio-pika 会增加一个依赖,而"发布结果"是 fire-and-forget,异步收益不大;
    - async 上下文里调用方可以用 ``asyncio.to_thread(self.publish, result)`` 包一层。
    """

    EXCHANGE = "meal.result"
    EXCHANGE_TYPE = "topic"
    ROUTING_KEY_TEMPLATE = "meal.result.{status}.{user_id}"

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        user: str | None = None,
        password: str | None = None,
        vhost: str | None = None,
    ) -> None:
        self._params = pika.ConnectionParameters(
            host=host or settings.rabbitmq_host,
            port=port or settings.rabbitmq_port,
            virtual_host=vhost or settings.rabbitmq_vhost,
            credentials=pika.PlainCredentials(
                user or settings.rabbitmq_user,
                password or settings.rabbitmq_password,
            ),
            heartbeat=30,
            blocked_connection_timeout=5,
            connection_attempts=3,
            retry_delay=1.0,
        )

    def publish(self, result: TaskResult) -> None:
        """发布一条任务结果到 meal.result exchange。

        Args:
            result: ``TaskResult`` 实例。

        Raises:
            pika.exceptions.AMQPError: RabbitMQ 连接/发布失败。
        """
        routing_key = self.ROUTING_KEY_TEMPLATE.format(
            status=result.status.value,
            user_id=result.user_id,
        )
        body = result.to_json()

        with pika.BlockingConnection(self._params) as conn:
            ch = conn.channel()
            # 幂等声明:exchange 已存在则直接通过
            ch.exchange_declare(
                exchange=self.EXCHANGE,
                exchange_type=self.EXCHANGE_TYPE,
                durable=True,
            )
            ch.basic_publish(
                exchange=self.EXCHANGE,
                routing_key=routing_key,
                body=body,
                properties=pika.BasicProperties(
                    content_type="application/json",
                    delivery_mode=2,  # 持久化消息
                ),
            )

        logger.info(
            "[ResultPublisher] published task_id={} status={} routing_key={} bytes={}",
            result.task_id,
            result.status.value,
            routing_key,
            len(body),
        )


__all__ = [
    "ResultPublisher",
    "TaskResult",
    "TaskResultStatus",
]
