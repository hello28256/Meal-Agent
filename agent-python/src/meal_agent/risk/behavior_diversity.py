"""行为多样化算法（按 ADR 0006 §4 行为多样性增强）。

维度:
1. 搜索关键词:从"历史 / 偏好 / 上次没选"三池随机,避免每次都用同一关键词
2. 浏览路径:在主线 step 之间随机插入 1-2 个"路过"动作（不相关商家）
3. 套餐选择:60% 偏好 / 20% 随机 / 20% 上次没选的

为什么不放 100% 随机?
- 用户偏好是核心（红线：拟人化 ≠ 失控）
- 完全随机 → 用户感觉"我设的口味完全没用"
- 60/20/20 是经验值，偏向偏好但保留个性

为什么用 dataclass + 模块级函数而不是类:
- 这是纯函数，没有可变状态
- 单元测试更简单（不需要 mock）
- 多个 worker 可以同时调用（无锁）
"""

from __future__ import annotations

import random
from collections.abc import Iterable
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# 数据类
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class KeywordPool:
    """搜索关键词三池（按 ADR 0006 §4 行为多样性增强）。

    Attributes:
        preference: 用户偏好关键词（最高优先级，60% 权重）。
        history:    历史已用关键词（避免重复）。
        fallback:   兜底池（历史中"上次没选的"）— 用来打破循环。
    """

    preference: list[str] = field(default_factory=list)
    history: list[str] = field(default_factory=list)
    fallback: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ComboChoice:
    """套餐选择结果（含原因，便于审计）。"""

    combo_id: str
    source: str  # preference | random | last_skipped


# ---------------------------------------------------------------------------
# 关键词
# ---------------------------------------------------------------------------

# 权重：偏好 60% / 随机 20% / 上次没选 20%
_WEIGHT_PREFERENCE = 0.6
_WEIGHT_FALLBACK = 0.2
_WEIGHT_RANDOM = 0.2


def pick_keyword(
    pool: KeywordPool,
    *,
    rng: random.Random | None = None,
) -> str:
    """从三池按权重选一个搜索关键词。

    Args:
        pool: 关键词池（偏好 / 历史 / 兜底）。
        rng:  可选 random.Random 实例（便于测试注入种子）。

    Returns:
        选中的关键词字符串。

    Raises:
        ValueError: 三池全空。
    """
    r = rng or random
    candidates: list[tuple[str, str]] = []  # (source, keyword)
    if pool.preference:
        # 偏好池:随机选一个（避免总是第一个）
        candidates.append(("preference", r.choice(pool.preference)))
    if pool.fallback:
        candidates.append(("fallback", r.choice(pool.fallback)))
    if pool.history:
        candidates.append(("random", r.choice(pool.history)))

    if not candidates:
        raise ValueError("KeywordPool 三池全空,无法 pick_keyword")

    # 按权重选 source
    weights = []
    sources = []
    for src, kw in candidates:
        if src == "preference":
            w = _WEIGHT_PREFERENCE
        elif src == "fallback":
            w = _WEIGHT_FALLBACK
        else:
            w = _WEIGHT_RANDOM
        weights.append(w)
        sources.append((src, kw))

    chosen_src, chosen_kw = r.choices(sources, weights=weights, k=1)[0]
    return chosen_kw


# ---------------------------------------------------------------------------
# 浏览路径
# ---------------------------------------------------------------------------


def browse_path(
    base_steps: Iterable[str],
    *,
    extra_pool: Iterable[str] | None = None,
    rng: random.Random | None = None,
) -> list[str]:
    """在主线 step 之间插入 1-2 个"路过"动作。

    Args:
        base_steps: 主线 step 序列（如 ["LAUNCH_APP", "SEARCH_KEYWORD", ...]）。
        extra_pool: 候选路过动作（如 ["VIEW_NEARBY", "VIEW_RECOMMEND", "VIEW_RANKING"]）。
                    传 None → 不插入（用于测试 / 调试）。
        rng:       可选 random.Random。

    Returns:
        插入后路径，每个"路过"动作带 ``BROWSE_`` 前缀区分。
    """
    r = rng or random
    if not extra_pool:
        return list(base_steps)

    pool = list(extra_pool)
    if not pool:
        return list(base_steps)

    out: list[str] = []
    for step in base_steps:
        out.append(step)
        # 每个主线 step 后 30% 概率插一个"路过"
        if r.random() < 0.3:
            out.append(f"BROWSE_{r.choice(pool)}")
    return out


# ---------------------------------------------------------------------------
# 套餐
# ---------------------------------------------------------------------------


def pick_combo(
    combos: list[str],
    preference_combo: str | None = None,
    last_skipped: list[str] | None = None,
    *,
    rng: random.Random | None = None,
) -> ComboChoice:
    """按 60/20/20 权重选套餐。

    Args:
        combos:        候选套餐 ID 列表。
        preference_combo: 偏好套餐 ID（必选,任一池子为空时仍可工作）。
        last_skipped:  上次没选的套餐列表。
        rng:           可选 random.Random。

    Returns:
        ComboChoice（含 source 字段,便于审计）。
    """
    r = rng or random
    if not combos:
        raise ValueError("combos 不能为空")

    # 偏好命中
    if preference_combo and preference_combo in combos and r.random() < 0.6:
        return ComboChoice(combo_id=preference_combo, source="preference")

    # 上次没选
    if last_skipped:
        eligible = [c for c in last_skipped if c in combos]
        if eligible and r.random() < 0.5:  # 0.2 / (0.2 + 0.2) 的条件概率
            return ComboChoice(combo_id=r.choice(eligible), source="last_skipped")

    # 随机
    return ComboChoice(combo_id=r.choice(combos), source="random")


# ---------------------------------------------------------------------------
# 面向对象入口（便于 DI）
# ---------------------------------------------------------------------------


class BehaviorDiversifier:
    """行为多样化统一入口（按 ADR 0006 §4 §行为多样性增强）。

    用法:
        diver = BehaviorDiversifier()
        kw = diver.pick_keyword(pool)
        path = diver.browse_path(["LAUNCH_APP", "SEARCH_KEYWORD"], extra=["NEARBY"])
        combo = diver.pick_combo(["c1", "c2", "c3"], preference_combo="c1")
    """

    def __init__(self, seed: int | None = None) -> None:
        # 注入种子便于测试；不传则用系统随机
        self._rng = random.Random(seed)

    def pick_keyword(self, pool: KeywordPool) -> str:
        return pick_keyword(pool, rng=self._rng)

    def browse_path(
        self, base_steps: Iterable[str], *, extra_pool: Iterable[str] | None = None
    ) -> list[str]:
        return browse_path(base_steps, extra_pool=extra_pool, rng=self._rng)

    def pick_combo(
        self,
        combos: list[str],
        preference_combo: str | None = None,
        last_skipped: list[str] | None = None,
    ) -> ComboChoice:
        return pick_combo(
            combos,
            preference_combo=preference_combo,
            last_skipped=last_skipped,
            rng=self._rng,
        )


__all__ = [
    "BehaviorDiversifier",
    "ComboChoice",
    "KeywordPool",
    "browse_path",
    "pick_combo",
    "pick_keyword",
]
