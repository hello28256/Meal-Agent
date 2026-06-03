"""SlotState 状态机单元测试 (按 ADR 0005 §2)。

覆盖:
- 5 个状态枚举值
- can_transition() 显式合法/非法转移表
- EmulatorSlot.transition_to() 实例方法 (改 state,返回 bool)
- is_alive / is_idle_too_long / to_dict / from_dict
- 跨循环(terminating DEAD 不应再转移)
"""

from __future__ import annotations

import time

import pytest

from meal_agent.pool.slot import (
    EmulatorSlot,
    SlotState,
    can_transition,
)


# ---------------------------------------------------------------------------
# 1. SlotState 枚举完整性
# ---------------------------------------------------------------------------


class TestSlotStateEnum:
    """5 态枚举值固定(对外字符串契约,Java 端按值解析)。"""

    def test_five_states_exist(self) -> None:
        assert {s.value for s in SlotState} == {
            "WARM", "ASSIGNED", "BUSY", "DRAINING", "DEAD",
        }

    def test_state_values_are_strings(self) -> None:
        """StrEnum 行为 — 字符串比较与 in 操作必须工作。"""
        assert SlotState.WARM == "WARM"
        assert "BUSY" in {s.value for s in SlotState}


# ---------------------------------------------------------------------------
# 2. can_transition 合法/非法转移
# ---------------------------------------------------------------------------


class TestCanTransitionLegal:
    """每个状态的合法目标必须严格按 _ALLOWED_TRANSITIONS 表返回 True。"""

    @pytest.mark.parametrize(
        "src,dst",
        [
            (SlotState.WARM, SlotState.ASSIGNED),
            (SlotState.WARM, SlotState.DRAINING),
            (SlotState.WARM, SlotState.DEAD),
            (SlotState.ASSIGNED, SlotState.BUSY),
            (SlotState.ASSIGNED, SlotState.WARM),
            (SlotState.ASSIGNED, SlotState.DEAD),
            (SlotState.BUSY, SlotState.WARM),
            (SlotState.BUSY, SlotState.DEAD),
            (SlotState.DRAINING, SlotState.DEAD),
            (SlotState.DRAINING, SlotState.WARM),
        ],
    )
    def test_legal_transitions(self, src: SlotState, dst: SlotState) -> None:
        assert can_transition(src, dst) is True

    def test_dead_has_no_outgoing(self) -> None:
        """DEAD 是终态(等待 manager 删除条目),不允许任何外发转移。"""
        for dst in SlotState:
            assert can_transition(SlotState.DEAD, dst) is False, (
                f"DEAD -> {dst.value} 应当非法"
            )


class TestCanTransitionIllegal:
    """常见非法转移必须被拒。"""

    @pytest.mark.parametrize(
        "src,dst",
        [
            (SlotState.WARM, SlotState.BUSY),         # 必须经 ASSIGNED
            (SlotState.BUSY, SlotState.ASSIGNED),     # 不能回退
            (SlotState.BUSY, SlotState.DRAINING),     # 必须先回 WARM
            (SlotState.ASSIGNED, SlotState.DRAINING), # 短期分配不该被 DRAIN
            (SlotState.DRAINING, SlotState.ASSIGNED), # 退场中不能再分配
            (SlotState.DRAINING, SlotState.BUSY),
        ],
    )
    def test_illegal_transitions(self, src: SlotState, dst: SlotState) -> None:
        assert can_transition(src, dst) is False


# ---------------------------------------------------------------------------
# 3. EmulatorSlot.transition_to 实例方法
# ---------------------------------------------------------------------------


class TestEmulatorSlotTransitionTo:
    """实例方法 — 合法转移改 state,非法转移保持原状。"""

    def test_legal_transition_changes_state(self) -> None:
        slot = EmulatorSlot(slot_id="pod-1", adb_serial="10.0.0.1:5555")
        assert slot.state == SlotState.WARM

        ok = slot.transition_to(SlotState.ASSIGNED)
        assert ok is True
        assert slot.state == SlotState.ASSIGNED

    def test_illegal_transition_returns_false(self) -> None:
        slot = EmulatorSlot(slot_id="pod-1", adb_serial="10.0.0.1:5555")
        slot.transition_to(SlotState.ASSIGNED)
        slot.transition_to(SlotState.BUSY)
        # BUSY -> ASSIGNED 非法,state 不变
        ok = slot.transition_to(SlotState.ASSIGNED)
        assert ok is False
        assert slot.state == SlotState.BUSY

    def test_dead_is_terminal(self) -> None:
        slot = EmulatorSlot(slot_id="pod-1", adb_serial="10.0.0.1:5555")
        slot.transition_to(SlotState.DEAD)
        # 任何转移都失败
        for dst in (SlotState.WARM, SlotState.ASSIGNED, SlotState.BUSY, SlotState.DRAINING):
            assert slot.transition_to(dst) is False
        assert slot.state == SlotState.DEAD


# ---------------------------------------------------------------------------
# 4. 心跳 / 闲置判活
# ---------------------------------------------------------------------------


class TestEmulatorSlotIsAlive:
    """is_alive — now - last_heartbeat < dead_after_seconds。"""

    def test_fresh_heartbeat_is_alive(self) -> None:
        slot = EmulatorSlot(slot_id="p", adb_serial="x")
        slot.last_heartbeat = time.time()
        assert slot.is_alive(dead_after_seconds=30) is True

    def test_stale_heartbeat_is_dead(self) -> None:
        slot = EmulatorSlot(slot_id="p", adb_serial="x")
        slot.last_heartbeat = time.time() - 60  # 60s 前
        assert slot.is_alive(dead_after_seconds=30) is False

    def test_explicit_now(self) -> None:
        """显式传 now 便于测试可重放。"""
        slot = EmulatorSlot(slot_id="p", adb_serial="x")
        slot.last_heartbeat = 100.0
        # now=120s,差 20s,小于 30s 阈值
        assert slot.is_alive(dead_after_seconds=30, now=120.0) is True
        # now=131s,差 31s,超阈值
        assert slot.is_alive(dead_after_seconds=30, now=131.0) is False


class TestEmulatorSlotIsIdleTooLong:
    """is_idle_too_long — 只对 WARM 生效,其他态一律 False。"""

    def test_warm_and_idle_returns_true(self) -> None:
        slot = EmulatorSlot(
            slot_id="p", adb_serial="x",
            state=SlotState.WARM,
            last_active=time.time() - 3600,  # 1 小时前
        )
        assert slot.is_idle_too_long(idle_ttl_seconds=1800) is True

    def test_warm_but_recently_active_returns_false(self) -> None:
        slot = EmulatorSlot(
            slot_id="p", adb_serial="x",
            state=SlotState.WARM,
            last_active=time.time(),
        )
        assert slot.is_idle_too_long(idle_ttl_seconds=1800) is False

    @pytest.mark.parametrize("state", [SlotState.ASSIGNED, SlotState.BUSY, SlotState.DRAINING, SlotState.DEAD])
    def test_non_warm_never_idle_too_long(self, state: SlotState) -> None:
        slot = EmulatorSlot(
            slot_id="p", adb_serial="x",
            state=state,
            last_active=time.time() - 99999,
        )
        assert slot.is_idle_too_long(idle_ttl_seconds=1800) is False


# ---------------------------------------------------------------------------
# 5. 序列化往返
# ---------------------------------------------------------------------------


class TestEmulatorSlotSerialization:
    """to_dict / from_dict 必须在 Redis hash ↔ EmulatorSlot 间无损往返。"""

    def test_round_trip(self) -> None:
        original = EmulatorSlot(
            slot_id="pod-7",
            adb_serial="10.0.1.5:5555",
            state=SlotState.ASSIGNED,
            user_id="u_42",
            task_id="t_001",
            notes="manual_test",
        )
        original.last_heartbeat = 1_700_000_000.0
        original.last_active = 1_700_000_010.0
        original.created_at = 1_700_000_020.0

        d = original.to_dict()
        assert d["state"] == "ASSIGNED"  # enum 序列化为字符串
        restored = EmulatorSlot.from_dict(d)

        assert restored.slot_id == "pod-7"
        assert restored.adb_serial == "10.0.1.5:5555"
        assert restored.state == SlotState.ASSIGNED
        assert restored.user_id == "u_42"
        assert restored.task_id == "t_001"
        assert restored.notes == "manual_test"
        assert restored.last_heartbeat == 1_700_000_000.0

    def test_from_dict_missing_uses_defaults(self) -> None:
        """只给 slot_id + adb_serial,其他字段都填默认。"""
        slot = EmulatorSlot.from_dict({"slot_id": "x", "adb_serial": "y"})
        assert slot.state == SlotState.WARM
        assert slot.user_id == ""
        assert slot.task_id == ""
        assert slot.notes == ""
        # 时间字段是 float
        assert isinstance(slot.last_heartbeat, float)

    def test_from_dict_invalid_state_raises(self) -> None:
        """状态字符串异常 → from_dict 内部 SlotState(value) 抛 ValueError。

        兜底 WARM 是 manager 层的责任(reap_dead / get 入口),
        from_dict 只负责"忠实还原",传错就抛错让上游处理。
        """
        with pytest.raises(ValueError):
            EmulatorSlot.from_dict(
                {"slot_id": "x", "adb_serial": "y", "state": "GHOST_STATE"},
            )
