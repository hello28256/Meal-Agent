"""通知/接管模块（按 ADR 0004 §6）。

子模块:
- handoff: 用户接管通知（Agent -> Java -> 微信订阅消息 + Redis cooldown）
- log:     操作日志（loguru JSON sink）+ 截图存档（MinIO）
- result:  任务结果回写 RabbitMQ meal.result exchange

对外暴露:
- HandoffRequester: 触发用户接管的异步入口
- HandoffResponse:  Java 返回值（含 task_id / cooldown_until）
- ResultPublisher:  任务结果同步发布器
- TaskResult / TaskResultStatus: 结果载荷与状态枚举
- configure_logging: 配置 loguru（含 JSON 审计 sink）
- log_event:         写一条结构化操作事件
- upload_screenshot: 截图上传 MinIO,返回 object key

红线对齐:
- #1 Agent 永远不代付:handoff 触发后由用户在小程序内接管付款
- #3 多租户隔离:log/result/handoff 全部按 user_id 隔离
"""

from meal_agent.notify.handoff import HandoffRequester, HandoffResponse
from meal_agent.notify.log import (
    configure_logging,
    log_event,
    upload_screenshot,
)
from meal_agent.notify.result import (
    ResultPublisher,
    TaskResult,
    TaskResultStatus,
)

__all__ = [
    "HandoffRequester",
    "HandoffResponse",
    "ResultPublisher",
    "TaskResult",
    "TaskResultStatus",
    "configure_logging",
    "log_event",
    "upload_screenshot",
]
