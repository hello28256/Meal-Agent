"""EmulatorPoolManager — 槽位分配/释放/心跳/失败转移(按 ADR 0005 §2)。

数据布局(Redis):
- 槽位 hash:   pool:slot:<slot_id>           HASH 序列化 EmulatorSlot.to_dict()
- 用户索引:    pool:user:<user_id>           STRING slot_id(反向索引,per-user 独占强约束)
- 槽位 set:    pool:slots                    SET 全部 slot_id 集合,便于扫描

并发控制:
- 用 Redis Lua 脚本做"读+判+改"原子操作,避免 Python 侧 race
- per-user 独占由 SETNX pool:user:<user_id> 保证

失败转移:
- Pod 心跳超时 -> manager 把槽位标 DEAD
- 任务快照 task:state:<task_id> 仍在 Redis -> MQ 重入队后,新 Pod 拿到任务从断点续跑
- 本模块只负责"释放占用",任务重投由 tasks/runner 配合
"""

from __future__ import annotations

import time

import redis.asyncio as aioredis
from loguru import logger

from meal_agent.config import settings
from meal_agent.pool.slot import EmulatorSlot, SlotState, can_transition

# Redis key 模板
_SLOTS_INDEX_KEY = "pool:slots"           # SET of slot_id
_SLOT_HASH_TMPL = "{prefix}{slot_id}"     # HASH key
_USER_INDEX_TMPL = "{prefix}{user_id}"    # STRING value=slot_id


# ---------------------------------------------------------------------------
# Lua 脚本 — 原子操作
# ---------------------------------------------------------------------------
# 为什么用 Lua?
# - Redis 单线程,Lua 块内的所有命令对其他客户端原子可见
# - 避免 "GET-then-SET" 的 race(多 Pod 同时抢同一 slot)
#
# 参数:
#   KEYS[1] = pool:user:<user_id>
#   KEYS[2] = pool:slot:<slot_id>
#   ARGV[1] = user_id
#   ARGV[2] = task_id
#   ARGV[3] = now (秒,浮点字符串)
# 返回:
#   1: 成功;0: user 已绑其他 slot;-1: slot 状态不是 WARM
_LUA_ATOMIC_ASSIGN = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    local bound = redis.call('GET', KEYS[1])
    if bound ~= ARGV[4] then
        return 0
    end
end
local state = redis.call('HGET', KEYS[2], 'state')
if state ~= 'WARM' then
    return -1
end
redis.call('HSET', KEYS[2],
    'state', 'ASSIGNED',
    'user_id', ARGV[1],
    'task_id', ARGV[2],
    'last_active', ARGV[3],
    'last_heartbeat', ARGV[3])
redis.call('SET', KEYS[1], ARGV[4])
return 1
"""

# ARGV[4] = slot_id(给上面的"check bound==slot_id"用,允许同 user 续约同一 slot)


class PoolError(Exception):
    """池操作失败基类。"""


class PoolBusyError(PoolError):
    """没有空闲 WARM 槽位可分配。"""


class SlotNotFoundError(PoolError):
    """指定 slot_id 不在池中。"""


class SlotConflictError(PoolError):
    """用户已绑定其他 slot 或状态转移非法。"""


class EmulatorPoolManager:
    """模拟器池控制器 — 所有槽位生命周期操作的统一入口。

    用法:
        mgr = EmulatorPoolManager()
        slot = await mgr.register("pod-1", "10.0.1.5:5555")   # K8s scheduler 启动 Pod 时调
        s2   = await mgr.acquire("u_123", task_id="t_001")    # state_machine 取任务前调
        await mgr.mark_busy(s2.slot_id, "t_001")
        await mgr.release(s2.slot_id)                          # 任务结束
    """

    def __init__(self, redis_url: str | None = None) -> None:
        self._redis_url = redis_url or settings.redis_url
        self._slot_prefix = settings.pool_slot_state_redis_prefix
        self._user_prefix = settings.pool_user_index_redis_prefix
        self._dead_after = settings.pool_heartbeat_dead_after_seconds
        self._idle_ttl = settings.pool_idle_ttl_seconds
        self._redis: aioredis.Redis | None = None

    async def _get_redis(self) -> aioredis.Redis:
        if self._redis is None:
            # 槽位 hash 字段是字符串,这里走 decode_responses=True 简化
            self._redis = aioredis.from_url(
                self._redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_timeout=3.0,
                socket_connect_timeout=3.0,
            )
        return self._redis

    def _slot_key(self, slot_id: str) -> str:
        return _SLOT_HASH_TMPL.format(prefix=self._slot_prefix, slot_id=slot_id)

    def _user_key(self, user_id: str) -> str:
        return _USER_INDEX_TMPL.format(prefix=self._user_prefix, user_id=user_id)

    # ------------------------------------------------------------------
    # 注册 / 注销
    # ------------------------------------------------------------------

    async def register(self, slot_id: str, adb_serial: str, *, notes: str = "") -> EmulatorSlot:
        """新 Pod 启动时调用 — 写 hash + 加入索引 set。状态置 WARM。"""
        if not slot_id or not adb_serial:
            raise PoolError("register 需要 slot_id + adb_serial")

        slot = EmulatorSlot(
            slot_id=slot_id,
            adb_serial=adb_serial,
            state=SlotState.WARM,
            notes=notes,
        )
        r = await self._get_redis()
        async with r.pipeline(transaction=True) as pipe:
            pipe.hset(self._slot_key(slot_id), mapping=_to_str_mapping(slot.to_dict()))
            pipe.sadd(_SLOTS_INDEX_KEY, slot_id)
            await pipe.execute()

        logger.info("[pool] register slot_id={} adb={} -> WARM", slot_id, adb_serial)
        return slot

    async def unregister(self, slot_id: str) -> None:
        """Pod 退出时调用 — 清 hash + 反向索引 + 索引 set。"""
        slot = await self.get(slot_id)
        r = await self._get_redis()
        async with r.pipeline(transaction=True) as pipe:
            pipe.delete(self._slot_key(slot_id))
            pipe.srem(_SLOTS_INDEX_KEY, slot_id)
            if slot is not None and slot.user_id:
                # 仅当反向索引仍指向本 slot 时才删,避免误删别的 slot 持有的索引
                user_key = self._user_key(slot.user_id)
                pipe.eval(
                    "if redis.call('GET', KEYS[1]) == ARGV[1] then "
                    "return redis.call('DEL', KEYS[1]) end return 0",
                    1, user_key, slot_id,
                )
            await pipe.execute()
        logger.info("[pool] unregister slot_id={}", slot_id)

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------

    async def get(self, slot_id: str) -> EmulatorSlot | None:
        """读单个槽位(不存在返回 None)。"""
        r = await self._get_redis()
        raw = await r.hgetall(self._slot_key(slot_id))
        if not raw:
            return None
        return EmulatorSlot.from_dict(raw)

    async def list_slots(self) -> list[EmulatorSlot]:
        """读全部槽位。规模大时建议改用 SSCAN 分批。"""
        r = await self._get_redis()
        ids = await r.smembers(_SLOTS_INDEX_KEY)
        if not ids:
            return []
        async with r.pipeline(transaction=False) as pipe:
            for sid in ids:
                pipe.hgetall(self._slot_key(sid))
            rows = await pipe.execute()
        return [EmulatorSlot.from_dict(row) for row in rows if row]

    async def find_user_slot(self, user_id: str) -> EmulatorSlot | None:
        """按 user_id 找当前绑定的 slot(per-user 独占的反向查询)。"""
        r = await self._get_redis()
        sid = await r.get(self._user_key(user_id))
        if not sid:
            return None
        return await self.get(sid)

    # ------------------------------------------------------------------
    # 分配 / 释放 / 状态推进
    # ------------------------------------------------------------------

    async def acquire(self, user_id: str, *, task_id: str = "") -> EmulatorSlot:
        """为 user_id 分配一个槽位(优先复用已绑定 slot,否则 LRU 选 WARM)。

        per-user 独占强约束:
        - user_id 已有绑定 slot -> 直接返回那个(同 task_id 续约 / 不同 task_id 但同 user)
        - user_id 未绑定 -> 从 WARM 池里挑一个,LRU(created_at 最早)

        Raises:
            PoolBusyError: 池里没有 WARM 槽位可用。
            SlotConflictError: 选中的 slot 在原子提交瞬间被别人抢走(可重试)。
        """
        # 1. 已绑定?直接返回(支持 user 在多任务间复用同一 Pod)
        existing = await self.find_user_slot(user_id)
        if existing is not None and existing.state in (
            SlotState.WARM, SlotState.ASSIGNED, SlotState.BUSY,
        ):
            logger.debug(
                "[pool] acquire 复用 user_id={} slot_id={} state={}",
                user_id, existing.slot_id, existing.state.value,
            )
            # 复用时刷一下心跳 + last_active,防止被 idle reaper 误回收
            await self._touch(existing.slot_id, task_id=task_id, user_id=user_id)
            existing = await self.get(existing.slot_id)
            if existing is None:
                raise SlotNotFoundError(f"acquire 复用瞬间槽位消失 slot_id={user_id}")
            return existing

        # 2. 新分配:LRU 选 WARM
        slots = await self.list_slots()
        warm_pool = [s for s in slots if s.state == SlotState.WARM]
        if not warm_pool:
            raise PoolBusyError(f"无 WARM 槽位可分配 user_id={user_id} total_slots={len(slots)}")

        # LRU:created_at 早 = 优先(让老 Pod 先被复用,新 Pod 留给突发流量)
        warm_pool.sort(key=lambda s: s.created_at)

        now_str = f"{time.time():.6f}"
        r = await self._get_redis()
        for candidate in warm_pool:
            result = await r.eval(
                _LUA_ATOMIC_ASSIGN,
                2,
                self._user_key(user_id),
                self._slot_key(candidate.slot_id),
                user_id,
                task_id,
                now_str,
                candidate.slot_id,
            )
            if result == 1:
                logger.info(
                    "[pool] acquire user_id={} slot_id={} task_id={}",
                    user_id, candidate.slot_id, task_id,
                )
                acquired = await self.get(candidate.slot_id)
                if acquired is None:
                    raise SlotNotFoundError(
                        f"acquire 成功但回读槽位为空 slot_id={candidate.slot_id}"
                    )
                return acquired
            # result==0:user 已绑别的 slot;result==-1:slot 被别人抢了或不是 WARM
            logger.debug(
                "[pool] Lua acquire 失败 user_id={} slot_id={} ret={}",
                user_id, candidate.slot_id, result,
            )

        raise PoolBusyError(f"所有 WARM 槽位都被并发抢走 user_id={user_id}")

    async def mark_busy(self, slot_id: str, task_id: str) -> EmulatorSlot:
        """ASSIGNED -> BUSY(任务真正开始执行)。"""
        return await self._transition(slot_id, SlotState.BUSY, task_id=task_id)

    async def release(self, slot_id: str) -> EmulatorSlot:
        """BUSY/ASSIGNED -> WARM,清掉 user_id 反向索引。"""
        slot = await self.get(slot_id)
        if slot is None:
            raise SlotNotFoundError(f"release 找不到 slot_id={slot_id}")

        if not can_transition(slot.state, SlotState.WARM):
            raise SlotConflictError(
                f"release 非法转移 slot_id={slot_id} state={slot.state.value} -> WARM"
            )

        user_id = slot.user_id
        now_str = f"{time.time():.6f}"
        r = await self._get_redis()
        async with r.pipeline(transaction=True) as pipe:
            pipe.hset(
                self._slot_key(slot_id),
                mapping={
                    "state": SlotState.WARM.value,
                    "user_id": "",
                    "task_id": "",
                    "last_active": now_str,
                    "last_heartbeat": now_str,
                },
            )
            if user_id:
                # 仅当反向索引仍指向本 slot 才删
                pipe.eval(
                    "if redis.call('GET', KEYS[1]) == ARGV[1] then "
                    "return redis.call('DEL', KEYS[1]) end return 0",
                    1, self._user_key(user_id), slot_id,
                )
            await pipe.execute()

        logger.info("[pool] release slot_id={} freed user_id={}", slot_id, user_id)
        final = await self.get(slot_id)
        if final is None:
            raise SlotNotFoundError(f"release 后回读为空 slot_id={slot_id}")
        return final

    async def heartbeat(self, slot_id: str) -> EmulatorSlot:
        """Pod 心跳上报 — 刷新 last_heartbeat。状态不变。"""
        slot = await self.get(slot_id)
        if slot is None:
            raise SlotNotFoundError(f"heartbeat 找不到 slot_id={slot_id}")
        if slot.state == SlotState.DEAD:
            raise SlotConflictError(f"heartbeat 拒绝 DEAD 槽位 slot_id={slot_id}")

        now_str = f"{time.time():.6f}"
        r = await self._get_redis()
        await r.hset(self._slot_key(slot_id), "last_heartbeat", now_str)
        slot.last_heartbeat = float(now_str)
        return slot

    async def mark_dead(self, slot_id: str, *, reason: str = "") -> EmulatorSlot | None:
        """主动标 DEAD(心跳 reaper 或运维 API 调)。

        清反向索引,以便 acquire 立刻能分新槽。
        任务快照 task:state:<task_id> 留给上层 runner 处理重投。

        Returns:
            EmulatorSlot 终态;不存在返回 None。
        """
        slot = await self.get(slot_id)
        if slot is None:
            return None

        user_id = slot.user_id
        now_str = f"{time.time():.6f}"
        r = await self._get_redis()
        async with r.pipeline(transaction=True) as pipe:
            pipe.hset(
                self._slot_key(slot_id),
                mapping={
                    "state": SlotState.DEAD.value,
                    "user_id": "",
                    "notes": (slot.notes + "|" if slot.notes else "") + f"dead:{reason}",
                    "last_heartbeat": now_str,
                },
            )
            if user_id:
                pipe.eval(
                    "if redis.call('GET', KEYS[1]) == ARGV[1] then "
                    "return redis.call('DEL', KEYS[1]) end return 0",
                    1, self._user_key(user_id), slot_id,
                )
            await pipe.execute()

        logger.warning(
            "[pool] mark_dead slot_id={} prev_state={} reason={}",
            slot_id, slot.state.value, reason,
        )
        return await self.get(slot_id)

    async def mark_draining(self, slot_id: str) -> EmulatorSlot:
        """WARM -> DRAINING(等待 K8s 触发 Pod 优雅退出)。"""
        return await self._transition(slot_id, SlotState.DRAINING)

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------

    async def _transition(
        self,
        slot_id: str,
        new_state: SlotState,
        *,
        task_id: str | None = None,
    ) -> EmulatorSlot:
        """通用状态转移 — 严格校验 _ALLOWED_TRANSITIONS。"""
        slot = await self.get(slot_id)
        if slot is None:
            raise SlotNotFoundError(f"_transition 找不到 slot_id={slot_id}")
        if not can_transition(slot.state, new_state):
            raise SlotConflictError(
                f"非法状态转移 slot_id={slot_id} {slot.state.value} -> {new_state.value}"
            )

        now_str = f"{time.time():.6f}"
        updates = {
            "state": new_state.value,
            "last_active": now_str,
            "last_heartbeat": now_str,
        }
        if task_id is not None:
            updates["task_id"] = task_id

        r = await self._get_redis()
        await r.hset(self._slot_key(slot_id), mapping=updates)
        logger.info(
            "[pool] transition slot_id={} {} -> {} task_id={}",
            slot_id, slot.state.value, new_state.value, task_id or slot.task_id,
        )
        result = await self.get(slot_id)
        if result is None:
            raise SlotNotFoundError(f"_transition 后回读为空 slot_id={slot_id}")
        return result

    async def _touch(
        self,
        slot_id: str,
        *,
        task_id: str = "",
        user_id: str = "",
    ) -> None:
        """刷新 last_active + last_heartbeat(不改 state),acquire 复用时调。"""
        now_str = f"{time.time():.6f}"
        updates: dict[str, str] = {
            "last_active": now_str,
            "last_heartbeat": now_str,
        }
        if task_id:
            updates["task_id"] = task_id
        if user_id:
            updates["user_id"] = user_id
        r = await self._get_redis()
        await r.hset(self._slot_key(slot_id), mapping=updates)

    # ------------------------------------------------------------------
    # 维护操作 — lifecycle 模块调用
    # ------------------------------------------------------------------

    async def reap_dead(self) -> list[str]:
        """扫描全部槽位 — 心跳超时的标 DEAD。返回被处理的 slot_id 列表。"""
        slots = await self.list_slots()
        now = time.time()
        dead_ids: list[str] = []
        for s in slots:
            if s.state == SlotState.DEAD:
                continue
            if s.is_alive(dead_after_seconds=self._dead_after, now=now):
                continue
            await self.mark_dead(
                s.slot_id,
                reason=f"heartbeat_timeout_{int(now - s.last_heartbeat)}s",
            )
            dead_ids.append(s.slot_id)
        return dead_ids

    async def reap_idle(self) -> list[str]:
        """扫描 WARM 槽位 — 闲置超时的标 DRAINING。返回被处理的 slot_id 列表。

        触发条件:WARM 状态 + 距上次任务 >= idle_ttl_seconds + WARM 槽位数 > max_idle_pods
        最后一条防止把池子缩到 0。
        """
        slots = await self.list_slots()
        warm_slots = [s for s in slots if s.state == SlotState.WARM]
        if len(warm_slots) <= settings.pool_max_idle_pods:
            return []

        now = time.time()
        # 按 last_active 升序 — 优先回收最久没用的
        warm_slots.sort(key=lambda s: s.last_active)
        excess = len(warm_slots) - settings.pool_max_idle_pods
        reaped: list[str] = []
        for s in warm_slots[:excess]:
            if not s.is_idle_too_long(idle_ttl_seconds=self._idle_ttl, now=now):
                continue
            try:
                await self.mark_draining(s.slot_id)
                reaped.append(s.slot_id)
            except SlotConflictError as e:
                logger.debug("[pool] reap_idle 转移失败(已被占用): {}", e)
        return reaped

    async def close(self) -> None:
        """关闭 Redis 连接(lifespan 收尾)。"""
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None


# ---------------------------------------------------------------------------
# 单例 — FastAPI lifespan 持有,routes 复用
# ---------------------------------------------------------------------------


_manager: EmulatorPoolManager | None = None


def get_manager() -> EmulatorPoolManager:
    """获取进程级单例(测试时可 monkeypatch 这个函数)。"""
    global _manager
    if _manager is None:
        _manager = EmulatorPoolManager()
    return _manager


def reset_manager() -> None:
    """测试用 — 清单例,下次 get_manager 重新初始化。"""
    global _manager
    _manager = None


# ---------------------------------------------------------------------------
# 私有工具
# ---------------------------------------------------------------------------


def _to_str_mapping(d: dict) -> dict[str, str]:
    """把 dict 全部 value 转成 str(Redis hash 只接受 bytes/str/int/float)。"""
    return {k: str(v) for k, v in d.items()}


__all__ = [
    "EmulatorPoolManager",
    "PoolBusyError",
    "PoolError",
    "SlotConflictError",
    "SlotNotFoundError",
    "get_manager",
    "reset_manager",
]
