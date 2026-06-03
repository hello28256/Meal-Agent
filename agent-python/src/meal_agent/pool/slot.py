"""EmulatorSlot 数据类 + SlotState 状态机(按 ADR 0005 §2)。

状态机:
    WARM (空闲就绪) ──assign──▶ ASSIGNED (已绑 user,未开始执行) ──run──▶ BUSY (跑任务中)
                                              │                            │
                                              └────────release─────────────┘
                                                          │
                                                          ▼
                                                       WARM (回归池)
    任何状态 ──heartbeat timeout──▶ DEAD
    WARM 满 30 分钟无任务 ──▶ DRAINING ──回收完成──▶ 进程退出
"""

from __future__ import annotations

import enum
import time
from dataclasses import asdict, dataclass, field


class SlotState(enum.StrEnum):
    """槽位 5 态(按 ADR 0005 §2)。

    - WARM:     已启动且预热完成(adb/uiautomator2 已连),等待分配
    - ASSIGNED: 已分配给某 user_id,但任务尚未开始(防并发抢占)
    - BUSY:     正在执行任务
    - DRAINING: 长时间空闲,等待回收(不再接新任务)
    - DEAD:     心跳失联,等待清理 + MQ 重投
    """

    WARM = "WARM"
    ASSIGNED = "ASSIGNED"
    BUSY = "BUSY"
    DRAINING = "DRAINING"
    DEAD = "DEAD"


# 显式合法转移表 — 任何不在表里的转移都拒绝
# (key=from, value=允许的 to 集合)
_ALLOWED_TRANSITIONS: dict[SlotState, frozenset[SlotState]] = {
    SlotState.WARM: frozenset({SlotState.ASSIGNED, SlotState.DRAINING, SlotState.DEAD}),
    SlotState.ASSIGNED: frozenset({SlotState.BUSY, SlotState.WARM, SlotState.DEAD}),
    SlotState.BUSY: frozenset({SlotState.WARM, SlotState.DEAD}),
    SlotState.DRAINING: frozenset({SlotState.DEAD, SlotState.WARM}),
    SlotState.DEAD: frozenset(),  # 终态(等待 manager 删除条目)
}


def can_transition(from_state: SlotState, to_state: SlotState) -> bool:
    """状态转移合法性检查 — manager 操作槽位前必调。"""
    return to_state in _ALLOWED_TRANSITIONS.get(from_state, frozenset())


@dataclass(slots=True)
class EmulatorSlot:
    """单个模拟器槽位 — Pod 维度的运行时状态。

    Attributes:
        slot_id:        K8s Pod name(或本地 emulator serial),全局唯一。
        adb_serial:     Pod 暴露的 adb 地址,如 ``10.0.1.5:5555``。
        state:          5 态枚举。
        user_id:        当前绑定的用户 ID(WARM/DRAINING/DEAD 时为空)。
        last_heartbeat: 上次心跳时间戳(秒),manager 用此判 DEAD。
        last_active:    上次执行任务的时间戳,manager 用此判 DRAINING。
        created_at:     Pod 创建时间戳,用于 LRU 选 WARM。
        task_id:        当前/最近执行的任务 ID(可观测性用)。
        notes:          运维备注(任意字符串)。
    """

    slot_id: str
    adb_serial: str
    state: SlotState = SlotState.WARM
    user_id: str = ""
    last_heartbeat: float = field(default_factory=time.time)
    last_active: float = field(default_factory=time.time)
    created_at: float = field(default_factory=time.time)
    task_id: str = ""
    notes: str = ""

    def transition_to(self, new_state: SlotState) -> bool:
        """尝试转移到 new_state。

        Returns:
            True 表示转移成功,False 表示非法转移(状态不变)。
        """
        if not can_transition(self.state, new_state):
            return False
        self.state = new_state
        return True

    def is_alive(self, *, dead_after_seconds: float, now: float | None = None) -> bool:
        """心跳判活:now - last_heartbeat < dead_after_seconds。"""
        return (now or time.time()) - self.last_heartbeat < dead_after_seconds

    def is_idle_too_long(self, *, idle_ttl_seconds: float, now: float | None = None) -> bool:
        """闲置判回收:WARM 状态下 now - last_active >= idle_ttl_seconds。

        DRAINING/BUSY/ASSIGNED/DEAD 都不应该被回收(分别由心跳/任务流接管)。
        """
        if self.state != SlotState.WARM:
            return False
        return (now or time.time()) - self.last_active >= idle_ttl_seconds

    def to_dict(self) -> dict:
        """序列化(供 Redis hash / HTTP 响应用),enum 转字符串。"""
        d = asdict(self)
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> EmulatorSlot:
        """反序列化(从 Redis hash 还原)。state 字符串转 enum。"""
        return cls(
            slot_id=str(d["slot_id"]),
            adb_serial=str(d["adb_serial"]),
            state=SlotState(d.get("state", SlotState.WARM.value)),
            user_id=str(d.get("user_id", "")),
            last_heartbeat=float(d.get("last_heartbeat", time.time())),
            last_active=float(d.get("last_active", time.time())),
            created_at=float(d.get("created_at", time.time())),
            task_id=str(d.get("task_id", "")),
            notes=str(d.get("notes", "")),
        )


__all__ = [
    "EmulatorSlot",
    "SlotState",
    "can_transition",
]
