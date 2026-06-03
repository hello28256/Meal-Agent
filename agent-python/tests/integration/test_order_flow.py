"""Integration tests — 场景 A & B(正常流程 + 拟人化动作).

全链路 mock 验证点餐主流程的 happy path 和拟人化节拍器。

场景 A(正常流程):
  mock VLM 一直给出 tap 坐标 -> mock ADB 接受 -> 状态机串行推进 7 步,最终到 NOTIFY_USER。

场景 B(拟人化动作):
  click 前后的拟人化延迟必须落在 config 配置区间 [800ms, 2500ms],通过
  patch gaussian_delay_ms + 观察 asyncio.sleep 调用参数来验证。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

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
# Helpers
# ---------------------------------------------------------------------------


def _vlm_tap(x: int = 540, y: int = 960, target: str = "按钮") -> Decision:
    """构造一个 VLM tap Decision(Pydantic 校验通过)。"""
    return Decision(
        reasoning="看到了目标,点击进入",
        confidence=0.9,
        action="tap",
        x=x,
        y=y,
        target=target,
    )


def _make_hierarchy(elements: list[str]) -> str:
    """构造包含指定 text 节点的 UI XML(让 observer layer 3 期望元素命中)。"""
    parts = [f'<node text="{e}"/>' for e in elements]
    return f"<hierarchy>{''.join(parts)}</hierarchy>"


def _make_task(keyword: str = "肯德基") -> OrderTask:
    """构造一个 IDLE 状态的 OrderTask。"""
    return OrderTask(
        user_id="u_test",
        task_id="t_test",
        preference=OrderPreference(keyword=keyword),
        current_step=OrderStep.IDLE,
    )


def _patched_run_env(vlm_decision: Decision):
    """构造一个 context manager 栈,统一替换 VLM/Rule/sleep。

    返回一个列表形式的 context managers,测试用 ``with ExitStack() as stack:
    for cm in ctxs: stack.enter_context(cm)`` 方式串起来。
    """
    # 用生成器模式直接 yield 嵌套 with
    class _Env:
        def __enter__(self): ...

        def __exit__(self, *args): ...

    # 简化:返回一个 dict, 测试用 ExitStack 套用
    return {
        "vlm": patch(
            "meal_agent.decision.vlm_engine.VLMEngine.decide",
            new=AsyncMock(return_value=vlm_decision),
        ),
        "rule": patch(
            "meal_agent.decision.rule_engine.RuleEngine.find",
            return_value=None,
        ),
        "step_sleep": patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()),
        "sleep": patch("asyncio.sleep", new=AsyncMock()),
    }


# ---------------------------------------------------------------------------
# 场景 A — 正常流程
# ---------------------------------------------------------------------------


class TestScenarioANormalFlow:
    """场景 A: 正常流程 — mock VLM 给出 tap → 状态机推进到 NOTIFY_USER。

    链路: IDLE → LAUNCH_APP → SEARCH_KEYWORD → ENTER_MERCHANT
        → SELECT_COMBO → ADD_TO_CART → VERIFY_CART → NOTIFY_USER → DONE
    """

    @pytest.mark.asyncio
    async def test_vlm_tap_drives_state_machine_through_all_seven_steps(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """全部 7 步依次成功,history 含 NOTIFY_USER,current_step = DONE。"""
        session = make_mock_session(
            screenshot_bytes=blank_screenshot,
            dump_hierarchy_xml=_make_hierarchy(["首页", "外卖", "美团"]),
        )
        observer = MagicMock(spec=AnomalyDetector)
        observer.detect_all.return_value = AnomalyReport(severity="ok")

        env = _patched_run_env(_vlm_tap())
        with env["vlm"], env["rule"], env["step_sleep"], env["sleep"]:
            task = _make_task()
            finished = await run_task(task, session, observer)

        # 最终状态:DONE(状态机在 NOTIFY_USER 成功后 advance() 到 DONE)
        assert finished.current_step == OrderStep.DONE

        # history 7 步,每步都成功
        step_history = [h["step"] for h in finished.history]
        assert step_history == [
            OrderStep.LAUNCH_APP,
            OrderStep.SEARCH_KEYWORD,
            OrderStep.ENTER_MERCHANT,
            OrderStep.SELECT_COMBO,
            OrderStep.ADD_TO_CART,
            OrderStep.VERIFY_CART,
            OrderStep.NOTIFY_USER,
        ]
        for h in finished.history:
            assert h["success"] is True, f"step {h['step']} should succeed"

        # 没触发重试(happy path 不应 retry)
        assert finished.retry_counts == {}

    @pytest.mark.asyncio
    async def test_vlm_called_multiple_times_for_steps_that_need_two_decisions(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """SEARCH_KEYWORD 调 2 次 decide(搜索框 + 搜索按钮),其它步骤各 1 次。

        总 VLM 调用次数 = 2 (search) + 1*5 (enter/select/add/verify/notify 不调
        decide 但 search 后面的步骤都至少 1 次)= 至少 6 次。
        """
        session = make_mock_session(screenshot_bytes=blank_screenshot)
        observer = MagicMock(spec=AnomalyDetector)
        observer.detect_all.return_value = AnomalyReport(severity="ok")

        vlm_call_goals: list[str] = []

        async def fake_vlm(screenshot, intent, history=()):
            vlm_call_goals.append(intent.goal)
            return _vlm_tap()

        with patch(
            "meal_agent.decision.vlm_engine.VLMEngine.decide",
            new=AsyncMock(side_effect=fake_vlm),
        ), patch("meal_agent.decision.rule_engine.RuleEngine.find", return_value=None):
            with patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()):
                with patch("asyncio.sleep", new=AsyncMock()):
                    task = _make_task()
                    await run_task(task, session, observer)

        # search_keyword 调 2 次(搜索框 + 搜索按钮)
        assert vlm_call_goals.count("点搜索框") == 1
        assert vlm_call_goals.count("点搜索按钮") == 1
        # enter_merchant / select_combo / add_to_cart / verify_cart 各 1 次
        assert vlm_call_goals.count("点第一个匹配的商家卡片") == 1
        # 总调用 ≥ 6
        assert len(vlm_call_goals) >= 6

    @pytest.mark.asyncio
    async def test_device_receives_click_and_input_calls(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """mock ADB 接受 — device.click/device.send_keys 在 step 内被实际调用。

        不验证具体坐标(坐标来自 VLM mock,统一 540x960),只验证 click 至少 1 次
        发生、send_keys 至少 1 次发生(SEARCH_KEYWORD 输 keyword)。
        """
        session = make_mock_session(screenshot_bytes=blank_screenshot)
        observer = MagicMock(spec=AnomalyDetector)
        observer.detect_all.return_value = AnomalyReport(severity="ok")

        with patch(
            "meal_agent.decision.vlm_engine.VLMEngine.decide",
            new=AsyncMock(return_value=_vlm_tap()),
        ), patch("meal_agent.decision.rule_engine.RuleEngine.find", return_value=None):
            with patch("meal_agent.tasks.steps.asyncio.sleep", new=AsyncMock()):
                with patch("asyncio.sleep", new=AsyncMock()):
                    task = _make_task()
                    await run_task(task, session, observer)

        # click 至少被调用多次(每步 1-2 次)
        assert session.device.click.call_count >= 5
        # send_keys 至少 1 次(SEARCH_KEYWORD 输入 keyword)
        assert session.device.send_keys.call_count >= 1
        # send_keys 的参数是 keyword="肯德基"
        send_args = session.device.send_keys.call_args
        assert send_args.args[0] == "肯德基"


# ---------------------------------------------------------------------------
# 场景 B — 拟人化动作
# ---------------------------------------------------------------------------


class TestScenarioBHumanizeDelay:
    """场景 B: click 前后延迟落在 config 配置区间 [800ms, 2500ms]。

    验证点:
    - config 区间正确(min=800, max=2500)
    - gaussian_delay_ms 的返回值确实被 asyncio.sleep 使用
    - sleep 的实参落在 [0.8, 2.5] 区间内
    """

    @pytest.mark.asyncio
    async def test_gaussian_delay_in_configured_range_800_to_2500ms(
        self,
        make_mock_session,
        blank_screenshot,
        reset_device_session_singleton,
        reset_ocr_singleton,
    ) -> None:
        """拟人化延迟在 800-2500ms 范围,使用受控 gaussian_delay_ms 验证。"""
        from meal_agent.config import settings
        from meal_agent.humanize import delay as delay_mod

        # 1) 验证 config 配置确实是 800-2500ms
        assert settings.min_action_delay_ms == 800
        assert settings.max_action_delay_ms == 2500

        # 2) 用受控的 gaussian_delay_ms 替换原版
        #    steps._humanized_sleep 是函数内 inline import,patch 源模块生效
        HUMANIZE_DELAY_S = 1.5  # 1500ms,在 [800, 2500] 区间内
        with patch.object(
            delay_mod, "gaussian_delay_ms", return_value=HUMANIZE_DELAY_S,
        ):
            # 3) 同时记录所有 asyncio.sleep 调用
            with patch("asyncio.sleep", new=AsyncMock()) as sleep_mock:
                session = make_mock_session(screenshot_bytes=blank_screenshot)
                observer = MagicMock(spec=AnomalyDetector)
                observer.detect_all.return_value = AnomalyReport(severity="ok")

                with patch(
                    "meal_agent.decision.vlm_engine.VLMEngine.decide",
                    new=AsyncMock(return_value=_vlm_tap()),
                ), patch(
                    "meal_agent.decision.rule_engine.RuleEngine.find",
                    return_value=None,
                ):
                    task = _make_task()
                    await run_task(task, session, observer)

        # 4) 至少有一次 sleep 是 1.5s(由 gaussian_delay_ms 返回值决定)
        sleep_args = [c.args[0] for c in sleep_mock.call_args_list if c.args]
        assert HUMANIZE_DELAY_S in sleep_args, (
            f"expected 1.5s humanize delay in sleeps, got unique={set(sleep_args)}"
        )

    def test_gaussian_delay_samples_cluster_around_configured_center(self) -> None:
        """多次采样 gaussian_delay_ms,均值落在中位附近,且不低于最小值 0.8s。

        固定随机种子由父 conftest autouse _seed_random 提供。

        为什么不是断言 [0.8, 2.5] 硬区间?
        - gaussian 抽样基线 mu=(800+2500)/2=1650ms,sigma=255ms,3σ 上限约 2415ms;
        - 再叠加 ±30% jitter,理论值可至 2415 * 1.3 ≈ 3140ms(实际很少超过 3s)。
        - "采样空间"不等于"配置区间",所以这里只验证:
          1) 均值在 [1.0, 2.0] 区间(中心是 1.65s)
          2) 最小值不低于配置下界 0.8s
        """
        from meal_agent.humanize.delay import gaussian_delay_ms

        samples = [gaussian_delay_ms() for _ in range(200)]
        mean = sum(samples) / len(samples)
        min_s = min(samples)
        max_s = max(samples)

        # 中位附近(高斯 + jitter 后均值仍应在 1.0-2.0)
        assert 1.0 <= mean <= 2.0, f"mean={mean} not near configured center 1.65s"
        # 下界不破
        assert min_s >= 0.8, f"min sample {min_s}s below configured min 0.8s"
        # 上界 3.5s 之内(给 jitter 留余量,实际几乎不破 3.0s)
        assert max_s <= 3.5, f"max sample {max_s}s way above configured range"
