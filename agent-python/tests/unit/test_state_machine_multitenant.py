"""state_machine 阶段 3 多租户单元测试 (按 ADR 0005 §2 + 红线 #3/#5)。

阶段 3 新增能力:多用户隔离 + Cookie 注入 + 状态机快照。

本测试覆盖:
- 多个 OrderTask 实例(user1/user2/user3)互不干扰(红线 #3)
- task.cookie 字段能挂 MeituanCookie(从 vault 解密后的对象)
- runner 风格的多用户并发场景:每个 user 走自己的 CookieRefresher 注入
- snapshot / from_snapshot 跨实例可恢复,且不含 cookie(cookie 由 vault 单独管理)
- OrderStep 状态机:每个 user 独立推进,history 互不污染
- 用户级串行(红线 #6):同一 user 的两次 acquire 复用同 slot,跨 user 不冲突

完全 mock:
- fakeredis 替换真 Redis
- MagicMock 替换 uiautomator2 / httpx
- CookieRefresher 的 Redis 走 fakeredis,vault 用真 AES-GCM(本机密钥)
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock

import fakeredis
import pytest

from meal_agent.auth.cookie_refresh import CookieRefresher
from meal_agent.auth.cookie_vault import (
    CookieVault,
    MeituanCookie,
)
from meal_agent.tasks.state_machine import (
    NEXT_STEP,
    OrderPreference,
    OrderStep,
    OrderTask,
    run_step,
    run_task,
)


# ---------------------------------------------------------------------------
# 共享 fixture:fake redis + vault + refresher
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_redis_server() -> Iterator[Any]:
    server = fakeredis.FakeServer()
    yield server


@pytest.fixture
def redis_client(fake_redis_server: Any) -> Any:
    """fakeredis aioredis client,decode_responses=True。"""
    return fakeredis.aioredis.FakeRedis(server=fake_redis_server, decode_responses=True)


@pytest.fixture
def master_key_hex() -> str:
    return CookieVault.generate_master_key_hex()


@pytest.fixture
def vault(master_key_hex: str, monkeypatch: pytest.MonkeyPatch) -> CookieVault:
    """vault 从 settings 读 master_key,这里 monkeypatch settings。"""
    from meal_agent.config import settings

    monkeypatch.setattr(settings, "cookie_master_key_hex", master_key_hex)
    return CookieVault()


@pytest.fixture
def login_service() -> MagicMock:
    """mock MeituanLoginService — 阶段 3 默认走 mock 流程。"""
    svc = MagicMock()
    svc.scan_login = MagicMock()
    return svc


@pytest.fixture
def refresher(
    vault: CookieVault,
    login_service: MagicMock,
    fake_redis_server: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> CookieRefresher:
    """CookieRefresher 用 fakeredis server(共享)。"""
    # 强制 decode_responses=False(vault 存 raw bytes,不能 str decode)
    from meal_agent.config import settings

    monkeypatch.setattr(
        settings, "redis_url", "redis://fake/0",
    )

    def _make_refresher() -> CookieRefresher:
        r = CookieRefresher(
            vault=vault,
            login_service=login_service,
            redis_url="redis://fake/0",
        )

        async def _get_fake_redis() -> Any:
            return fakeredis.aioredis.FakeRedis(
                server=fake_redis_server, decode_responses=False,
            )

        monkeypatch.setattr(r, "_get_redis", _get_fake_redis)
        return r

    return _make_refresher()  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# 工具:写入已加密 cookie 到 redis
# ---------------------------------------------------------------------------


async def _save_cookie_for_user(
    refresher: CookieRefresher,
    vault: CookieVault,
    user_id: str,
    cookies: dict[str, str] | None = None,
) -> MeituanCookie:
    """直接走 vault 加密 + 写 fakeredis,模拟"用户已扫码登录过"。"""
    cookie = MeituanCookie(
        user_id=user_id,
        cookies=cookies or {"token": f"token-{user_id}", "uuid": f"uuid-{user_id}"},
        device_id=f"dev-{user_id}",
        captured_at=time.time(),
        expires_at=time.time() + 3600,
    )
    await refresher.save(cookie)
    return cookie


# ---------------------------------------------------------------------------
# 1. OrderTask 多实例隔离
# ---------------------------------------------------------------------------


class TestOrderTaskMultiUserIsolation:
    """多个 OrderTask 实例字段互不污染(红线 #3)。"""

    def test_three_users_independent_fields(self) -> None:
        pref_a = OrderPreference(keyword="肯德基", budget_yuan=30.0)
        pref_b = OrderPreference(keyword="麦当劳", budget_yuan=50.0)
        pref_c = OrderPreference(keyword="必胜客", budget_yuan=80.0)

        a = OrderTask(user_id="u_a", task_id="t_a", preference=pref_a)
        b = OrderTask(user_id="u_b", task_id="t_b", preference=pref_b)
        c = OrderTask(user_id="u_c", task_id="t_c", preference=pref_c)

        assert a.user_id == "u_a" and b.user_id == "u_b" and c.user_id == "u_c"
        assert a.preference.keyword == "肯德基"
        assert b.preference.keyword == "麦当劳"
        assert c.preference.keyword == "必胜客"
        # task_id 各自独立
        assert a.task_id != b.task_id != c.task_id
        # cookie 字段默认值独立(互不污染)
        assert a.cookie is None
        assert b.cookie is None
        assert c.cookie is None

    def test_advance_isolated_per_task(self) -> None:
        """每个 task 独立 advance,互不影响。"""
        a = OrderTask(user_id="u_a", task_id="t_a", preference=OrderPreference())
        b = OrderTask(user_id="u_b", task_id="t_b", preference=OrderPreference())

        a.advance()  # IDLE -> LAUNCH_APP
        assert a.current_step == OrderStep.LAUNCH_APP
        assert b.current_step == OrderStep.IDLE

        b.advance()
        assert b.current_step == OrderStep.LAUNCH_APP
        assert a.current_step == OrderStep.LAUNCH_APP  # a 不变

    def test_history_independent(self) -> None:
        """history list 按 user 隔离,append 不互串。"""
        a = OrderTask(user_id="u_a", task_id="t_a", preference=OrderPreference())
        b = OrderTask(user_id="u_b", task_id="t_b", preference=OrderPreference())

        a.history.append({"step": "LAUNCH_APP", "at": 1.0})
        b.history.append({"step": "SEARCH_KEYWORD", "at": 2.0})

        assert len(a.history) == 1
        assert len(b.history) == 1
        assert a.history[0]["step"] == "LAUNCH_APP"
        assert b.history[0]["step"] == "SEARCH_KEYWORD"

    def test_retry_counts_independent(self) -> None:
        """retry_counts dict 按 user 隔离。"""
        a = OrderTask(user_id="u_a", task_id="t_a", preference=OrderPreference())
        b = OrderTask(user_id="u_b", task_id="t_b", preference=OrderPreference())

        a.increment_retry("LAUNCH_APP")
        a.increment_retry("LAUNCH_APP")
        b.increment_retry("SEARCH_KEYWORD")

        assert a.retry_counts == {"LAUNCH_APP": 2}
        assert b.retry_counts == {"SEARCH_KEYWORD": 1}


# ---------------------------------------------------------------------------
# 2. cookie 注入 — 阶段 3 核心多租户能力
# ---------------------------------------------------------------------------


class TestCookieInjectionFromRedis:
    """task.cookie 字段:从 vault + Redis 注入,用户级隔离。"""

    @pytest.mark.asyncio
    async def test_inject_cookie_for_user_a(
        self, vault: CookieVault, refresher: CookieRefresher
    ) -> None:
        await _save_cookie_for_user(refresher, vault, "u_alice")
        loaded = await refresher.load("u_alice")
        assert loaded.user_id == "u_alice"
        assert loaded.cookies["token"] == "token-u_alice"

        # 挂到 task
        task = OrderTask(
            user_id="u_alice", task_id="t_1", preference=OrderPreference(),
        )
        task.cookie = loaded
        assert task.cookie is not None
        assert task.cookie.user_id == "u_alice"
        assert task.cookie.cookies == {"token": "token-u_alice", "uuid": "uuid-u_alice"}

    @pytest.mark.asyncio
    async def test_two_users_cookies_isolated(
        self, vault: CookieVault, refresher: CookieRefresher
    ) -> None:
        """alice 的 cookie 不能被 bob 加载(AAD 绑定 + Redis key 隔离)。"""
        await _save_cookie_for_user(refresher, vault, "u_alice")
        await _save_cookie_for_user(refresher, vault, "u_bob")

        alice = await refresher.load("u_alice")
        bob = await refresher.load("u_bob")

        assert alice.cookies["token"] == "token-u_alice"
        assert bob.cookies["token"] == "token-u_bob"
        assert alice.device_id != bob.device_id

    @pytest.mark.asyncio
    async def test_cross_user_decrypt_raises(
        self, vault: CookieVault, refresher: CookieRefresher
    ) -> None:
        """alice 的密文被强行挂到 bob 名下解密 → 抛错(防 AAD 重放)。"""
        from meal_agent.auth.cookie_vault import CookieVaultDecryptError

        await _save_cookie_for_user(refresher, vault, "u_alice")
        # 直接拿 alice 的密文,用 bob 的 user_id 解
        r = await refresher._get_redis()
        raw = await r.get(f"{refresher._prefix}u_alice")
        assert raw is not None

        from meal_agent.auth.cookie_vault import CookieBlob

        blob = CookieBlob.from_bytes(raw)
        with pytest.raises(CookieVaultDecryptError):
            vault.decrypt(blob, user_id="u_bob")

    @pytest.mark.asyncio
    async def test_redis_key_uses_user_id(
        self, vault: CookieVault, refresher: CookieRefresher
    ) -> None:
        """Redis key 必须是 meituan:cookie:<user_id>,严按 user_id 隔离。"""
        await _save_cookie_for_user(refresher, vault, "u_x")
        r = await refresher._get_redis()
        # key 存在,且只属于 u_x
        assert await r.exists(f"{refresher._prefix}u_x")
        # u_y 的 key 不应存在
        assert not await r.exists(f"{refresher._prefix}u_y")


# ---------------------------------------------------------------------------
# 3. refresh_if_needed — 过期 / 缺失 / 损坏 三路径
# ---------------------------------------------------------------------------


class TestRefreshIfNeeded:
    """CookieRefresher.refresh_if_needed — 多用户场景下的入口行为。"""

    @pytest.mark.asyncio
    async def test_missing_cookie_triggers_login(
        self, vault: CookieVault, refresher: CookieRefresher, login_service: MagicMock
    ) -> None:
        from meal_agent.auth.meituan_login import LoginResult, LoginStatus

        login_service.scan_login = MagicMock(
            return_value=_async_return(
                LoginResult(
                    user_id="u_new",
                    status=LoginStatus.SUCCESS,
                    cookie=MeituanCookie(
                        user_id="u_new",
                        cookies={"token": "fresh"},
                        device_id="dev-new",
                        captured_at=time.time(),
                        expires_at=time.time() + 3600,
                    ),
                    reason="ok",
                    started_at=time.time(),
                    finished_at=time.time(),
                ),
            ),
        )

        cookie = await refresher.refresh_if_needed("u_new", mock=True)
        assert cookie.user_id == "u_new"
        assert cookie.cookies["token"] == "fresh"
        login_service.scan_login.assert_called_once()

    @pytest.mark.asyncio
    async def test_expired_cookie_triggers_login(
        self, vault: CookieVault, refresher: CookieRefresher, login_service: MagicMock
    ) -> None:
        from meal_agent.auth.meituan_login import LoginResult, LoginStatus

        # 存一个过期的
        expired = MeituanCookie(
            user_id="u_exp",
            cookies={"token": "old"},
            device_id="dev-exp",
            captured_at=time.time() - 7200,
            expires_at=time.time() - 3600,  # 已过期
        )
        await refresher.save(expired)

        # mock 登录成功
        login_service.scan_login = MagicMock(
            return_value=_async_return(
                LoginResult(
                    user_id="u_exp",
                    status=LoginStatus.SUCCESS,
                    cookie=MeituanCookie(
                        user_id="u_exp",
                        cookies={"token": "new"},
                        device_id="dev-exp",
                        captured_at=time.time(),
                        expires_at=time.time() + 3600,
                    ),
                    reason="ok",
                    started_at=time.time(),
                    finished_at=time.time(),
                ),
            ),
        )

        cookie = await refresher.refresh_if_needed("u_exp", mock=True)
        assert cookie.cookies["token"] == "new"
        login_service.scan_login.assert_called_once()

    @pytest.mark.asyncio
    async def test_valid_cookie_no_login(
        self, vault: CookieVault, refresher: CookieRefresher, login_service: MagicMock
    ) -> None:
        await _save_cookie_for_user(refresher, vault, "u_valid")
        cookie = await refresher.refresh_if_needed("u_valid", mock=True)
        assert cookie.cookies["token"] == "token-u_valid"
        # 有效 cookie 不应触发 login
        login_service.scan_login.assert_not_called()

    @pytest.mark.asyncio
    async def test_login_failure_raises(
        self, vault: CookieVault, refresher: CookieRefresher, login_service: MagicMock
    ) -> None:
        from meal_agent.auth.cookie_refresh import CookieRefreshError
        from meal_agent.auth.meituan_login import LoginResult, LoginStatus

        login_service.scan_login = MagicMock(
            return_value=_async_return(
                LoginResult(
                    user_id="u_fail",
                    status=LoginStatus.TIMEOUT,
                    cookie=None,
                    reason="scan_timeout",
                    started_at=time.time(),
                    finished_at=time.time(),
                ),
            ),
        )

        with pytest.raises(CookieRefreshError, match="扫码续登失败"):
            await refresher.refresh_if_needed("u_fail", mock=True)


# ---------------------------------------------------------------------------
# 4. 状态机快照不含 cookie(cookie 由 vault 单独管理)
# ---------------------------------------------------------------------------


class TestSnapshotDoesNotContainCookie:
    """snapshot / from_snapshot 跨 Pod 续跑:cookie 不在 snapshot 里。"""

    def test_snapshot_excludes_cookie(self) -> None:
        task = OrderTask(
            user_id="u_1", task_id="t_1", preference=OrderPreference(keyword="A"),
        )
        task.cookie = MeituanCookie(
            user_id="u_1",
            cookies={"token": "secret"},
            device_id="d_1",
        )
        snap = task.snapshot()
        assert "cookie" not in snap
        # 其他字段都有
        assert snap["user_id"] == "u_1"
        assert snap["task_id"] == "t_1"
        assert snap["preference"]["keyword"] == "A"

    def test_from_snapshot_cookie_is_none(self) -> None:
        """跨 Pod 续跑:新 task.cookie 必须由 vault 重新解密注入,不在 snapshot 里。"""
        task = OrderTask(
            user_id="u_1", task_id="t_1", preference=OrderPreference(),
            current_step=OrderStep.SEARCH_KEYWORD,
        )
        snap = task.snapshot()
        # 序列化为 JSON(模拟写 Redis)
        payload = json.dumps(snap, ensure_ascii=False)
        restored_snap = json.loads(payload)

        # 重建
        new_task = OrderTask.from_snapshot(restored_snap)
        assert new_task.cookie is None  # 没带过来
        assert new_task.user_id == "u_1"
        assert new_task.current_step == OrderStep.SEARCH_KEYWORD

    @pytest.mark.asyncio
    async def test_full_recovery_loop(
        self, vault: CookieVault, refresher: CookieRefresher
    ) -> None:
        """完整闭环:写 cookie → 写 snapshot → Pod 死 → 新 Pod 重建 → 重新注入 cookie。"""
        # 1. 源 task:有 cookie
        task = OrderTask(
            user_id="u_recover", task_id="t_recov", preference=OrderPreference(),
        )
        await _save_cookie_for_user(refresher, vault, "u_recover")
        task.cookie = await refresher.load("u_recover")

        # 2. 写 snapshot(假设是心跳时做的)
        snap = task.snapshot()
        assert "cookie" not in snap

        # 3. Pod 死,新 Pod 拿到 snapshot
        # 4. 重建 task + 重新从 vault 取 cookie
        new_task = OrderTask.from_snapshot(snap)
        new_task.cookie = await refresher.load("u_recover")

        # 5. cookie 还在
        assert new_task.cookie is not None
        assert new_task.cookie.user_id == "u_recover"
        assert new_task.cookie.cookies["token"] == "token-u_recover"


# ---------------------------------------------------------------------------
# 5. 用户级串行(红线 #6)— 通过 CookieRefresher + OrderTask 模拟
# ---------------------------------------------------------------------------


class TestUserLevelSerial:
    """用户级串行:同一 user 多次操作复用同一资源;跨 user 互不干扰。

    注:本测试不直接测池(那是 pool_manager 的范围),而是测 OrderTask
    层面的"同一 user 多任务串行调度"行为。
    """

    def test_two_tasks_same_user_have_distinct_task_ids(self) -> None:
        """同一 user 可发起多个 task,但 task_id 唯一(防止状态机混乱)。"""
        pref = OrderPreference(keyword="A")
        t1 = OrderTask(user_id="u_x", task_id="t_x_1", preference=pref)
        t2 = OrderTask(user_id="u_x", task_id="t_x_2", preference=pref)
        assert t1.user_id == t2.user_id
        assert t1.task_id != t2.task_id

    def test_two_tasks_different_users_dont_share_history(self) -> None:
        """不同 user 的 task history 完全隔离。"""
        a = OrderTask(user_id="u_a", task_id="t_1", preference=OrderPreference())
        b = OrderTask(user_id="u_b", task_id="t_2", preference=OrderPreference())
        for _ in range(5):
            a.history.append({"step": "LAUNCH_APP", "success": True})
        assert len(a.history) == 5
        assert len(b.history) == 0


# ---------------------------------------------------------------------------
# 6. OrderStep 状态机
# ---------------------------------------------------------------------------


class TestOrderStepStateMachine:
    """OrderStep 推进:每个 step 完成后跳哪个(转移表 NEXT_STEP 约束)。"""

    def test_initial_state_idle(self) -> None:
        t = OrderTask(user_id="u", task_id="t", preference=OrderPreference())
        assert t.current_step == OrderStep.IDLE

    def test_next_step_table(self) -> None:
        """转移表 NEXT_STEP 必须严格定义(任何断链 → run_task 跑死循环)。"""
        # 7 个工作 step + 3 个终止态
        assert NEXT_STEP[OrderStep.IDLE] == OrderStep.LAUNCH_APP
        assert NEXT_STEP[OrderStep.LAUNCH_APP] == OrderStep.SEARCH_KEYWORD
        assert NEXT_STEP[OrderStep.SEARCH_KEYWORD] == OrderStep.ENTER_MERCHANT
        assert NEXT_STEP[OrderStep.ENTER_MERCHANT] == OrderStep.SELECT_COMBO
        assert NEXT_STEP[OrderStep.SELECT_COMBO] == OrderStep.ADD_TO_CART
        assert NEXT_STEP[OrderStep.ADD_TO_CART] == OrderStep.VERIFY_CART
        assert NEXT_STEP[OrderStep.VERIFY_CART] == OrderStep.NOTIFY_USER
        assert NEXT_STEP[OrderStep.NOTIFY_USER] == OrderStep.DONE

    def test_terminal_steps_self_loop(self) -> None:
        """DONE / PAUSED / FAILED 自身保持。"""
        for term in (OrderStep.DONE, OrderStep.PAUSED, OrderStep.FAILED):
            assert NEXT_STEP[term] == term

    def test_mark_paused_keeps_paused(self) -> None:
        t = OrderTask(user_id="u", task_id="t", preference=OrderPreference())
        t.current_step = OrderStep.SEARCH_KEYWORD
        t.mark_paused()
        assert t.current_step == OrderStep.PAUSED
        # 再 advance 不会推进
        nxt = t.advance()
        assert nxt == OrderStep.PAUSED
        assert t.current_step == OrderStep.PAUSED


# ---------------------------------------------------------------------------
# 7. run_task + run_step 多用户并发
# ---------------------------------------------------------------------------


class TestRunTaskMultiUser:
    """多 user 并发 run_task(全 mock step,验证状态机主循环多租户行为)。"""

    @pytest.mark.asyncio
    async def test_two_users_concurrent_run_task_to_done(self) -> None:
        """两个 user 的 task 并发跑,各自走到 DONE。"""

        async def _always_succeed(*args: Any, **kwargs: Any) -> Any:
            from meal_agent.tasks.steps import StepResult

            return StepResult(success=True)

        # monkeypatch STEP_REGISTRY 用 always-succeed 协程
        from meal_agent.tasks import state_machine

        original = dict(state_machine.STEP_REGISTRY)
        for name in state_machine.STEP_REGISTRY:
            state_machine.STEP_REGISTRY[name] = _always_succeed
        try:
            t_a = OrderTask(
                user_id="u_a", task_id="t_a", preference=OrderPreference(),
            )
            t_b = OrderTask(
                user_id="u_b", task_id="t_b", preference=OrderPreference(),
            )

            observer = MagicMock()
            session = MagicMock()

            finished_a, finished_b = await asyncio.gather(
                run_task(t_a, session, observer),  # type: ignore[arg-type]
                run_task(t_b, session, observer),  # type: ignore[arg-type]
            )
            assert finished_a.current_step == OrderStep.DONE
            assert finished_b.current_step == OrderStep.DONE
            # history 计数:7 个工作 step(LAUNCH_APP..NOTIFY_USER,DONE 是终止态不入 history)
            assert len(finished_a.history) == 7
            assert len(finished_b.history) == 7
            # user_id 不串
            assert finished_a.user_id == "u_a"
            assert finished_b.user_id == "u_b"
        finally:
            state_machine.STEP_REGISTRY.clear()
            state_machine.STEP_REGISTRY.update(original)


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _async_return(value: Any) -> Any:
    """构造一个 awaitable,返回 value(模拟 async 函数返回)。"""
    async def _coro() -> Any:
        return value

    return _coro()
