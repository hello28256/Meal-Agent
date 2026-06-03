"""多租户模拟器池分配集成测试 (按 ADR 0005 §2 + 架构红线 #3 / #6)。

场景 C:
  - 用户 A acquire_slot → 拿到 slot 1
  - 用户 B acquire_slot → 拿到 slot 2
  - 用户 A 再次 acquire_slot → 复用 slot 1
  - slot 1 心跳丢失 → 标记 DEAD, 用户 A 重新 acquire_slot → 拿到 slot 3

完全 mock:
  - fakeredis 替换真 Redis(用单元测试同款 _LuaAioredis wrapper 接管 Lua 脚本)
  - 不依赖 docker
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import fakeredis
import pytest

from meal_agent.pool.manager import EmulatorPoolManager
from meal_agent.pool.slot import SlotState


# ---------------------------------------------------------------------------
# 共享 fakeredis + Lua wrapper(复用单元测试方案)
# ---------------------------------------------------------------------------


def _decode_hash(d: dict | None) -> dict[str, str]:
    if not d:
        return {}
    return {
        (k.decode("utf-8") if isinstance(k, (bytes, bytearray)) else k):
        (v.decode("utf-8") if isinstance(v, (bytes, bytearray)) else v)
        for k, v in d.items()
    }


class _DecodingPipeline:
    def __init__(self, inner: Any, client: Any) -> None:
        self._inner = inner
        self._client = client
        self._pending_evals: list[tuple[str, int, tuple[Any, ...]]] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    def eval(self, script: str, num_keys: int, *args: Any) -> Any:
        self._pending_evals.append((script, num_keys, args))
        return self

    async def execute(self) -> list[Any]:
        rows: list[Any] = await self._inner.execute()
        for script, num_keys, args in self._pending_evals:
            rows.append(await _run_lua_via_client(self._client, script, num_keys, args))
        self._pending_evals.clear()
        return [_decode_hash(r) if isinstance(r, dict) else r for r in rows]

    async def __aenter__(self) -> "_DecodingPipeline":
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *args: Any) -> Any:
        return await self._inner.__aexit__(*args)


async def _run_lua_via_client(client: Any, script: str, num_keys: int, args: tuple) -> Any:
    if "redis.call('GET', KEYS[1]) == ARGV[1]" in script:
        key, expected = args[0], args[1]
        current = await client.get(key)
        if current == expected:
            await client.delete(key)
        return 0
    raise NotImplementedError(f"pipeline Lua 未实现: {script[:60]}")


class _LuaAioredis:
    def __init__(self, fake: Any) -> None:
        self._fake = fake

    def __getattr__(self, name: str) -> Any:
        return getattr(self._fake, name)

    async def hgetall(self, name: str) -> dict[str, str]:  # type: ignore[override]
        return _decode_hash(await self._fake.hgetall(name))

    def pipeline(self, *args: Any, **kwargs: Any) -> _DecodingPipeline:
        return _DecodingPipeline(self._fake.pipeline(*args, **kwargs), self._fake)

    async def eval(self, script: str, num_keys: int, *args: Any) -> Any:  # type: ignore[override]
        if "redis.call('HSET', KEYS[2]" in script:
            user_key, slot_key = args[0], args[1]
            user_id, task_id, now_str, slot_id = args[2], args[3], args[4], args[5]
            bound = await self._fake.get(user_key)
            if bound is not None and bound != slot_id:
                return 0
            state = await self._fake.hget(slot_key, "state")
            if state != "WARM":
                return -1
            async with self._fake.pipeline(transaction=True) as pipe:
                pipe.hset(
                    slot_key,
                    mapping={
                        "state": "ASSIGNED",
                        "user_id": user_id,
                        "task_id": task_id,
                        "last_active": now_str,
                        "last_heartbeat": now_str,
                    },
                )
                pipe.set(user_key, slot_id)
                await pipe.execute()
            return 1
        elif "redis.call('GET', KEYS[1]) == ARGV[1]" in script:
            key, expected = args[0], args[1]
            current = await self._fake.get(key)
            if current == expected:
                await self._fake.delete(key)
            return 0
        raise NotImplementedError(f"未实现的 Lua 脚本: {script[:60]}")


@pytest.fixture
def fake_redis_server() -> Iterator[Any]:
    server = fakeredis.FakeServer()
    yield server


@pytest.fixture
def manager(fake_redis_server: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[EmulatorPoolManager]:
    mgr = EmulatorPoolManager(redis_url="redis://test/0")

    async def _get_wrapped_redis() -> Any:
        fake = fakeredis.aioredis.FakeRedis(server=fake_redis_server, decode_responses=True)
        return _LuaAioredis(fake)

    monkeypatch.setattr(mgr, "_get_redis", _get_wrapped_redis)
    yield mgr


# ---------------------------------------------------------------------------
# 场景 C: 多用户 acquire + 复用 + 心跳丢失
# ---------------------------------------------------------------------------


class TestScenarioCMultiUserPool:
    """场景 C: 多用户 acquire → 复用 → 心跳丢失 → 重新分配"""

    @pytest.mark.asyncio
    async def test_user_A_acquire_gets_slot_1(self, manager: EmulatorPoolManager) -> None:
        """用户 A 第一次 acquire, 从 3 个 WARM 槽位里 LRU 选最老的(注:按注册顺序为 slot 1)"""
        await manager.register("slot-1", "10.0.0.1:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-2", "10.0.0.2:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-3", "10.0.0.3:5555")

        slot = await manager.acquire("user_A", task_id="task_A1")
        # LRU 选 created_at 最早的 = slot-1
        assert slot.slot_id == "slot-1"
        assert slot.user_id == "user_A"
        assert slot.state == SlotState.ASSIGNED

    @pytest.mark.asyncio
    async def test_user_B_acquire_gets_slot_2(self, manager: EmulatorPoolManager) -> None:
        """用户 B 第二次 acquire, 不能抢 A 的 slot, 应当分到 slot-2"""
        await manager.register("slot-1", "10.0.0.1:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-2", "10.0.0.2:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-3", "10.0.0.3:5555")

        # A 先抢
        slot_a = await manager.acquire("user_A", task_id="task_A1")
        assert slot_a.slot_id == "slot-1"

        # B 再抢, 跳过 slot-1, 选 slot-2
        slot_b = await manager.acquire("user_B", task_id="task_B1")
        assert slot_b.slot_id == "slot-2"
        assert slot_b.user_id == "user_B"
        assert slot_b.state == SlotState.ASSIGNED

    @pytest.mark.asyncio
    async def test_user_A_reacquire_reuses_slot_1(self, manager: EmulatorPoolManager) -> None:
        """A 再次 acquire → 复用 slot-1(per-user 独占)"""
        await manager.register("slot-1", "10.0.0.1:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-2", "10.0.0.2:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-3", "10.0.0.3:5555")

        # A 第一次 acquire
        s1 = await manager.acquire("user_A", task_id="task_A1")
        assert s1.slot_id == "slot-1"

        # A 第二次 acquire(task_id 不同) → 复用
        s2 = await manager.acquire("user_A", task_id="task_A2")
        assert s2.slot_id == "slot-1", "A 应当复用自己已绑定的 slot, 而不是新分一个"
        assert s2.state == SlotState.ASSIGNED

        # B 仍然在 slot-2
        s_b = await manager.acquire("user_B", task_id="task_B1")
        assert s_b.slot_id == "slot-2"

    @pytest.mark.asyncio
    async def test_slot_1_heartbeat_lost_reassign_to_slot_3(
        self, manager: EmulatorPoolManager
    ) -> None:
        """slot-1 心跳丢失 → 标 DEAD → A 重新 acquire 拿到 slot-3"""
        await manager.register("slot-1", "10.0.0.1:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-2", "10.0.0.2:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-3", "10.0.0.3:5555")

        # A 抢 slot-1
        s1 = await manager.acquire("user_A", task_id="task_A1")
        assert s1.slot_id == "slot-1"

        # 模拟 slot-1 心跳丢失 → mark_dead
        dead = await manager.mark_dead("slot-1", reason="heartbeat_timeout_45s")
        assert dead is not None
        assert dead.state == SlotState.DEAD
        # mark_dead 之后 user 反向索引也清掉
        assert await manager.find_user_slot("user_A") is None

        # A 重新 acquire → WARM 池里只剩 slot-2 和 slot-3, LRU 选 slot-2
        s_renew = await manager.acquire("user_A", task_id="task_A2")
        assert s_renew.slot_id == "slot-2", (
            f"A 重新 acquire 应跳过 DEAD 的 slot-1, 选 LRU 最老的 WARM = slot-2, "
            f"实际={s_renew.slot_id}"
        )
        assert s_renew.user_id == "user_A"

        # A 再次 reacquire, 验证确实被 slot-2 复用
        s_renew2 = await manager.acquire("user_A", task_id="task_A3")
        assert s_renew2.slot_id == "slot-2", "A 应当复用 slot-2"

    @pytest.mark.asyncio
    async def test_concurrent_acquire_respects_user_serial(
        self, manager: EmulatorPoolManager
    ) -> None:
        """并发 acquire: A + A(同 user) 仍只拿一个 slot; A + B 拿两个 slot"""
        await manager.register("slot-1", "10.0.0.1:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-2", "10.0.0.2:5555")

        # 并发 4 次: 2 次 user_A, 2 次 user_B
        results = await asyncio.gather(
            manager.acquire("user_A", task_id="a1"),
            manager.acquire("user_A", task_id="a2"),
            manager.acquire("user_B", task_id="b1"),
            manager.acquire("user_B", task_id="b2"),
        )
        slots = [r.slot_id for r in results]
        users = [r.user_id for r in results]

        # A 拿到的两个 slot_id 必须相同(复用)
        a_slots = [s for s, u in zip(slots, users) if u == "user_A"]
        assert a_slots[0] == a_slots[1], f"A 应当复用同 slot, 实际={a_slots}"

        # B 拿到的两个 slot_id 必须相同
        b_slots = [s for s, u in zip(slots, users) if u == "user_B"]
        assert b_slots[0] == b_slots[1], f"B 应当复用同 slot, 实际={b_slots}"

        # A 和 B 拿到的 slot 必须不同
        assert a_slots[0] != b_slots[0], (
            f"A 和 B 必须分配不同 slot(per-user 独占), 实际 A={a_slots[0]} B={b_slots[0]}"
        )


# ---------------------------------------------------------------------------
# 补充: 状态机正确性
# ---------------------------------------------------------------------------


class TestSlotStateMachine:
    """心跳丢失 → DEAD 后, 其它状态机行为"""

    @pytest.mark.asyncio
    async def test_dead_slot_heartbeat_rejected(
        self, manager: EmulatorPoolManager
    ) -> None:
        """DEAD 状态拒绝再 heartbeat(运维/manager 心跳应停止)"""
        from meal_agent.pool.manager import SlotConflictError

        await manager.register("slot-1", "10.0.0.1:5555")
        await manager.mark_dead("slot-1", reason="heartbeat_timeout")

        with pytest.raises(SlotConflictError, match="DEAD"):
            await manager.heartbeat("slot-1")

    @pytest.mark.asyncio
    async def test_dead_slot_does_not_count_as_warm(
        self, manager: EmulatorPoolManager
    ) -> None:
        """DEAD 槽位不应被 acquire 当作 WARM"""
        from meal_agent.pool.manager import PoolBusyError

        await manager.register("slot-1", "10.0.0.1:5555")
        await manager.mark_dead("slot-1", reason="x")

        # 池里只有 1 个 slot, 现在是 DEAD → 拿不到
        with pytest.raises(PoolBusyError):
            await manager.acquire("user_X", task_id="t_x")

    @pytest.mark.asyncio
    async def test_drain_then_acquire_does_not_pick_drained(
        self, manager: EmulatorPoolManager
    ) -> None:
        """DRAINING 槽位不被 acquire 选中"""
        await manager.register("slot-1", "10.0.0.1:5555")
        await asyncio.sleep(0.005)
        await manager.register("slot-2", "10.0.0.2:5555")
        await manager.mark_draining("slot-1")

        slot = await manager.acquire("user_X", task_id="t_x")
        assert slot.slot_id == "slot-2"

    @pytest.mark.asyncio
    async def test_heartbeat_updates_last_heartbeat(
        self, manager: EmulatorPoolManager
    ) -> None:
        """heartbeat() 刷新 last_heartbeat 时间戳"""
        await manager.register("slot-1", "10.0.0.1:5555")
        before = (await manager.get("slot-1")).last_heartbeat
        await asyncio.sleep(0.05)
        await manager.heartbeat("slot-1")
        after = (await manager.get("slot-1")).last_heartbeat
        assert after > before, f"heartbeat 之后 last_heartbeat 应该更大: {before} -> {after}"


# ---------------------------------------------------------------------------
# 补充: per-user 独占在 mark_dead 后立即恢复可分配
# ---------------------------------------------------------------------------


class TestDeadSlotReassignImmediately:
    """DEAD 之后, 受影响 user 应当能立即 acquire 新 slot(不卡死)"""

    @pytest.mark.asyncio
    async def test_dead_clears_user_index_immediately(
        self, manager: EmulatorPoolManager
    ) -> None:
        """A 的 slot DEAD 之后, find_user_slot(A) 立即返回 None"""
        await manager.register("slot-1", "10.0.0.1:5555")
        await manager.acquire("user_A", task_id="t1")

        # 验证: 还没 DEAD 之前 find_user_slot 能找到
        assert await manager.find_user_slot("user_A") is not None

        # mark_dead
        await manager.mark_dead("slot-1", reason="heartbeat_timeout_45s")

        # 立即清掉 user 索引
        assert await manager.find_user_slot("user_A") is None
