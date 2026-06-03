"""EmulatorPoolManager 单元测试 — fakeredis 替换真 Redis (按 ADR 0005 §2)。

fakeredis 默认不带 Lua 引擎,所以构造一个 _FakeAioredis wrapper,
把 manager 用的两个 Lua 脚本在 Python 端重放,行为一致。

覆盖:
- register / unregister / get / list_slots
- find_user_slot
- acquire: 复用已分配 (WARM/ASSIGNED/BUSY 都复用) / LRU 选 WARM / 池空抛 PoolBusyError
- acquire: per-user 独占 (同 user 不可同时绑两个 slot)
- mark_busy / release / heartbeat / mark_draining / mark_dead
- 状态机非法转移抛 SlotConflictError
- reap_dead / reap_idle
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import fakeredis
import pytest

from meal_agent.pool.manager import (
    EmulatorPoolManager,
    PoolBusyError,
    PoolError,
    SlotConflictError,
    SlotNotFoundError,
)
from meal_agent.pool.slot import SlotState


# ---------------------------------------------------------------------------
# 共享 fakeredis fixture + eval wrapper
# ---------------------------------------------------------------------------


def _decode_hash(d: dict | None) -> dict[str, str]:
    """bytes -> str,本版 fakeredis (2.36) hgetall 仍返回 bytes,统一转码。"""
    if not d:
        return {}
    return {
        (k.decode("utf-8") if isinstance(k, (bytes, bytearray)) else k):
        (v.decode("utf-8") if isinstance(v, (bytes, bytearray)) else v)
        for k, v in d.items()
    }


class _DecodingPipeline:
    """wrap fakeredis pipeline,execute() 后自动把 hash dict 的 bytes -> str。

    同时接管 pipe.eval() — fakeredis 不支持 Lua,manager 用的 "delete if
    matches" 脚本在 Python 端重放。由于 manager 不读 execute() 返回值
    (unregister/release/mark_dead 全是 `await pipe.execute()`),我们把
    eval 结果追加到列表末尾即可。

    注: pipeline.execute() 之后内层 pipeline 进入 done 状态,不能再调
    get/delete;这里用 `client` 引用一个独立的 fakeredis client 跑 deferred。
    """

    def __init__(self, inner: Any, client: Any) -> None:
        self._inner = inner
        self._client = client  # 独立 fakeredis client,跑 deferred eval 用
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
    """重放 manager 用的两个 Lua 脚本(只支持这两条)。"""
    if "redis.call('GET', KEYS[1]) == ARGV[1]" in script:
        # delete if matches
        key, expected = args[0], args[1]
        current = await client.get(key)
        if current == expected:
            await client.delete(key)
        return 0
    raise NotImplementedError(f"pipeline Lua 未实现: {script[:60]}")


class _LuaAioredis:
    """fakeredis.aioredis.FakeRedis 的 wrapper,补上 manager 用的两个 Lua 脚本。

    原因: fakeredis 默认不带 Lua 引擎,但 EmulatorPoolManager 强依赖
    `r.eval` 做"读+判+改"原子操作 + `if GET == X then DEL` 模式。
    这里用 Python 重放,行为与 Lua 等价(单 fake 实例,无并发)。

    另一个坑: 本版 fakeredis (2.36) 的 hgetall 在 decode_responses=True 时
    仍返回 bytes;这里主动 decode,让 manager 拿到 str(pipeline 也包了)。
    """

    def __init__(self, fake: Any) -> None:
        self._fake = fake

    def __getattr__(self, name: str) -> Any:
        return getattr(self._fake, name)

    async def hgetall(self, name: str) -> dict[str, str]:  # type: ignore[override]
        return _decode_hash(await self._fake.hgetall(name))

    def pipeline(self, *args: Any, **kwargs: Any) -> _DecodingPipeline:
        return _DecodingPipeline(self._fake.pipeline(*args, **kwargs), self._fake)

    # ---- Lua 1: _LUA_ATOMIC_ASSIGN ----
    # 完整 Lua 脚本在 manager.py,这里 1:1 重放
    async def eval(self, script: str, num_keys: int, *args: Any) -> Any:  # type: ignore[override]
        if "redis.call('HSET', KEYS[2]" in script:
            # atomic assign
            user_key, slot_key = args[0], args[1]
            user_id, task_id, now_str, slot_id = args[2], args[3], args[4], args[5]
            # 1. check user 已绑
            bound = await self._fake.get(user_key)
            if bound is not None and bound != slot_id:
                return 0
            # 2. check slot 状态
            state = await self._fake.hget(slot_key, "state")
            if state != "WARM":
                return -1
            # 3. hset + set (管道化,模拟 Lua 原子性)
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
            # delete if matches
            key, expected = args[0], args[1]
            current = await self._fake.get(key)
            if current == expected:
                await self._fake.delete(key)
            return 0
        raise NotImplementedError(f"未实现的 Lua 脚本: {script[:60]}")


@pytest.fixture
def fake_redis_server() -> Iterator[Any]:
    """进程级 fake server(共享数据,模拟多 Pod 抢同一池)。"""
    server = fakeredis.FakeServer()
    yield server


@pytest.fixture
def manager(fake_redis_server: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[EmulatorPoolManager]:
    """构造一个 EmulatorPoolManager,_get_redis 替换为带 eval 的 wrapper。"""
    mgr = EmulatorPoolManager(redis_url="redis://test/0")

    async def _get_wrapped_redis() -> Any:
        fake = fakeredis.aioredis.FakeRedis(server=fake_redis_server, decode_responses=True)
        return _LuaAioredis(fake)

    monkeypatch.setattr(mgr, "_get_redis", _get_wrapped_redis)
    yield mgr


# ---------------------------------------------------------------------------
# 1. register / unregister / get / list_slots
# ---------------------------------------------------------------------------


class TestRegisterGetList:
    """基础 CRUD: 注册 → 读 → 列表 → 注销。"""

    @pytest.mark.asyncio
    async def test_register_returns_warm_slot(self, manager: EmulatorPoolManager) -> None:
        slot = await manager.register("pod-1", "10.0.0.1:5555")
        assert slot.slot_id == "pod-1"
        assert slot.adb_serial == "10.0.0.1:5555"
        assert slot.state == SlotState.WARM

    @pytest.mark.asyncio
    async def test_register_then_get(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        got = await manager.get("pod-1")
        assert got is not None
        assert got.slot_id == "pod-1"
        assert got.state == SlotState.WARM

    @pytest.mark.asyncio
    async def test_get_missing_returns_none(self, manager: EmulatorPoolManager) -> None:
        assert await manager.get("nonexistent") is None

    @pytest.mark.asyncio
    async def test_list_slots_returns_all(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.register("pod-2", "10.0.0.2:5555")
        await manager.register("pod-3", "10.0.0.3:5555")

        slots = await manager.list_slots()
        ids = {s.slot_id for s in slots}
        assert ids == {"pod-1", "pod-2", "pod-3"}
        assert all(s.state == SlotState.WARM for s in slots)

    @pytest.mark.asyncio
    async def test_register_rejects_empty_inputs(self, manager: EmulatorPoolManager) -> None:
        with pytest.raises(PoolError, match="register 需要"):
            await manager.register("", "10.0.0.1:5555")
        with pytest.raises(PoolError, match="register 需要"):
            await manager.register("pod-1", "")

    @pytest.mark.asyncio
    async def test_unregister_removes_slot(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.unregister("pod-1")
        assert await manager.get("pod-1") is None
        assert all(s.slot_id != "pod-1" for s in await manager.list_slots())

    @pytest.mark.asyncio
    async def test_unregister_clears_user_index(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.acquire("u_1", task_id="t_1")
        # 注销 slot 时同时清掉 user 反向索引
        await manager.unregister("pod-1")
        assert await manager.find_user_slot("u_1") is None


# ---------------------------------------------------------------------------
# 2. acquire: 复用 / LRU / 池空 / 状态机
# ---------------------------------------------------------------------------


class TestAcquireReuseAssigned:
    """已有绑定的 user 再 acquire → 直接复用,不再分配新 slot。"""

    @pytest.mark.asyncio
    async def test_reuse_assigned_slot(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.register("pod-2", "10.0.0.2:5555")

        s1 = await manager.acquire("u_1", task_id="t_1")
        assert s1.state == SlotState.ASSIGNED
        assert s1.user_id == "u_1"

        # 同 user 再 acquire → 同一 slot
        s2 = await manager.acquire("u_1", task_id="t_2")
        assert s2.slot_id == s1.slot_id
        assert s2.state == SlotState.ASSIGNED

    @pytest.mark.asyncio
    async def test_reuse_busy_slot(self, manager: EmulatorPoolManager) -> None:
        """BUSY 状态也允许复用(用户串行 - 红线 #6)。"""
        await manager.register("pod-1", "10.0.0.1:5555")
        s1 = await manager.acquire("u_1", task_id="t_1")
        await manager.mark_busy(s1.slot_id, "t_1")

        s2 = await manager.acquire("u_1", task_id="t_2")
        assert s2.slot_id == s1.slot_id
        assert s2.state == SlotState.BUSY

    @pytest.mark.asyncio
    async def test_reuse_warm_slot(self, manager: EmulatorPoolManager) -> None:
        """WARM 状态:也复用(理论上 acquire 后状态会切到 ASSIGNED,但 reuse 路径判定状态)。"""
        await manager.register("pod-1", "10.0.0.1:5555")
        s1 = await manager.acquire("u_1", task_id="t_1")
        # 手工回退到 WARM 模拟"槽位已释放但 user 索引未清"
        await manager.release(s1.slot_id)
        s2 = await manager.acquire("u_1", task_id="t_2")
        # reuse 路径:同 user 仍能找到这个 slot
        assert s2.slot_id == s1.slot_id


class TestAcquireLRU:
    """无绑定时 LRU 选 WARM (created_at 早的优先)。"""

    @pytest.mark.asyncio
    async def test_lru_picks_oldest_warm_slot(self, manager: EmulatorPoolManager) -> None:
        # 倒序注册:pod-3 创建时间最晚,应被最后选
        await manager.register("pod-1", "10.0.0.1:5555")
        await asyncio_sleep_ms(5)  # 保证 created_at 差
        await manager.register("pod-2", "10.0.0.2:5555")
        await asyncio_sleep_ms(5)
        await manager.register("pod-3", "10.0.0.3:5555")

        slot = await manager.acquire("u_x", task_id="t_x")
        # LRU 选最老的 WARM = pod-1
        assert slot.slot_id == "pod-1"

    @pytest.mark.asyncio
    async def test_lru_skips_already_assigned(self, manager: EmulatorPoolManager) -> None:
        """已被另一 user 占的 slot 不应被选。"""
        await manager.register("pod-1", "10.0.0.1:5555")
        await asyncio_sleep_ms(5)
        await manager.register("pod-2", "10.0.0.2:5555")
        await asyncio_sleep_ms(5)
        await manager.register("pod-3", "10.0.0.3:5555")

        # u_a 先抢 pod-1
        await manager.acquire("u_a", task_id="t_a")
        # u_b 应当跳过 pod-1 → 选 pod-2
        slot = await manager.acquire("u_b", task_id="t_b")
        assert slot.slot_id == "pod-2"


class TestAcquireEmptyPool:
    """WARM 槽位 = 0 → 抛 PoolBusyError。"""

    @pytest.mark.asyncio
    async def test_no_warm_slots_raises_busy(self, manager: EmulatorPoolManager) -> None:
        """空池 acquire → PoolBusyError (上游 FastAPI 转 503)。"""
        with pytest.raises(PoolBusyError, match="无 WARM 槽位"):
            await manager.acquire("u_x", task_id="t_x")

    @pytest.mark.asyncio
    async def test_all_slots_dead_raises_busy(self, manager: EmulatorPoolManager) -> None:
        """全 DEAD 状态 → 也算无可用槽位。"""
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.register("pod-2", "10.0.0.2:5555")
        # 全部置 DEAD
        await manager.mark_dead("pod-1", reason="test")
        await manager.mark_dead("pod-2", reason="test")

        with pytest.raises(PoolBusyError):
            await manager.acquire("u_x", task_id="t_x")

    @pytest.mark.asyncio
    async def test_draining_slot_not_picked(self, manager: EmulatorPoolManager) -> None:
        """DRAINING 状态:等回收,不应被 acquire 选中。"""
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.register("pod-2", "10.0.0.2:5555")
        await manager.mark_draining("pod-1")

        slot = await manager.acquire("u_x", task_id="t_x")
        # 只剩 pod-2
        assert slot.slot_id == "pod-2"


# ---------------------------------------------------------------------------
# 3. per-user 独占(红线 #3 / #6)
# ---------------------------------------------------------------------------


class TestPerUserExclusion:
    """同一 user 不可同时绑两个 slot(用户级串行)。"""

    @pytest.mark.asyncio
    async def test_double_acquire_same_user_keeps_one_slot(
        self, manager: EmulatorPoolManager
    ) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.register("pod-2", "10.0.0.2:5555")
        s1 = await manager.acquire("u_1", task_id="t_1")
        s2 = await manager.acquire("u_1", task_id="t_2")
        assert s1.slot_id == s2.slot_id

    @pytest.mark.asyncio
    async def test_different_users_get_different_slots(
        self, manager: EmulatorPoolManager
    ) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.register("pod-2", "10.0.0.2:5555")
        s1 = await manager.acquire("u_1", task_id="t_1")
        s2 = await manager.acquire("u_2", task_id="t_2")
        assert s1.slot_id != s2.slot_id


# ---------------------------------------------------------------------------
# 4. find_user_slot
# ---------------------------------------------------------------------------


class TestFindUserSlot:
    """按 user_id 反向查 slot。"""

    @pytest.mark.asyncio
    async def test_find_user_slot_none_when_not_bound(
        self, manager: EmulatorPoolManager
    ) -> None:
        assert await manager.find_user_slot("u_nobody") is None

    @pytest.mark.asyncio
    async def test_find_user_slot_after_acquire(
        self, manager: EmulatorPoolManager
    ) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        acquired = await manager.acquire("u_1", task_id="t_1")
        found = await manager.find_user_slot("u_1")
        assert found is not None
        assert found.slot_id == acquired.slot_id

    @pytest.mark.asyncio
    async def test_find_user_slot_clears_after_release(
        self, manager: EmulatorPoolManager
    ) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        acquired = await manager.acquire("u_1", task_id="t_1")
        await manager.release(acquired.slot_id)
        assert await manager.find_user_slot("u_1") is None


# ---------------------------------------------------------------------------
# 5. 状态推进
# ---------------------------------------------------------------------------


class TestStateTransitions:
    """mark_busy / release / heartbeat / mark_draining / mark_dead 行为。"""

    @pytest.mark.asyncio
    async def test_mark_busy_warm_to_busy(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        s = await manager.acquire("u_1", task_id="t_1")
        # s 当前 ASSIGNED
        busy = await manager.mark_busy(s.slot_id, "t_1")
        assert busy.state == SlotState.BUSY

    @pytest.mark.asyncio
    async def test_release_busy_to_warm(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        s = await manager.acquire("u_1", task_id="t_1")
        await manager.mark_busy(s.slot_id, "t_1")
        released = await manager.release(s.slot_id)
        assert released.state == SlotState.WARM
        assert released.user_id == ""

    @pytest.mark.asyncio
    async def test_release_clears_user_index(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        s = await manager.acquire("u_1", task_id="t_1")
        await manager.release(s.slot_id)
        # user 索引必须清掉,后续 acquire 才能再分到
        assert await manager.find_user_slot("u_1") is None

    @pytest.mark.asyncio
    async def test_release_unknown_raises(self, manager: EmulatorPoolManager) -> None:
        with pytest.raises(SlotNotFoundError):
            await manager.release("ghost-pod")

    @pytest.mark.asyncio
    async def test_heartbeat_updates_timestamp(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        before = (await manager.get("pod-1")).last_heartbeat
        await asyncio_sleep_ms(10)
        await manager.heartbeat("pod-1")
        after = (await manager.get("pod-1")).last_heartbeat
        assert after > before

    @pytest.mark.asyncio
    async def test_heartbeat_unknown_raises(self, manager: EmulatorPoolManager) -> None:
        with pytest.raises(SlotNotFoundError):
            await manager.heartbeat("ghost-pod")

    @pytest.mark.asyncio
    async def test_heartbeat_rejects_dead(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.mark_dead("pod-1", reason="test")
        with pytest.raises(SlotConflictError, match="DEAD"):
            await manager.heartbeat("pod-1")

    @pytest.mark.asyncio
    async def test_mark_draining_warm_to_draining(
        self, manager: EmulatorPoolManager
    ) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        d = await manager.mark_draining("pod-1")
        assert d.state == SlotState.DRAINING

    @pytest.mark.asyncio
    async def test_mark_draining_from_assigned_rejected(
        self, manager: EmulatorPoolManager
    ) -> None:
        """ASSIGNED → DRAINING 非法(短期分配不该被回收)。"""
        await manager.register("pod-1", "10.0.0.1:5555")
        s = await manager.acquire("u_1", task_id="t_1")
        with pytest.raises(SlotConflictError, match="非法状态转移"):
            await manager.mark_draining(s.slot_id)

    @pytest.mark.asyncio
    async def test_mark_dead_any_state(self, manager: EmulatorPoolManager) -> None:
        """mark_dead 不走 _transition,任何非 DEAD 态都能直接标 DEAD。"""
        await manager.register("pod-1", "10.0.0.1:5555")
        s = await manager.acquire("u_1", task_id="t_1")
        await manager.mark_busy(s.slot_id, "t_1")
        d = await manager.mark_dead(s.slot_id, reason="oom")
        assert d is not None
        assert d.state == SlotState.DEAD
        assert "oom" in d.notes

    @pytest.mark.asyncio
    async def test_mark_dead_clears_user_index(self, manager: EmulatorPoolManager) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        s = await manager.acquire("u_1", task_id="t_1")
        await manager.mark_dead(s.slot_id, reason="test")
        assert await manager.find_user_slot("u_1") is None

    @pytest.mark.asyncio
    async def test_mark_dead_missing_returns_none(
        self, manager: EmulatorPoolManager
    ) -> None:
        result = await manager.mark_dead("ghost-pod", reason="x")
        assert result is None


# ---------------------------------------------------------------------------
# 6. reap_dead / reap_idle
# ---------------------------------------------------------------------------


class TestReap:
    """心跳超时的标 DEAD,WARM 闲置超时的标 DRAINING。"""

    @pytest.mark.asyncio
    async def test_reap_dead_marks_stale_slots(
        self, manager: EmulatorPoolManager
    ) -> None:
        await manager.register("pod-1", "10.0.0.1:5555")
        await manager.register("pod-2", "10.0.0.2:5555")

        # 手工把 pod-1 的心跳拨到很久以前
        slot = await manager.get("pod-1")
        slot.last_heartbeat = time.time() - 9999
        # 写回(用 _get_redis 的内部接口)
        from meal_agent.pool import manager as mgr_mod

        r = await manager._get_redis()
        async with r.pipeline(transaction=True) as pipe:
            pipe.hset(manager._slot_key("pod-1"), "last_heartbeat", f"{slot.last_heartbeat:.6f}")
            await pipe.execute()

        # default dead_after=30s, pod-1 必超时
        dead = await manager.reap_dead()
        assert "pod-1" in dead

        # pod-2 心跳新鲜,不动
        pod2 = await manager.get("pod-2")
        assert pod2.state == SlotState.WARM

    @pytest.mark.asyncio
    async def test_reap_idle_requires_excess(self, manager: EmulatorPoolManager) -> None:
        """WARM 槽位数 <= max_idle_pods 时不回收。"""
        # 注册 5 个 slot
        for i in range(5):
            await manager.register(f"pod-{i}", f"10.0.0.{i}:5555")
        # max_idle_pods default=10,5 < 10,不应回收
        reaped = await manager.reap_idle()
        assert reaped == []


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


async def asyncio_sleep_ms(ms: int) -> None:
    import asyncio

    await asyncio.sleep(ms / 1000.0)
