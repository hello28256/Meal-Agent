"""Integration tests — 场景 C/D/E(异常自愈 + 风控 + 验证码).

全链路 mock 验证状态机的异常检测 + 自愈路由:
- 场景 C: 截图 phash 不变 → 触发 retry_slow → 第二次成功
- 场景 D: OCR/UI 命中"风险"关键词 → 触发 handoff_to_user(状态机 PAUSED)
- 场景 E: OCR/UI 命中"滑块" → 触发 handoff_to_user + 30 min Redis 冷却

Redis 用 fakeredis 替换真实连接(避免污染开发环境);时间用 freezegun 冻结,
精确验证 TTL = 1800s。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import fakeredis.aioredis
import pytest
from freezegun import freeze_time

from meal_agent.notify.handoff import (
    COOLDOWN_KEY_TEMPLATE,
    HandoffRequester,
    HandoffResponse,
)
from meal_agent.observer.anomaly_detector import AnomalyDetector, AnomalyReport
from meal_agent.tasks.state_machine import (
    OrderPreference,
    OrderStep,
    OrderTask,
    run_task,
)
from meal_agent.vlm.prompts import Decision

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _vlm_tap(x: int = 540, y: int = 960, target: str = "按钮") -> Decision:
    """构造 VLM tap Decision(Pydantic 校验通过)。"""
    return Decision(
        reasoning="看到了目标,点击",
        confidence=0.9,
        action="tap",
        x=x,
        y=y,
        target=target,
    )


def _make_task() -> OrderTask:
    """构造 IDLE 状态的 OrderTask。"""
    return OrderTask(
        user_id="u_test",
        task_id="t_test",
        preference=OrderPreference(keyword="肯德基"),
        current_step=OrderStep.IDLE,
    )


# ---------------------------------------------------------------------------
# 场景 C — 截图 phash 不变 → retry_slow → 第二次成功
# ---------------------------------------------------------------------------


class TestScenarioCScreenStaticRetry:
    """场景 C: 前后帧 phash 距离 0(屏静止)→ observer 报 screen_static
    → recovery_router 选 retry_slow(8-15s 拟人化等待)→ 第二次 observer 报 ok
    → 状态机推进。"""

    @pytest.mark.asyncio
    async def test_screen_static_triggers_retry_slow_then_succeeds(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """observer 第一次返回 screen_static, 第二次返回 ok → 状态机应重试后推进。"""
        session = make_mock_session(screenshot_bytes=blank_screenshot)
        observer = MagicMock(spec=AnomalyDetector)

        # 用 iter 喂结果: 第一次 screen_static warn, 之后全部 ok
        # 不能用 next() + iter(), 因为 observer 在 to_thread 里被调用,StopIteration
        # 在 Future 中会触发 RuntimeError;改用 itertools.cycle + counter
        from itertools import count

        call_idx = count()
        first_anomaly = AnomalyReport(
            severity="warn",
            layer=1,
            category="screen_static",
            message="屏幕完全静止 0 帧(可能 ANR/卡死)",
            suggested_action="retry_slow",
            extra={"hamming_distance": 0},
        )
        ok_report = AnomalyReport(severity="ok")

        def fake_detect(*a, **kw):
            return first_anomaly if next(call_idx) == 0 else ok_report

        observer.detect_all.side_effect = fake_detect

        with patch(
            "meal_agent.decision.vlm_engine.VLMEngine.decide",
            new=AsyncMock(return_value=_vlm_tap()),
        ), patch("meal_agent.decision.rule_engine.RuleEngine.find", return_value=None):
            with patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()):
                with patch("asyncio.sleep", new=AsyncMock()) as sleep_mock:
                    task = _make_task()
                    finished = await run_task(task, session, observer)

        # 1) LAUNCH_APP 被重试了 1 次
        assert finished.retry_counts.get(OrderStep.LAUNCH_APP, 0) == 1

        # 2) 最终状态:DONE(第二次成功 → 推进到剩余 6 步)
        assert finished.current_step == OrderStep.DONE

        # 3) history 记录:LAUNCH_APP 失败 1 次 + 成功 1 次 + 后续 6 步成功
        step_history = [h["step"] for h in finished.history]
        assert step_history[0] == OrderStep.LAUNCH_APP
        assert step_history[1] == OrderStep.LAUNCH_APP  # 重试
        assert step_history[0] != step_history[1] or finished.history[0]["success"] is False
        assert finished.history[0]["success"] is False
        assert finished.history[0]["category"] == "screen_static"
        assert finished.history[1]["success"] is True

        # 4) 状态机确实调用了 retry_slow sleep(在 [8, 15]s 区间)
        #    retry_slow 来自 recovery_router,delay = uniform(8, 15)
        retry_slow_sleeps = [
            c.args[0] for c in sleep_mock.call_args_list
            if c.args and isinstance(c.args[0], (int, float)) and 8.0 <= c.args[0] <= 15.0
        ]
        assert len(retry_slow_sleeps) >= 1, (
            f"expected at least one 8-15s retry_slow sleep, got {sleep_mock.call_args_list}"
        )

    @pytest.mark.asyncio
    async def test_screen_static_retry_exhausted_escalates_to_handoff(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """retry_slow 累计 >= MAX_RETRY_BEFORE_HANDOFF(2) 次仍失败 → 升级 handoff。

        验证:即使 observer 一直返回 screen_static,retry 2 次后会升级为 handoff
        → 状态机进入 PAUSED(避免无限循环)。
        """
        from meal_agent.observer.recovery_router import MAX_RETRY_BEFORE_HANDOFF

        session = make_mock_session(screenshot_bytes=blank_screenshot)
        observer = MagicMock(spec=AnomalyDetector)
        # observer 永远返回 screen_static
        observer.detect_all.return_value = AnomalyReport(
            severity="warn",
            layer=1,
            category="screen_static",
            message="屏静止",
            suggested_action="retry_slow",
        )

        with patch(
            "meal_agent.decision.vlm_engine.VLMEngine.decide",
            new=AsyncMock(return_value=_vlm_tap()),
        ), patch("meal_agent.decision.rule_engine.RuleEngine.find", return_value=None):
            with patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()):
                with patch("asyncio.sleep", new=AsyncMock()):
                    task = _make_task()
                    finished = await run_task(task, session, observer)

        # LAUNCH_APP 重试了 MAX_RETRY_BEFORE_HANDOFF 次后,升级 handoff
        assert finished.retry_counts.get(OrderStep.LAUNCH_APP, 0) == MAX_RETRY_BEFORE_HANDOFF
        # 状态机进入 PAUSED
        assert finished.current_step == OrderStep.PAUSED


# ---------------------------------------------------------------------------
# 场景 D — 风控弹窗 → handoff_to_user
# ---------------------------------------------------------------------------


class TestScenarioDRiskWarning:
    """场景 D: 截图含"风险"关键词 → observer 报 risk → handoff_to_user。"""

    @pytest.mark.asyncio
    async def test_risk_keyword_marks_task_paused(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """observer 报 risk(critical)→ 状态机路由到 handoff_to_user → PAUSED。"""
        session = make_mock_session(screenshot_bytes=blank_screenshot)
        observer = MagicMock(spec=AnomalyDetector)
        observer.detect_all.return_value = AnomalyReport(
            severity="critical",
            layer=2,
            category="risk",
            message="Toast 命中 risk 关键词: '操作过于频繁'",
            matched_text="操作过于频繁",
            suggested_action="handoff_to_user",
        )

        with patch(
            "meal_agent.decision.vlm_engine.VLMEngine.decide",
            new=AsyncMock(return_value=_vlm_tap()),
        ), patch("meal_agent.decision.rule_engine.RuleEngine.find", return_value=None):
            with patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()):
                with patch("asyncio.sleep", new=AsyncMock()):
                    task = _make_task()
                    finished = await run_task(task, session, observer)

        # 1) 状态机停在 PAUSED(risk 不会 retry,直接 handoff)
        assert finished.current_step == OrderStep.PAUSED

        # 2) history 记录了 LAUNCH_APP 失败
        assert len(finished.history) == 1
        assert finished.history[0]["step"] == OrderStep.LAUNCH_APP
        assert finished.history[0]["success"] is False
        assert finished.history[0]["category"] == "risk"

        # 3) risk category 在 recovery_router 决策表里直接映射 handoff_to_user,
        #    不消耗重试次数(retry_counts 应为空,因为 handoff 不算 retry)
        assert OrderStep.LAUNCH_APP not in finished.retry_counts

    @pytest.mark.asyncio
    async def test_risk_keyword_causes_no_retry_escalation(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """risk 弹窗**第一次**就触发 handoff,不会经历 retry_slow 阶段。"""
        session = make_mock_session(screenshot_bytes=blank_screenshot)
        observer = MagicMock(spec=AnomalyDetector)
        observer.detect_all.return_value = AnomalyReport(
            severity="critical",
            layer=4,
            category="risk",
            message="全图 OCR 命中 risk 关键词: '账号存在风险'",
            matched_text="账号存在风险",
            suggested_action="handoff_to_user",
        )

        with patch(
            "meal_agent.decision.vlm_engine.VLMEngine.decide",
            new=AsyncMock(return_value=_vlm_tap()),
        ), patch("meal_agent.decision.rule_engine.RuleEngine.find", return_value=None):
            with patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()):
                with patch("asyncio.sleep", new=AsyncMock()) as sleep_mock:
                    task = _make_task()
                    finished = await run_task(task, session, observer)

        # 没有任何 retry_slow 的 sleep(8-15s 区间)
        retry_slow_sleeps = [
            c.args[0] for c in sleep_mock.call_args_list
            if c.args and isinstance(c.args[0], (int, float)) and 8.0 <= c.args[0] <= 15.0
        ]
        assert len(retry_slow_sleeps) == 0
        assert finished.current_step == OrderStep.PAUSED


# ---------------------------------------------------------------------------
# 场景 E — 验证码 → handoff_to_user + 30 分钟 Redis 冷却
# ---------------------------------------------------------------------------


class TestScenarioECaptcha:
    """场景 E: 截图含"滑块" → observer 报 captcha → handoff_to_user(PAUSED)
    + HandoffRequester 写 30 分钟 Redis 冷却 key。"""

    @pytest.mark.asyncio
    async def test_captcha_keyword_marks_task_paused(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """observer 报 captcha → 状态机进入 PAUSED(同 risk,验证码也是硬终止)。"""
        session = make_mock_session(screenshot_bytes=blank_screenshot)
        observer = MagicMock(spec=AnomalyDetector)
        observer.detect_all.return_value = AnomalyReport(
            severity="critical",
            layer=4,
            category="captcha",
            message="全图 OCR 命中 captcha 关键词: '滑块'",
            matched_text="滑块",
            suggested_action="handoff_to_user",
        )

        with patch(
            "meal_agent.decision.vlm_engine.VLMEngine.decide",
            new=AsyncMock(return_value=_vlm_tap()),
        ), patch("meal_agent.decision.rule_engine.RuleEngine.find", return_value=None):
            with patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()):
                with patch("asyncio.sleep", new=AsyncMock()):
                    task = _make_task()
                    finished = await run_task(task, session, observer)

        # 1) 状态机停在 PAUSED
        assert finished.current_step == OrderStep.PAUSED
        # 2) history 记录 captcha 失败
        assert len(finished.history) == 1
        assert finished.history[0]["category"] == "captcha"

    @pytest.mark.asyncio
    @freeze_time("2026-06-03 12:00:00")
    async def test_handoff_writes_30min_redis_cooldown(
        self,
        reset_ocr_singleton,
    ) -> None:
        """HandoffRequester.request() 写 Redis 冷却 key, TTL 严格 = 1800s (30 分钟)。

        验证:
        - 调通 Java HTTP 拿到 task_id(java_task_xyz)
        - Redis 写入 handoff:cooldown:<user_id> = "1"
        - TTL 在 [1790, 1800] 区间(允许 1s 漂移,因 freezegun 边界精度)
        - is_in_cooldown(user_id) 返回 True
        """
        user_id = "u_captcha_test"

        # 用 fakeredis 替换真实连接
        fake_redis = fakeredis.aioredis.FakeRedis()

        # 模拟 Java HTTP 返回 {"task_id": "java_task_xyz"}
        class _FakeResponse:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict:
                return {"task_id": "java_task_xyz"}

        class _FakeAsyncClient:
            """Mimics httpx.AsyncClient — context manager + post()."""

            def __init__(self, *, timeout: float) -> None:
                self._timeout = timeout

            async def __aenter__(self) -> _FakeAsyncClient:
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def post(self, url: str, json: dict) -> _FakeResponse:  # noqa: ARG002
                return _FakeResponse()

        with patch("meal_agent.notify.handoff.aioredis.from_url", return_value=fake_redis):
            with patch("meal_agent.notify.handoff.httpx.AsyncClient", _FakeAsyncClient):
                requester = HandoffRequester(
                    java_base_url="http://java-mock:8080",
                    endpoint="/api/v1/notify/handoff",
                    cooldown_seconds=1800,
                    timeout=5.0,
                )
                resp: HandoffResponse = await requester.request(
                    user_id=user_id,
                    reason="captcha",
                    screenshot_b64="ZmFrZQ==",
                    task_id="t_test_captcha",
                )

        # 1) Java 收到的 task_id 透传回来
        assert resp.task_id == "java_task_xyz"
        assert resp.user_id == user_id
        # 2) cooldown_until = requested_at + cooldown_seconds(差值精确等于 1800)
        assert resp.cooldown_until - resp.requested_at == 1800.0

        # 3) Redis 冷却 key 存在(fakeredis 默认返回 bytes;实际生产用 decode_responses=True 也是 str)
        key = COOLDOWN_KEY_TEMPLATE.format(user_id=user_id)
        val = await fake_redis.get(key)
        assert val in (b"1", "1")

        # 4) TTL 在 30 分钟附近(允许 1-10s 漂移)
        ttl = await fake_redis.ttl(key)
        assert 1790 <= ttl <= 1800, f"expected ~1800s TTL, got {ttl}"

        # 5) is_in_cooldown 返回 True
        assert await requester.is_in_cooldown(user_id) is True

    @pytest.mark.asyncio
    @freeze_time("2026-06-03 12:00:00")
    async def test_handoff_cooldown_isolated_per_user(
        self,
        reset_ocr_singleton,
    ) -> None:
        """多租户隔离 — user A 的冷却不影响 user B。

        架构红线 #3:handoff cooldown key 严格按 user_id 隔离。
        """
        fake_redis = fakeredis.aioredis.FakeRedis()

        class _FakeResponse:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict:
                return {"task_id": "java_t"}

        class _FakeAsyncClient:
            def __init__(self, *, timeout: float) -> None:
                pass

            async def __aenter__(self) -> _FakeAsyncClient:
                return self

            async def __aexit__(self, *args: object) -> None:
                return None

            async def post(self, url: str, json: dict) -> _FakeResponse:  # noqa: ARG002
                return _FakeResponse()

        with patch("meal_agent.notify.handoff.aioredis.from_url", return_value=fake_redis):
            with patch("meal_agent.notify.handoff.httpx.AsyncClient", _FakeAsyncClient):
                requester = HandoffRequester(
                    java_base_url="http://java-mock:8080",
                    endpoint="/api/v1/notify/handoff",
                    cooldown_seconds=1800,
                )
                # user_A 触发 handoff
                await requester.request(
                    user_id="user_A",
                    reason="captcha",
                )

        # 1) user_A 在冷却
        assert await requester.is_in_cooldown("user_A") is True
        # 2) user_B 不在冷却(隔离)
        assert await requester.is_in_cooldown("user_B") is False
        # 3) key 隔离
        key_a = COOLDOWN_KEY_TEMPLATE.format(user_id="user_A")
        key_b = COOLDOWN_KEY_TEMPLATE.format(user_id="user_B")
        assert await fake_redis.exists(key_a) == 1
        assert await fake_redis.exists(key_b) == 0
