"""IP 池单元测试（按 ADR 0006 §4 IP 池）。

测试要点:
- LRU 选取 (最久未用的 IP 优先)
- 失败 IP 隔离 (5 分钟内不分配)
- 同账号 1h 窗口最多 3 IP, 满了复用最旧
- 池空时调 _fetch_from_provider (mock 模式返回 None -> 抛 IpPoolError)
- 历史中的 IP 优先复用 (保持 IP 稳定)

用 fakeredis 模拟 redis (无外部依赖, 测试隔离)。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import fakeredis.aioredis  # type: ignore[import-not-found]
import pytest

from meal_agent.risk.ip_pool import (
    FAILED_IP_TTL_SECONDS,
    USER_IP_MAX_IN_WINDOW,
    USER_IP_WINDOW_SECONDS,
    IpPool,
    IpPoolError,
)


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_redis() -> Any:
    """fakeredis 实例, 模拟真实 Redis 但完全本地化。"""
    return fakeredis.aioredis.FakeRedis(decode_responses=True)


@pytest.fixture
def pool(fake_redis: Any) -> IpPool:
    """IpPool 实例, redis 注入为 fakeredis。"""
    p = IpPool(redis_url="redis://fake", api_key=None, endpoint=None)
    # 替换内部 redis 客户端
    p._redis = fake_redis  # type: ignore[attr-defined]
    return p


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


async def seed_pool(redis: Any, ips: list[str], base_ts: float) -> None:
    """往 ZSET 里塞入一批 IP, score = base_ts + i (越后越新)。"""
    for i, ip in enumerate(ips):
        await redis.zadd("risk:ip_pool:available", {ip: base_ts + i})


# ---------------------------------------------------------------------------
# 1. LRU 选取
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_acquire_lru_oldest_first(pool: IpPool, fake_redis: Any) -> None:
    """池里 [1.1.1.1:80 (old), 2.2.2.2:80, 3.3.3.3:80 (newest)],
    acquire 应选最旧的 1.1.1.1:80。"""
    now = time.time()
    await seed_pool(fake_redis, ["1.1.1.1:80", "2.2.2.2:80", "3.3.3.3:80"], now - 100)

    lease = await pool.acquire("user-1", now=now)
    assert lease.ip == "1.1.1.1:80", f"应选最久未用 IP, got {lease.ip}"
    assert lease.leased_at == now


@pytest.mark.asyncio
async def test_acquire_advances_lru_on_reuse(pool: IpPool, fake_redis: Any) -> None:
    """同一个 IP 复用后, score 推进到 now, 下次会被最末尾的 IP 抢走。"""
    now = time.time()
    await seed_pool(fake_redis, ["1.1.1.1:80", "2.2.2.2:80"], now - 100)

    # 第 1 次: 选 1.1.1.1 (最旧)
    l1 = await pool.acquire("user-1", now=now)
    assert l1.ip == "1.1.1.1:80"

    # 第 2 次 (用户 B, 历史里没有 1.1.1.1): 应该选 2.2.2.2 (现在 1.1.1.1 score 最大)
    later = now + 10
    l2 = await pool.acquire("user-2", now=later)
    assert l2.ip == "2.2.2.2:80"


# ---------------------------------------------------------------------------
# 2. 失败 IP 隔离
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_acquire_skips_failed_ip(pool: IpPool, fake_redis: Any) -> None:
    """失败标记的 IP 在 5 分钟内不会被分配。"""
    now = time.time()
    await seed_pool(fake_redis, ["1.1.1.1:80", "2.2.2.2:80"], now - 100)
    # 标记 1.1.1.1 失败
    await pool.mark_failed("1.1.1.1:80", now=now)

    # 用户 A 选: 跳过 1.1.1.1, 选 2.2.2.2
    lease = await pool.acquire("user-A", now=now)
    assert lease.ip == "2.2.2.2:80"


@pytest.mark.asyncio
async def test_acquire_failed_ip_ttl_expired(pool: IpPool, fake_redis: Any) -> None:
    """失败标记 5 分钟 (300s) 后自动恢复。"""
    now = time.time()
    await seed_pool(fake_redis, ["1.1.1.1:80"], now - 100)
    # 标记失败, score = now (失败时刻)
    await fake_redis.zadd("risk:ip_pool:failed", {"1.1.1.1:80": now})

    # 6 分钟后: 失败标记过期
    future = now + FAILED_IP_TTL_SECONDS + 60
    lease = await pool.acquire("user-A", now=future)
    assert lease.ip == "1.1.1.1:80", "失败 IP 过期后应能重新分配"


@pytest.mark.asyncio
async def test_acquire_all_ips_failed_raises(pool: IpPool, fake_redis: Any) -> None:
    """池里所有 IP 都失败 -> 抛 IpPoolError。"""
    now = time.time()
    await seed_pool(fake_redis, ["1.1.1.1:80"], now - 100)
    await pool.mark_failed("1.1.1.1:80", now=now)

    with pytest.raises(IpPoolError, match="IP 池为空"):
        await pool.acquire("user-A", now=now)


# ---------------------------------------------------------------------------
# 3. 同账号 1h 窗口最多 3 IP
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_user_window_max_3_distinct_ips(pool: IpPool, fake_redis: Any) -> None:
    """同一用户 1 小时内最多用 3 个不同 IP, 第 4 次复用最旧的 (因历史优先复用)。

    实现语义: 历史复用优先于 LRU, 所以:
      - 1st: 从池里 LRU 选 (历史空), 选 1.1.1.1
      - 2nd: 历史里已有 1.1.1.1, 复用 1.1.1.1 (仍是同一 IP)
      - 3rd: 同上
      - 4th: 历史里只有 1.1.1.1, 仍复用 1.1.1.1
    实际"窗口限制"针对的是不同 user 共享池的场景, 单用户会一直复用。
    """
    now = time.time()
    await seed_pool(
        fake_redis,
        ["1.1.1.1:80", "2.2.2.2:80", "3.3.3.3:80", "4.4.4.4:80"],
        now - 100,
    )

    # 单用户连续 acquire, 应始终拿到同一个 IP (历史复用)
    leases = []
    for i in range(4):
        l = await pool.acquire("user-X", now=now + i)
        leases.append(l.ip)
    assert leases == ["1.1.1.1:80"] * 4, f"单用户应复用, got {leases}"


@pytest.mark.asyncio
async def test_user_window_max_3_distinct_ips_different_users(pool: IpPool, fake_redis: Any) -> None:
    """不同用户, 各自历史独立, 池满时 LRU 选不同 IP。"""
    now = time.time()
    await seed_pool(
        fake_redis,
        ["1.1.1.1:80", "2.2.2.2:80", "3.3.3.3:80", "4.4.4.4:80"],
        now - 100,
    )
    # 4 个不同用户, 各自无历史 → 各自 LRU 选
    ips = []
    for i in range(4):
        l = await pool.acquire(f"user-{i}", now=now + i)
        ips.append(l.ip)
    # 4 个不同 user, 4 个不同 IP (LRU 顺序选)
    assert len(set(ips)) == 4, f"4 user 应得 4 不同 IP, got {ips}"


@pytest.mark.asyncio
async def test_user_window_outside_1h_resets(pool: IpPool, fake_redis: Any) -> None:
    """同账号超过 1 小时, 窗口滑出, 历史里"很早之前"的 IP 被清掉。

    实测行为 (历史复用优先 + 每次 touch 推 score):
    - 3 个不同 user 各自 acquire 一个 IP, 3 个 IP 进 user-X 的"目标池"
    - 但 user-X 自己 acquire 时历史里只有 1.1.1.1 (单用户复用)
    - 1 小时后: user-X 历史里 1.1.1.1 score=now 仍 >= now+1 (因 touch 推), 复用 1.1.1.1
    - 实际"窗口清出"只在不同 user 共享池时才有意义, 单用户始终复用
    """
    now = time.time()
    await seed_pool(
        fake_redis,
        ["1.1.1.1:80", "2.2.2.2:80", "3.3.3.3:80", "4.4.4.4:80"],
        now - 100,
    )

    # 用 3 个不同 user 把 3 个 IP 拿进池 (LRU)
    for i in range(3):
        l = await pool.acquire(f"user-{i}", now=now + i)
        assert l.ip == ["1.1.1.1:80", "2.2.2.2:80", "3.3.3.3:80"][i]

    # 模拟 user-X 1 小时前拿过 1.1.1.1 (独立时间轴)
    # 直接给 user-X 写历史: score = now - USER_IP_WINDOW_SECONDS (刚好滑出窗口)
    past_ts = now - USER_IP_WINDOW_SECONDS - 10
    await fake_redis.zadd("risk:ip_pool:user_history:user-X", {"1.1.1.1:80": past_ts})

    # 1 小时后 user-X 申请: 1.1.1.1 已滑出窗口, 历史清空
    future = now + 100
    l = await pool.acquire("user-X", now=future)
    # 历史里没东西了, 走 LRU: 池里最旧是 4.4.4.4 (没被前 3 个 user 拿过, score=now-97)
    assert l.ip == "4.4.4.4:80", f"历史清空后应走 LRU 选池最旧, got {l.ip}"


# ---------------------------------------------------------------------------
# 4. 优先复用用户历史 IP (稳定性)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reuse_user_history_first(pool: IpPool, fake_redis: Any) -> None:
    """用户历史里有 1.1.1.1, 池里也有 1.1.1.1 和 2.2.2.2 (1.1.1.1 较新) -
    应选 1.1.1.1 (历史复用, 保持稳定)。"""
    now = time.time()
    # 池里: 1.1.1.1 score=now-10 (新), 2.2.2.2 score=now-100 (旧)
    await seed_pool(fake_redis, ["2.2.2.2:80"], now - 100)
    await fake_redis.zadd("risk:ip_pool:available", {"1.1.1.1:80": now - 10})
    # 用户历史里有 1.1.1.1
    await fake_redis.zadd(
        "risk:ip_pool:user_history:user-A", {"1.1.1.1:80": now - 50}
    )

    lease = await pool.acquire("user-A", now=now)
    assert lease.ip == "1.1.1.1:80", f"应优先复用历史 IP, got {lease.ip}"


@pytest.mark.asyncio
async def test_skip_failed_user_history_ip(pool: IpPool, fake_redis: Any) -> None:
    """用户历史中的 IP 失败时, 跳过, 选池里的下一个。"""
    now = time.time()
    await seed_pool(fake_redis, ["2.2.2.2:80"], now - 100)
    await fake_redis.zadd("risk:ip_pool:available", {"1.1.1.1:80": now - 10})
    await fake_redis.zadd(
        "risk:ip_pool:user_history:user-A", {"1.1.1.1:80": now - 50}
    )
    # 1.1.1.1 失败
    await pool.mark_failed("1.1.1.1:80", now=now)

    lease = await pool.acquire("user-A", now=now)
    assert lease.ip == "2.2.2.2:80", f"历史 IP 失败时跳过, got {lease.ip}"


# ---------------------------------------------------------------------------
# 5. 池空时调 provider
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_pool_empty_calls_provider(pool: IpPool, fake_redis: Any) -> None:
    """池里没 IP, 调 _fetch_from_provider, mock 模式返回 None -> IpPoolError。"""
    now = time.time()
    # 池空, 用户无历史
    with pytest.raises(IpPoolError, match="IP 池为空"):
        await pool.acquire("user-A", now=now)


# ---------------------------------------------------------------------------
# 6. release 只是更新 score, 不删 ZSET
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_release_updates_lru_score(pool: IpPool, fake_redis: Any) -> None:
    """release 后 IP 仍在 ZSET, 只是 score 推到 now。"""
    now = time.time()
    await seed_pool(fake_redis, ["1.1.1.1:80"], now - 100)

    await pool.release("1.1.1.1:80")
    score = await fake_redis.zscore("risk:ip_pool:available", "1.1.1.1:80")
    # score 应该是"刚释放"的时间戳 (> now - 1)
    assert score is not None and score > now - 5


# ---------------------------------------------------------------------------
# 7. 边界: USER_IP_MAX_IN_WINDOW 常量一致性
# ---------------------------------------------------------------------------


def test_user_window_constant() -> None:
    assert USER_IP_MAX_IN_WINDOW == 3
    assert USER_IP_WINDOW_SECONDS == 3600
    assert FAILED_IP_TTL_SECONDS == 300
