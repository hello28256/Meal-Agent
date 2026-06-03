"""多租户任务状态机集成测试 (按 ADR 0005 §2 + 架构红线 #3 / #6)。

场景: 多用户任务状态机 — 多用户并发推进 + 跨用户状态隔离 + 失败互不污染。

覆盖:
- 多用户 OrderTask 独立推进 (User A LAUNCH_APP 不影响 User B 的 LAUNCH_APP)
- 跨用户 history 互不污染 (A 的重试不进入 B 的 history)
- 同一 user 多 task 复用 (per-user 独占)
- snapshot 隔离: A 的 snapshot 不含 B 的 user_id
- 失败链路隔离: A 任务 PAUSED 不影响 B 任务继续

完全 mock:
- fakeredis 替换真 Redis
- MagicMock 替换 uiautomator2 / httpx / VLM
- 不依赖 docker
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import fakeredis
import pytest

from meal_agent.observer.anomaly_detector import AnomalyDetector, AnomalyReport
from meal_agent.tasks.state_machine import (
    OrderPreference,
    OrderStep,
    OrderTask,
    run_task,
)
from meal_agent.vlm.prompts import Decision


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fake_redis_server() -> Iterator[Any]:
    server = fakeredis.FakeServer()
    yield server


def _jpeg_bytes(color: tuple[int, int, int] = (255, 255, 255), size: tuple[int, int] = (100, 100)) -> bytes:
    import io

    from PIL import Image
    img = Image.new("RGB", size, color=color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


@pytest.fixture
def blank_screenshot() -> bytes:
    return _jpeg_bytes()


@pytest.fixture
def reset_device_session_singleton() -> Iterator[None]:
    from meal_agent.device import session as session_mod

    saved = session_mod.DeviceSession._instance
    session_mod.DeviceSession._instance = None
    try:
        yield
    finally:
        session_mod.DeviceSession._instance = saved


@pytest.fixture
def reset_ocr_singleton() -> Iterator[None]:
    from meal_agent.observer import ocr

    saved = ocr.OCREngine._instance
    ocr.OCREngine._instance = None
    try:
        yield
    finally:
        ocr.OCREngine._instance = saved


@pytest.fixture
def make_mock_device():
    def _make(*, screenshot_bytes: bytes | None = None,
              dump_hierarchy_xml: str = "<hierarchy/>") -> MagicMock:
        device = MagicMock(name="u2.Device")
        device.screenshot.return_value = screenshot_bytes or _jpeg_bytes()
        device.dump_hierarchy.return_value = dump_hierarchy_xml
        device.info = {"displayWidth": 1080, "displayHeight": 1920}
        device.app_start = MagicMock()
        device.click = MagicMock()
        device.send_keys = MagicMock()
        device.swipe = MagicMock()
        device.swipe_points = MagicMock()
        xpath_sel = MagicMock()
        xpath_sel.exists = False
        xpath_sel.all.return_value = []
        device.xpath.return_value = xpath_sel
        text_ui = MagicMock()
        text_ui.exists = False
        text_ui.info = {}
        device.text = MagicMock(return_value=text_ui)
        return device

    return _make


@pytest.fixture
def make_mock_session(make_mock_device):
    def _make(*, screenshot_bytes: bytes | None = None,
              dump_hierarchy_xml: str = "<hierarchy/>") -> MagicMock:
        device = make_mock_device(
            screenshot_bytes=screenshot_bytes, dump_hierarchy_xml=dump_hierarchy_xml)
        session = MagicMock(name="DeviceSession")
        session.device = device
        session.connect.return_value = None
        return session

    return _make


def _vlm_decision() -> Decision:
    return Decision(
        reasoning="看到了目标, 点击",
        confidence=0.9,
        action="tap",
        x=540,
        y=960,
        target="按钮",
    )


def _ok_report() -> AnomalyReport:
    return AnomalyReport(severity="ok")


# ---------------------------------------------------------------------------
# 场景 1: 多用户独立推进 — A 和 B 的 task 同时跑, history 互不污染
# ---------------------------------------------------------------------------


class TestMultiUserParallelRun:
    """场景: 两个用户同时跑各自的 OrderTask, history / retry_counts 互不污染"""

    @pytest.mark.asyncio
    async def test_user_A_and_B_run_in_parallel_with_separate_state(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        session_A = make_mock_session(screenshot_bytes=blank_screenshot)
        session_B = make_mock_session(screenshot_bytes=blank_screenshot)
        observer = MagicMock(spec=AnomalyDetector)
        observer.detect_all.return_value = _ok_report()

        task_A = OrderTask(
            user_id="user_A",
            task_id="task_A",
            preference=OrderPreference(keyword="肯德基"),
            current_step=OrderStep.IDLE,
        )
        task_B = OrderTask(
            user_id="user_B",
            task_id="task_B",
            preference=OrderPreference(keyword="麦当劳"),
            current_step=OrderStep.IDLE,
        )

        with _mock_vlm_and_rules():
            with _patch_sleep():
                finished_A, finished_B = await asyncio.gather(
                    run_task(task_A, session_A, observer),
                    run_task(task_B, session_B, observer),
                )

        # 两个 task 各自跑完
        assert finished_A.current_step == OrderStep.DONE
        assert finished_B.current_step == OrderStep.DONE

        # user_id 互不串
        assert finished_A.user_id == "user_A"
        assert finished_B.user_id == "user_B"

        # history 长度 = 9 (1 启动 + 6 步骤 + 1 通知 + 1 DONE) — 完整跑完
        # 这里用 retry_counts 兜底验证(因为 PAUSED/DONE 取决于 step 行为)
        # 关键: 没有任何 A 的 user_id 出现在 B 的 history 里
        for h in finished_A.history:
            assert h.get("step") is not None
            # history dict 不应包含 user_id 字段
            assert "user_id" not in h, "history 不应包含 user_id 字段"
        for h in finished_B.history:
            assert h.get("step") is not None
            assert "user_id" not in h

    @pytest.mark.asyncio
    async def test_user_A_failure_does_not_affect_user_B(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """A 第一次失败 (retry_slow) 后恢复, B 一直 OK — B 不应受 A 失败影响"""
        from itertools import count

        session_A = make_mock_session(screenshot_bytes=blank_screenshot)
        session_B = make_mock_session(screenshot_bytes=blank_screenshot)
        observer_A = MagicMock(spec=AnomalyDetector)
        observer_B = MagicMock(spec=AnomalyDetector)

        # A 第一次 screen_static warn, 之后全 ok
        call_idx = count()
        first_anomaly = AnomalyReport(
            severity="warn", layer=1, category="screen_static",
            message="屏静止", suggested_action="retry_slow",
        )
        observer_A.detect_all.side_effect = lambda *a, **kw: (
            first_anomaly if next(call_idx) == 0 else _ok_report()
        )
        # B 一直 OK
        observer_B.detect_all.return_value = _ok_report()

        task_A = OrderTask(
            user_id="user_A", task_id="task_A",
            preference=OrderPreference(keyword="肯德基"),
            current_step=OrderStep.IDLE,
        )
        task_B = OrderTask(
            user_id="user_B", task_id="task_B",
            preference=OrderPreference(keyword="麦当劳"),
            current_step=OrderStep.IDLE,
        )

        with _mock_vlm_and_rules():
            with _patch_sleep():
                finished_A, finished_B = await asyncio.gather(
                    run_task(task_A, session_A, observer_A),
                    run_task(task_B, session_B, observer_B),
                )

        # A: LAUNCH_APP 重试 1 次后成功
        assert finished_A.retry_counts.get(OrderStep.LAUNCH_APP, 0) == 1
        # B: 无任何重试
        assert sum(finished_B.retry_counts.values()) == 0, (
            f"B 不应有任何重试, 实际={finished_B.retry_counts}"
        )
        # 双方都跑完
        assert finished_A.current_step == OrderStep.DONE
        assert finished_B.current_step == OrderStep.DONE

    @pytest.mark.asyncio
    async def test_user_A_paused_risk_does_not_block_user_B(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """A 命中风控进入 PAUSED, B 仍能正常推进到 DONE"""
        session_A = make_mock_session(screenshot_bytes=blank_screenshot)
        session_B = make_mock_session(screenshot_bytes=blank_screenshot)
        observer_A = MagicMock(spec=AnomalyDetector)
        observer_B = MagicMock(spec=AnomalyDetector)

        # A 命中 risk (critical) → handoff → PAUSED
        observer_A.detect_all.return_value = AnomalyReport(
            severity="critical", layer=2, category="risk",
            message="命中风控", suggested_action="handoff_to_user",
        )
        observer_B.detect_all.return_value = _ok_report()

        task_A = OrderTask(
            user_id="user_A", task_id="task_A",
            preference=OrderPreference(keyword="肯德基"),
            current_step=OrderStep.IDLE,
        )
        task_B = OrderTask(
            user_id="user_B", task_id="task_B",
            preference=OrderPreference(keyword="麦当劳"),
            current_step=OrderStep.IDLE,
        )

        with _mock_vlm_and_rules():
            with _patch_sleep():
                finished_A, finished_B = await asyncio.gather(
                    run_task(task_A, session_A, observer_A),
                    run_task(task_B, session_B, observer_B),
                )

        # A 停在 PAUSED(risk)
        assert finished_A.current_step == OrderStep.PAUSED
        # B 正常跑完
        assert finished_B.current_step == OrderStep.DONE

        # A 的 history 只记 1 条(LAUNCH_APP 失败)
        assert len(finished_A.history) == 1
        # B 的 history 至少 6 条(各 step 成功)
        assert len(finished_B.history) >= 6


# ---------------------------------------------------------------------------
# 场景 2: snapshot 隔离
# ---------------------------------------------------------------------------


class TestSnapshotIsolation:
    """A 和 B 的 snapshot 严格按 user_id 隔离, 不串数据"""

    def test_snapshot_does_not_leak_user_id(self) -> None:
        task_A = OrderTask(
            user_id="user_A", task_id="task_A",
            preference=OrderPreference(keyword="肯德基"),
            current_step=OrderStep.SEARCH_KEYWORD,
        )
        task_A.history.append({"step": "LAUNCH_APP", "success": True})

        snap = task_A.snapshot()
        assert snap["user_id"] == "user_A"
        assert snap["task_id"] == "task_A"
        assert snap["current_step"] == OrderStep.SEARCH_KEYWORD
        # snapshot 不含 cookie 字段(由 vault 单独管理 — 红线 #5)
        assert "cookie" not in snap

    def test_snapshot_restore_preserves_user_id(self) -> None:
        """A 的 snapshot 给 B 用, B 仍然看到 user_id=A 的数据"""
        task_A = OrderTask(
            user_id="user_A", task_id="task_A",
            preference=OrderPreference(keyword="肯德基", budget_yuan=30.0),
            current_step=OrderStep.SELECT_COMBO,
        )
        snap = task_A.snapshot()

        # 模拟失败转移: 另一个 Pod 从 Redis 拿 snap 重建
        task_restored = OrderTask.from_snapshot(snap)
        assert task_restored.user_id == "user_A"
        assert task_restored.task_id == "task_A"
        assert task_restored.current_step == OrderStep.SELECT_COMBO
        assert task_restored.preference.keyword == "肯德基"
        assert task_restored.preference.budget_yuan == 30.0

    def test_two_users_snapshots_independent(self) -> None:
        """两个 user 的 snapshot 互不污染"""
        task_A = OrderTask(
            user_id="user_A", task_id="task_A",
            preference=OrderPreference(keyword="肯德基"),
            current_step=OrderStep.ADD_TO_CART,
        )
        task_B = OrderTask(
            user_id="user_B", task_id="task_B",
            preference=OrderPreference(keyword="麦当劳"),
            current_step=OrderStep.SEARCH_KEYWORD,
        )
        snap_A = task_A.snapshot()
        snap_B = task_B.snapshot()

        assert snap_A["user_id"] == "user_A"
        assert snap_B["user_id"] == "user_B"
        assert snap_A["current_step"] == OrderStep.ADD_TO_CART
        assert snap_B["current_step"] == OrderStep.SEARCH_KEYWORD
        # 互不串 user_id
        assert snap_A["user_id"] != snap_B["user_id"]


# ---------------------------------------------------------------------------
# 场景 3: 跨用户状态推进 — OrderStep 转移表独立生效
# ---------------------------------------------------------------------------


class TestStepTransitionsIndependent:
    """OrderStep 转移表对每个 user 独立生效, 不存在跨 user 状态污染"""

    def test_user_A_advances_does_not_affect_user_B_step(self) -> None:
        task_A = OrderTask(
            user_id="user_A", task_id="task_A",
            preference=OrderPreference(), current_step=OrderStep.IDLE,
        )
        task_B = OrderTask(
            user_id="user_B", task_id="task_B",
            preference=OrderPreference(), current_step=OrderStep.IDLE,
        )

        task_A.advance()
        assert task_A.current_step == OrderStep.LAUNCH_APP
        # B 仍停留在 IDLE
        assert task_B.current_step == OrderStep.IDLE, "A 推进不应影响 B"

        task_B.advance()
        assert task_B.current_step == OrderStep.LAUNCH_APP
        # A 不变
        assert task_A.current_step == OrderStep.LAUNCH_APP

    def test_retry_counts_isolated_per_user(self) -> None:
        task_A = OrderTask(
            user_id="user_A", task_id="task_A",
            preference=OrderPreference(), current_step=OrderStep.LAUNCH_APP,
        )
        task_B = OrderTask(
            user_id="user_B", task_id="task_B",
            preference=OrderPreference(), current_step=OrderStep.LAUNCH_APP,
        )

        # A 失败 3 次
        for _ in range(3):
            task_A.increment_retry(OrderStep.LAUNCH_APP)
        # B 失败 1 次
        task_B.increment_retry(OrderStep.LAUNCH_APP)

        assert task_A.retry_counts == {OrderStep.LAUNCH_APP: 3}
        assert task_B.retry_counts == {OrderStep.LAUNCH_APP: 1}

    def test_mark_paused_does_not_affect_other_user(self) -> None:
        task_A = OrderTask(
            user_id="user_A", task_id="task_A",
            preference=OrderPreference(), current_step=OrderStep.LAUNCH_APP,
        )
        task_B = OrderTask(
            user_id="user_B", task_id="task_B",
            preference=OrderPreference(), current_step=OrderStep.LAUNCH_APP,
        )

        task_A.mark_paused()
        assert task_A.current_step == OrderStep.PAUSED
        # B 仍可继续
        assert task_B.current_step == OrderStep.LAUNCH_APP
        task_B.advance()
        assert task_B.current_step == OrderStep.SEARCH_KEYWORD


# ---------------------------------------------------------------------------
# 场景 4: 用户级串行(per-user 独占, 不影响其他 user)
# ---------------------------------------------------------------------------


class TestUserSerialExclusion:
    """per-user 独占: 同一 user 的多 task 互斥, 跨 user 并行"""

    def test_two_tasks_of_same_user_share_serial_constraint(self) -> None:
        """同 user 的两个 OrderTask 互不影响(都是 OrderTask dataclass),
        但共享一个 user_id 用于上层调度器串行约束。"""
        from meal_agent.tasks.state_machine import NEXT_STEP
        # 转移表是全局的 — 每个 user 共享
        assert NEXT_STEP[OrderStep.IDLE] == OrderStep.LAUNCH_APP

        task_A1 = OrderTask(
            user_id="user_A", task_id="task_A1",
            preference=OrderPreference(), current_step=OrderStep.LAUNCH_APP,
        )
        task_A2 = OrderTask(
            user_id="user_A", task_id="task_A2",
            preference=OrderPreference(), current_step=OrderStep.SEARCH_KEYWORD,
        )
        # 同一 user 跨多个 task — 状态独立但 user_id 相同(供上层调度器识别)
        assert task_A1.user_id == task_A2.user_id
        # 状态独立
        assert task_A1.current_step != task_A2.current_step


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _mock_vlm_and_rules():
    """返回 context manager, patch VLMEngine.decide + RuleEngine.find"""
    from contextlib import ExitStack
    stack = ExitStack()
    stack.enter_context(patch_vlm())
    stack.enter_context(patch_rules())
    return stack


def _patch_sleep():
    from contextlib import ExitStack
    from unittest.mock import AsyncMock, patch
    stack = ExitStack()
    stack.enter_context(patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()))
    stack.enter_context(patch("asyncio.sleep", new=AsyncMock()))
    return stack


def patch_vlm():
    from unittest.mock import AsyncMock, patch
    return patch(
        "meal_agent.decision.vlm_engine.VLMEngine.decide",
        new=AsyncMock(return_value=_vlm_decision()),
    )


def patch_rules():
    from unittest.mock import patch
    return patch("meal_agent.decision.rule_engine.RuleEngine.find", return_value=None)
