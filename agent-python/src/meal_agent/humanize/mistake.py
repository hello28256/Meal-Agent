"""误触模拟 - 5% 概率先点邻近坐标再回点目标,模拟真实手指偏移。

调研 pitfall:真人点击从来不是 100% 命中目标,会有 ~5% 的微小偏移。
如果 Agent 永远 100% 命中,会留下"机器人特征"。
"""

import math
import random

from meal_agent.humanize.jitter import DEFAULT_JITTER_PX, jitter_coordinate

# 5% 误触概率(经验值,过高会拖慢任务,过低形同虚设)
DEFAULT_MISCLICK_PROB = 0.05
# 邻近坐标半径(像素),比 ±5px 抖动大一档,代表"手指大方向偏了"
DEFAULT_MISCLICK_RADIUS_PX = 15


def maybe_mistouch_waypoints(
    target: tuple[int, int],
    misclick_prob: float = DEFAULT_MISCLICK_PROB,
    radius_px: int = DEFAULT_MISCLICK_RADIUS_PX,
) -> list[tuple[int, int]]:
    """5% 概率先点邻近坐标再点目标;否则直接点目标(带 ±5px 抖动)。

    Args:
        target: 目标坐标(应用层意图落点)。
        misclick_prob: 误触概率,默认 0.05。
        radius_px: 邻近坐标在 target 周围的最大半径。

    Returns:
        点击坐标序列(1 或 2 个点)。每个点都已经过 jitter_coordinate 抖动。
    """
    # 目标本身也带 ±5px 抖动,与 jitter 策略一致
    target_jittered = jitter_coordinate(*target)

    if random.random() >= misclick_prob:
        return [target_jittered]

    # 在 target 周围 0.5*radius ~ radius 像素的环形带随机一个偏移点
    angle = random.uniform(0, 2 * math.pi)
    dist = random.uniform(radius_px * 0.5, radius_px)
    adjacent = (
        int(target_jittered[0] + math.cos(angle) * dist),
        int(target_jittered[1] + math.sin(angle) * dist),
    )
    # 邻近点也单独过一次 jitter(模拟误触之后手指再微抖一下)
    adjacent_jittered = jitter_coordinate(*adjacent, jitter_px=DEFAULT_JITTER_PX)
    return [adjacent_jittered, target_jittered]
