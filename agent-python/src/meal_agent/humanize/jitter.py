"""坐标抖动 + 滑块轨迹扰动 - 模拟真实手指落点不确定性。

按架构红线 #4 + 调研 pitfall:真人的点击坐标会自然带 ±5px 偏移,
直接锁像素点击是显著的机器特征。
"""

import random

# 架构红线 #4:坐标抖动 ±5px
DEFAULT_JITTER_PX = 5
# 滑块轨迹每个采样点的扰动(比端点小,模拟手指微抖)
DEFAULT_TRAJECTORY_JITTER_PX = 2


def jitter_coordinate(
    x: int,
    y: int,
    jitter_px: int = DEFAULT_JITTER_PX,
) -> tuple[int, int]:
    """对单个坐标应用均匀分布的 ±jitter_px 抖动。"""
    return (x + random.randint(-jitter_px, jitter_px), y + random.randint(-jitter_px, jitter_px))


def jittered_swipe(
    start: tuple[int, int],
    end: tuple[int, int],
    steps: int = 20,
    jitter_px: int = DEFAULT_TRAJECTORY_JITTER_PX,
) -> list[tuple[int, int]]:
    """生成带随机扰动的滑块轨迹。

    在起点和终点之间线性插值 steps 个采样点,每个点叠加 ±jitter_px 扰动。
    起点/终点也应用 ±5px 抖动,组合起来更像真人滑动手势。

    Returns:
        [(x0, y0), (x1, y1), ..., (xn, yn)],共 steps+1 个点。
    """
    sx, sy = jitter_coordinate(*start)
    ex, ey = jitter_coordinate(*end)

    trajectory: list[tuple[int, int]] = []
    for i in range(steps + 1):
        t = i / steps
        # 线性插值 + 采样点扰动
        x = sx + (ex - sx) * t + random.uniform(-jitter_px, jitter_px)
        y = sy + (ey - sy) * t + random.uniform(-jitter_px, jitter_px)
        trajectory.append((int(x), int(y)))
    return trajectory
