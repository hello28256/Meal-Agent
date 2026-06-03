"""拟人化模块单元测试 (delay/jitter/stagger/mistake)。

不依赖网络/设备 — 所有函数是纯计算,直接 import 调用即可。
固定 random.seed 让延迟/抖动/误触可重放。
"""

from __future__ import annotations

import random

import pytest

from meal_agent.humanize import (
    gaussian_delay_ms,
    jitter_coordinate,
    jittered_swipe,
    maybe_mistouch_waypoints,
    stagger_offset,
)
from meal_agent.humanize.delay import MIN_DELAY_SEC
from meal_agent.humanize.jitter import (
    DEFAULT_JITTER_PX,
    DEFAULT_TRAJECTORY_JITTER_PX,
)
from meal_agent.humanize.mistake import DEFAULT_MISCLICK_PROB
from meal_agent.humanize.stagger import DEFAULT_STAGGER_WINDOW_SEC

# ---------------------------------------------------------------------------
# 1. delay.py — 高斯分布延迟
# ---------------------------------------------------------------------------


class TestGaussianDelayMs:
    """高斯分布延迟: 默认范围 [min_ms, max_ms],最小保护 0.1s。"""

    def test_returns_value_within_default_range(self) -> None:
        """默认配置下 (800-2500ms, jitter ±30%),返回值应在 [0.1, ~3.3] 之间。

        上界 = max_ms * (1 + jitter_ratio) = 2.5 * 1.3 = 3.25。
        高斯部分理论上界 ~ max_ms + 3*sigma,实际几乎不可达。
        """
        upper = 2.5 * 1.3  # 容忍二次抖动最大溢出
        for _ in range(200):
            delay = gaussian_delay_ms()
            assert MIN_DELAY_SEC <= delay <= upper

    def test_returns_value_within_custom_range(self) -> None:
        """自定义 [1000, 2000]ms 时,延迟应在 [1.0, 2.0] 之间(允许 0.1 截断保护外)。"""
        for _ in range(200):
            delay = gaussian_delay_ms(min_ms=1000, max_ms=2000, jitter_ratio=0.0)
            assert 1.0 <= delay <= 2.0

    def test_minimum_protection_clamps_low_values(self) -> None:
        """即便传入极端窄区间 (0-1ms),也应被 min protection 拉到 0.1s。"""
        for _ in range(50):
            delay = gaussian_delay_ms(min_ms=0, max_ms=1, jitter_ratio=0.0)
            assert delay >= MIN_DELAY_SEC

    def test_minimum_protection_clamps_very_small_range(self) -> None:
        """高斯采样可能因 sigma 极小出现 < 0.1s 的值,必须被 max 兜住。"""
        # min=0, max=1ms, gaussian(0.5, 0.15) 大部分时间 < 0.1s
        for _ in range(100):
            delay = gaussian_delay_ms(min_ms=0, max_ms=10, jitter_ratio=0.0)
            assert delay >= MIN_DELAY_SEC, f"delay {delay} 低于 0.1s 保护"

    def test_jitter_ratio_zero_produces_deterministic_distribution(self) -> None:
        """jitter_ratio=0 时(理论上)只受高斯部分影响;固定 seed 下延迟可预测。"""
        random.seed(42)
        d1 = gaussian_delay_ms(min_ms=1000, max_ms=1000, jitter_ratio=0.0)
        random.seed(42)
        d2 = gaussian_delay_ms(min_ms=1000, max_ms=1000, jitter_ratio=0.0)
        # 严格相同 min/max + jitter=0 时,延迟几乎完全相同(高斯均值点)
        assert abs(d1 - d2) < 1e-6

    def test_seconds_unit(self) -> None:
        """返回值单位是秒(不是毫秒)。"""
        # 1.5s 应该返回 ~1.5 不是 ~1500
        delay = gaussian_delay_ms(min_ms=1500, max_ms=1500, jitter_ratio=0.0)
        assert 0.1 <= delay <= 10.0  # 不是 1500
        assert abs(delay - 1.5) < 0.1


# ---------------------------------------------------------------------------
# 2. jitter.py — 坐标抖动
# ---------------------------------------------------------------------------


class TestJitterCoordinate:
    """坐标抖动: 单点 ±5px 均匀分布。"""

    def test_within_default_jitter_5px(self) -> None:
        """默认 jitter_px=5 时,抖动后坐标在 [x-5, x+5] 内。"""
        for _ in range(200):
            x, y = jitter_coordinate(100, 200)
            assert 95 <= x <= 105
            assert 195 <= y <= 205

    def test_within_custom_jitter(self) -> None:
        """自定义 jitter_px=10 时,范围 = [x-10, x+10]。"""
        for _ in range(200):
            x, y = jitter_coordinate(100, 200, jitter_px=10)
            assert 90 <= x <= 110
            assert 190 <= y <= 210

    def test_jitter_can_be_zero(self) -> None:
        """jitter_px=0 时退化为原坐标。"""
        for _ in range(10):
            x, y = jitter_coordinate(50, 60, jitter_px=0)
            assert (x, y) == (50, 60)

    def test_jitter_produces_variation(self) -> None:
        """多次调用,结果应有变化(非纯函数),证明 jitter 真生效。"""
        results = {jitter_coordinate(100, 100) for _ in range(50)}
        # 100 个像素里随机,50 次应该出现多个不同结果
        assert len(results) > 1

    def test_default_constant_is_5(self) -> None:
        """架构红线 #4: DEFAULT_JITTER_PX == 5(变更需 ADR 批准)。"""
        assert DEFAULT_JITTER_PX == 5


class TestJitteredSwipe:
    """滑块轨迹: 起点/终点抖动 + 中间采样点扰动。"""

    def test_returns_steps_plus_one_points(self) -> None:
        """steps=20 应返回 21 个点(steps + 1)。"""
        traj = jittered_swipe((0, 0), (100, 100), steps=20)
        assert len(traj) == 21

    def test_all_points_are_tuples(self) -> None:
        """每个点都是 (int, int) 元组。"""
        traj = jittered_swipe((10, 10), (90, 90), steps=5)
        for pt in traj:
            assert isinstance(pt, tuple)
            assert len(pt) == 2
            assert all(isinstance(c, int) for c in pt)

    def test_endpoints_jittered_within_5px(self) -> None:
        """起点和终点应用了 ±5px 抖动 + 轨迹抖动 ±2px,总偏移在 ±7px 内。"""
        traj = jittered_swipe((100, 100), (200, 200), steps=3)
        sx, sy = traj[0]
        ex, ey = traj[-1]
        # 起点/终点先 jitter_coordinate(±5) + 轨迹点 uniform(-2, 2) = ±7
        assert 93 <= sx <= 107
        assert 93 <= sy <= 107
        assert 193 <= ex <= 207
        assert 193 <= ey <= 207

    def test_trajectory_progresses_monotonically(self) -> None:
        """轨迹的 X 坐标应大致从起点向终点推进(允许扰动)。"""
        traj = jittered_swipe((0, 100), (200, 100), steps=10)
        # 中点 X 应在两端点之间(允许 ±5px 抖动)
        mid_x = traj[5][0]
        sx, _ = traj[0]
        ex, _ = traj[-1]
        assert sx - 10 <= mid_x <= ex + 10

    def test_trajectory_jitter_default_is_2px(self) -> None:
        """轨迹采样点抖动比端点小(DEFAULT_TRAJECTORY_JITTER_PX=2)。"""
        assert DEFAULT_TRAJECTORY_JITTER_PX == 2

    def test_custom_trajectory_jitter(self) -> None:
        """自定义 trajectory jitter_px=10 时,端点可在更大范围波动(±5 端点 + ±10 轨迹)。"""
        # 验证端点 t=1.0: sx∈[-5,5]→起点,(ex-sx)*1.0+uniform(-10,10)=ex±10
        # 端点 ex = 100 + uniform(-5, 5),再加 uniform(-10, 10) → 端点在 [85, 115]
        for _ in range(20):
            traj = jittered_swipe((0, 0), (100, 0), steps=5, jitter_px=10)
            end_x, end_y = traj[-1]
            assert 85 <= end_x <= 115, f"端点 x={end_x} 超出预期 [85, 115]"
            assert -15 <= end_y <= 15


# ---------------------------------------------------------------------------
# 3. stagger.py — 错峰偏移
# ---------------------------------------------------------------------------


class TestStaggerOffset:
    """错峰偏移: 同 user_id 给相同值,不同 user_id 给不同值。"""

    def test_same_user_id_returns_same_offset(self) -> None:
        """同一 user_id 多次调用 → 结果完全一致(SHA-256 稳定)。"""
        a = stagger_offset("user_123")
        b = stagger_offset("user_123")
        c = stagger_offset("user_123")
        assert a == b == c

    def test_different_user_ids_return_different_offsets(self) -> None:
        """不同 user_id 至少绝大多数不同(SHA-256 散列冲突概率极低)。"""
        offsets = {stagger_offset(f"user_{i}") for i in range(50)}
        # 50 个不同 user_id → 50 个不同 offset(实际可能因冲突略少,但应 > 45)
        assert len(offsets) >= 45

    def test_offset_within_window(self) -> None:
        """偏移应在 [0, window_sec) 之间。"""
        for i in range(100):
            offset = stagger_offset(f"user_{i}")
            assert 0 <= offset < DEFAULT_STAGGER_WINDOW_SEC

    def test_custom_window_respected(self) -> None:
        """自定义 window_sec=60 时,偏移应在 [0, 60)。"""
        for i in range(50):
            offset = stagger_offset(f"user_{i}", window_sec=60)
            assert 0 <= offset < 60

    def test_empty_user_id_raises(self) -> None:
        """空 user_id 必须抛 ValueError(架构红线 #3:多租户隔离不允许空 ID)。"""
        with pytest.raises(ValueError, match="user_id 不能为空"):
            stagger_offset("")

    def test_non_positive_window_raises(self) -> None:
        """window_sec <= 0 必须抛 ValueError(避免除零/负数)。"""
        with pytest.raises(ValueError, match="window_sec 必须为正整数"):
            stagger_offset("user_1", window_sec=0)
        with pytest.raises(ValueError, match="window_sec 必须为正整数"):
            stagger_offset("user_1", window_sec=-1)

    def test_returns_float(self) -> None:
        """返回 float 类型(便于和 asyncio.sleep 直接相乘)。"""
        offset = stagger_offset("user_abc")
        assert isinstance(offset, float)

    def test_deterministic_across_python_sessions(self) -> None:
        """SHA-256 跨进程稳定(不受 PYTHONHASHSEED 影响)。"""
        # 这里是单元测试不能跨进程,但用同样的字符串验证稳定即可
        expected = stagger_offset("user_xyz")
        for _ in range(10):
            assert stagger_offset("user_xyz") == expected


# ---------------------------------------------------------------------------
# 4. mistake.py — 5% 概率误触
# ---------------------------------------------------------------------------


class TestMaybeMistouchWaypoints:
    """误触: 5% 概率返回 [邻近点, 目标点],否则 [目标点]。"""

    def test_returns_list_of_tuples(self) -> None:
        """返回值是 list[tuple[int, int]]。"""
        result = maybe_mistouch_waypoints((100, 100))
        assert isinstance(result, list)
        assert all(isinstance(p, tuple) and len(p) == 2 for p in result)

    def test_no_mistake_returns_single_point(self) -> None:
        """misclick_prob=0 时一定不误触,返回 1 个点(目标点带 ±5px 抖动)。"""
        random.seed(0)
        for _ in range(20):
            result = maybe_mistouch_waypoints((100, 100), misclick_prob=0.0)
            assert len(result) == 1
            x, y = result[0]
            # 目标点经过 jitter_coordinate(±5px)
            assert 95 <= x <= 105
            assert 95 <= y <= 105

    def test_always_mistake_returns_two_points(self) -> None:
        """misclick_prob=1 时一定误触,返回 2 个点。"""
        for _ in range(20):
            result = maybe_mistouch_waypoints((100, 100), misclick_prob=1.0)
            assert len(result) == 2
            # 第二个点是目标点(带 ±5px 抖动)
            x, y = result[1]
            assert 95 <= x <= 105
            assert 95 <= y <= 105

    def test_mistake_probability_statistical(self) -> None:
        """1000 次采样中,~5% 应该误触(允许 ±3% 浮动)。"""
        random.seed(12345)
        n_samples = 1000
        n_mistakes = sum(
            1
            for _ in range(n_samples)
            if len(maybe_mistouch_waypoints((100, 100))) == 2
        )
        # 期望 50,允许 2% ~ 8%
        assert 20 <= n_mistakes <= 80, f"误触率 {n_mistakes / n_samples:.2%} 偏离 5% 太多"

    def test_mistake_target_always_last(self) -> None:
        """误触时,目标点(带 jitter)始终是最后一个 — 业务语义"先偏再点对"。"""
        for _ in range(20):
            result = maybe_mistouch_waypoints((500, 500), misclick_prob=1.0)
            assert len(result) == 2
            tx, ty = result[1]
            # 目标在 ±5px 内
            assert 495 <= tx <= 505
            assert 495 <= ty <= 505

    def test_mistake_adjacent_within_radius(self) -> None:
        """误触时,邻近点应在 target 周围 0.5*radius ~ radius 像素的环形带内。"""
        radius = 20
        for _ in range(20):
            result = maybe_mistouch_waypoints((500, 500), misclick_prob=1.0, radius_px=radius)
            ax, ay = result[0]
            tx, ty = result[1]
            # 考虑 jitter 抖动:邻近点理论半径 10-20px,再 ±5px 抖动
            # 用平方距离避免开方
            dx = ax - tx
            dy = ay - ty
            dist_sq = dx * dx + dy * dy
            # 最小半径 0.5*20=10, 减去 ±5 抖动 → 最小 5;最大 20+5=25
            assert 5 * 5 <= dist_sq <= 30 * 30, (
                f"邻近点({ax}, {ay}) 距目标({tx}, {ty}) 距离 sqrt({dist_sq}) 超出预期"
            )

    def test_default_prob_is_5_percent(self) -> None:
        """默认误触概率是 5%(经验值,变更需 ADR)。"""
        assert DEFAULT_MISCLICK_PROB == 0.05

    def test_all_points_have_jitter(self) -> None:
        """所有返回点都应经过 jitter(±5px 抖动)。"""
        for _ in range(30):
            result = maybe_mistouch_waypoints((300, 300), misclick_prob=0.0)
            x, y = result[0]
            # 即使没误触,目标点也带 ±5px 抖动
            assert 295 <= x <= 305
            assert 295 <= y <= 305
