"""模拟器池 — Pod 级 per-user 独占 + Cookie 加密 + 失败转移(按 ADR 0005 §2)。

子模块:
- slot:       EmulatorSlot 数据类 + SlotState 状态机
- manager:    EmulatorPoolManager — 槽位分配/释放/心跳/失败转移
- lifecycle:  心跳循环 + 闲置回收循环(后台 asyncio Task)
- routes:     FastAPI 路由 /api/v1/pool/{acquire,release,heartbeat,assign}

对外暴露:
- EmulatorSlot:        单槽位运行时状态
- SlotState:           5 态枚举 WARM / ASSIGNED / BUSY / DRAINING / DEAD
- EmulatorPoolManager: 池的核心控制器
- start_pool_lifecycle / stop_pool_lifecycle: lifespan 钩子

红线对齐:
- #3 多租户隔离:per-user 独占 Pod,user_id -> slot_id 反向索引强约束
- #6 用户级串行:同一 user_id 不允许并发占用多个槽位
"""

from meal_agent.pool.lifecycle import (
    start_pool_lifecycle,
    stop_pool_lifecycle,
)
from meal_agent.pool.manager import (
    EmulatorPoolManager,
    PoolBusyError,
    PoolError,
    SlotConflictError,
    SlotNotFoundError,
)
from meal_agent.pool.slot import EmulatorSlot, SlotState

__all__ = [
    "EmulatorPoolManager",
    "EmulatorSlot",
    "PoolBusyError",
    "PoolError",
    "SlotConflictError",
    "SlotNotFoundError",
    "SlotState",
    "start_pool_lifecycle",
    "stop_pool_lifecycle",
]
