"""任务状态机（按 ADR 0004 §5）。

子模块:
- state_machine: OrderTask dataclass + 协程状态机主循环
- steps:        各步骤实现 (launch_app / search / enter_merchant / select_combo / add_to_cart / verify)
- recovery:     异常自愈路由（按 AnomalyReport.suggested_action 分发）
- runner:       FastAPI 启动入口, 从 RabbitMQ meal.task.<user_id> 消费并启动 OrderTask 协程

对外暴露:
- OrderTask / OrderStep: 状态机主类型
- StepResult:             单步执行结果
- run_task:               启动一次任务的协程入口
- start_consumer:         RabbitMQ 消费者启动入口
"""

from meal_agent.tasks.recovery import handle_anomaly
from meal_agent.tasks.runner import start_consumer
from meal_agent.tasks.state_machine import (
    NEXT_STEP,
    STEP_REGISTRY,
    OrderStep,
    OrderTask,
    run_step,
    run_task,
)
from meal_agent.tasks.steps import StepResult

__all__ = [
    "NEXT_STEP",
    "OrderStep",
    "OrderTask",
    "STEP_REGISTRY",
    "StepResult",
    "handle_anomaly",
    "run_step",
    "run_task",
    "start_consumer",
]
