"""美团风控模块（按 ADR 0006 §4）。

子模块:
- ip_pool:             商用代理 IP 池 + LRU 选 IP
- behavior_diversity:  搜索关键词 / 浏览路径 / 套餐选择的多样化算法
- account_health:      上报异常事件到 Java (POST /api/v1/risk/event)
- degradation:         查询用户健康度,决定是否降级 / 暂停

红线对齐:
- #3 多租户隔离:每个 user 独立的 cooldown + IP 使用记录
- #4 拟人化:行为多样化是拟人化的延伸
"""

from meal_agent.risk.account_health import AccountHealthReporter, HealthEvent, get_reporter
from meal_agent.risk.behavior_diversity import (
    BehaviorDiversifier,
    ComboChoice,
    KeywordPool,
    browse_path,
    pick_combo,
    pick_keyword,
)
from meal_agent.risk.degradation import (
    DegradationChecker,
    DegradationDecision,
    HealthLevel,
    is_in_cooldown,
)
from meal_agent.risk.ip_pool import IpLease, IpPool, IpPoolError

__all__ = [
    "AccountHealthReporter",
    "BehaviorDiversifier",
    "ComboChoice",
    "DegradationChecker",
    "DegradationDecision",
    "HealthEvent",
    "HealthLevel",
    "IpLease",
    "IpPool",
    "IpPoolError",
    "KeywordPool",
    "browse_path",
    "get_reporter",
    "is_in_cooldown",
    "pick_combo",
    "pick_keyword",
]
