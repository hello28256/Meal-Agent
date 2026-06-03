"""拟人化执行器 - 延迟/抖动/错峰/误触,降低美团风控触发概率(架构红线 #4)。"""

from meal_agent.humanize.delay import gaussian_delay_ms
from meal_agent.humanize.jitter import jitter_coordinate, jittered_swipe
from meal_agent.humanize.mistake import maybe_mistouch_waypoints
from meal_agent.humanize.stagger import stagger_offset

__all__ = [
    "gaussian_delay_ms",
    "jitter_coordinate",
    "jittered_swipe",
    "maybe_mistouch_waypoints",
    "stagger_offset",
]
