"""高斯分布随机延迟 - 拟人化执行的节拍器。

按 ADR 0004 §2:外层拟人化用 normal(mu, sigma) 高斯分布 + 二次抖动。
mu=(min+max)/2, sigma=(max-min)*0.15;二次抖动 ±action_jitter_ratio。
最小延迟保护 0.1s,避免出现 0s 短路导致风控特征裸露。
"""

import random

from meal_agent.config import settings

# 最小延迟保护 0.1s(架构红线 #4:不能比真人的神经反射还快)
MIN_DELAY_SEC = 0.1


def gaussian_delay_ms(
    min_ms: int | None = None,
    max_ms: int | None = None,
    jitter_ratio: float | None = None,
) -> float:
    """高斯分布采样一个延迟(秒)。

    Args:
        min_ms: 延迟下界(毫秒),默认读 config.min_action_delay_ms。
        max_ms: 延迟上界(毫秒),默认读 config.max_action_delay_ms。
        jitter_ratio: 二次抖动比例(±),默认读 config.action_jitter_ratio。

    Returns:
        延迟秒数,带二次抖动,且不低于 0.1s。
    """
    if min_ms is None:
        min_ms = settings.min_action_delay_ms
    if max_ms is None:
        max_ms = settings.max_action_delay_ms
    if jitter_ratio is None:
        jitter_ratio = settings.action_jitter_ratio

    mu = (min_ms + max_ms) / 2
    sigma = (max_ms - min_ms) * 0.15

    # 第一层:高斯分布采样(让大部分动作落在中位附近,偶发慢动作)
    base_ms = random.gauss(mu, sigma)

    # 第二层:在 base 上叠加 ±jitter_ratio 抖动(打破规律性)
    jittered_ms = base_ms * (1 + random.uniform(-jitter_ratio, jitter_ratio))

    return max(MIN_DELAY_SEC, jittered_ms / 1000.0)
