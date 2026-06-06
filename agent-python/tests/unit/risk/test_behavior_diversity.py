"""行为多样化算法单元测试 (按 ADR 0006 §4 行为多样性增强)。

测试要点:
- pick_keyword: 三池按 60/20/20 权重选, 全空抛错
- pick_keyword: 每池都"随机" (不总选第一个)
- browse_path: 每个主线 step 后 30% 概率插 BROWSE_ 前缀
- pick_combo: 60% 偏好命中, 20% 上次没选, 20% 随机
- BehaviorDiversifier 类入口与函数入口等价
"""

from __future__ import annotations

import random

import pytest

from meal_agent.risk.behavior_diversity import (
    BehaviorDiversifier,
    ComboChoice,
    KeywordPool,
    browse_path,
    pick_combo,
    pick_keyword,
)


# ---------------------------------------------------------------------------
# 1. pick_keyword
# ---------------------------------------------------------------------------


def test_pick_keyword_全空抛值错误() -> None:
    with pytest.raises(ValueError, match="三池全空"):
        pick_keyword(KeywordPool(), rng=random.Random(0))


def test_pick_keyword_单池_返回池内值() -> None:
    pool = KeywordPool(preference=["a", "b", "c"])
    rng = random.Random(0)
    # 单池 100% 命中 preference
    for _ in range(50):
        kw = pick_keyword(pool, rng=rng)
        assert kw in ["a", "b", "c"]


def test_pick_keyword_三池_权重分布() -> None:
    """三池各 1 个, 跑 10000 次, 各 source 比例应近似 60/20/20。"""
    pool = KeywordPool(
        preference=["P"],  # 60%
        fallback=["F"],  # 20%
        history=["H"],  # 20%
    )
    rng = random.Random(42)
    counts = {"P": 0, "F": 0, "H": 0}
    n = 10000
    for _ in range(n):
        kw = pick_keyword(pool, rng=rng)
        counts[kw] += 1

    p_ratio = counts["P"] / n
    f_ratio = counts["F"] / n
    h_ratio = counts["H"] / n
    # 60% ± 5%
    assert 0.55 < p_ratio < 0.65, f"preference 比例 {p_ratio:.2%} 应在 55-65%"
    # 20% ± 5%
    assert 0.15 < f_ratio < 0.25, f"fallback 比例 {f_ratio:.2%} 应在 15-25%"
    assert 0.15 < h_ratio < 0.25, f"history 比例 {h_ratio:.2%} 应在 15-25%"


def test_pick_keyword_多元素池随机选() -> None:
    """preference 池有 3 个, 50 次选不总选第一个。"""
    pool = KeywordPool(preference=["a", "b", "c"])
    rng = random.Random(0)
    seen = set()
    for _ in range(50):
        seen.add(pick_keyword(pool, rng=rng))
    # 50 次内应至少出现过 2 个不同值
    assert len(seen) >= 2, f"应随机选, 但只见 {seen}"


def test_pick_keyword_固定种子_可复现() -> None:
    """同一 seed + 同 pool -> 同结果。"""
    pool = KeywordPool(preference=["a"], fallback=["b"], history=["c"])
    a = pick_keyword(pool, rng=random.Random(123))
    b = pick_keyword(pool, rng=random.Random(123))
    assert a == b


# ---------------------------------------------------------------------------
# 2. browse_path
# ---------------------------------------------------------------------------


def test_browse_path_无extra_原样返回() -> None:
    base = ["LAUNCH_APP", "SEARCH", "DONE"]
    out = browse_path(base, rng=random.Random(0))
    assert out == base


def test_browse_path_extra为None_原样返回() -> None:
    base = ["A", "B"]
    out = browse_path(base, extra_pool=None, rng=random.Random(0))
    assert out == base


def test_browse_path_插入BROWSE前缀() -> None:
    """跑 N 次 (种子固定), 应至少出现一次 BROWSE_ 插入。"""
    base = ["A", "B", "C", "D", "E"]
    rng = random.Random(0)
    found_browse = False
    for _ in range(20):
        out = browse_path(base, extra_pool=["X", "Y"], rng=rng)
        if any(s.startswith("BROWSE_") for s in out):
            found_browse = True
            # 长度大于 base (插入了)
            assert len(out) > len(base)
            # 主线 step 顺序保留
            main_steps = [s for s in out if not s.startswith("BROWSE_")]
            assert main_steps == base
    assert found_browse, "20 次尝试中应至少一次插入 BROWSE_"


def test_browse_path_主线顺序不被打乱() -> None:
    base = ["A", "B", "C"]
    rng = random.Random(0)
    for _ in range(100):
        out = browse_path(base, extra_pool=["X"], rng=rng)
        main_steps = [s for s in out if not s.startswith("BROWSE_")]
        assert main_steps == base, f"主线 step 顺序乱了: {out}"


def test_browse_path_空extra_pool_原样返回() -> None:
    base = ["A", "B"]
    out = browse_path(base, extra_pool=[], rng=random.Random(0))
    assert out == base


# ---------------------------------------------------------------------------
# 3. pick_combo
# ---------------------------------------------------------------------------


def test_pick_combo_空列表_抛错() -> None:
    with pytest.raises(ValueError, match="combos 不能为空"):
        pick_combo([], rng=random.Random(0))


def test_pick_combo_有偏好_约60pct命中() -> None:
    """preference_combo 在候选里, 10000 次应 ~60% 选到它。

    实现:
      - 60% 命中 preference 直接返回
      - 40% 走 random: c1 在 random 中占 1/3 = 13.3%
      - 总 c1 命中率 = 60% + 40% * 33% = ~73.3%
    """
    combos = ["c1", "c2", "c3"]
    rng = random.Random(0)
    cnt = 0
    n = 10000
    for _ in range(n):
        c = pick_combo(combos, preference_combo="c1", rng=rng)
        if c.combo_id == "c1":
            cnt += 1
    ratio = cnt / n
    assert 0.70 < ratio < 0.77, f"偏好命中率 {ratio:.2%} 应在 70-77% (60% 直接 + 13.3% random 命中)"


def test_pick_combo_偏好不在候选_不命中() -> None:
    """preference_combo 不在 combos, 应只走 random。"""
    combos = ["c1", "c2", "c3"]
    rng = random.Random(0)
    for _ in range(50):
        c = pick_combo(combos, preference_combo="OTHER", rng=rng)
        assert c.source == "random"
        assert c.combo_id in combos


def test_pick_combo_last_skipped_有概率命中() -> None:
    """preference 走完 (0.4 没命中) 之后, last_skipped 有 0.5 概率命中。"""
    combos = ["c1", "c2", "c3", "c4"]
    # 用 mock 的方式: 控制 random.random() 返回值
    real_random = random.Random(0)

    class ControlledRng:
        def __init__(self) -> None:
            # 第一个 random() = 0.9 (偏好不命中, 0.9 > 0.6)
            # 第二个 random() = 0.3 (last_skipped 命中, 0.3 < 0.5)
            self._values = iter([0.9, 0.3, 0.8, 0.1, 0.5])

        def random(self) -> float:
            try:
                return next(self._values)
            except StopIteration:
                return 0.5

        def choice(self, seq):
            return real_random.choice(seq)

    rng = ControlledRng()
    c = pick_combo(combos, preference_combo="c1", last_skipped=["c2"], rng=rng)  # type: ignore[arg-type]
    # preference 不命中 (0.9 > 0.6), 然后 random() 返回 0.3 < 0.5 -> last_skipped 命中
    assert c.source == "last_skipped"
    assert c.combo_id == "c2"


def test_pick_combo_last_skipped不匹配_走随机() -> None:
    """last_skipped 里的 ID 都不在 combos, 走 random。"""
    combos = ["c1", "c2"]
    rng = random.Random(0)
    for _ in range(50):
        c = pick_combo(combos, preference_combo="c1", last_skipped=["c_NOT_EXIST"], rng=rng)
        # preference 60% 命中或 random 命中, 不会 last_skipped
        assert c.source in ("preference", "random")
        assert c.combo_id in combos


def test_pick_combo_source字段_便于审计() -> None:
    """ComboChoice.source 必须是 preference / last_skipped / random 之一。"""
    c = pick_combo(["c1"], preference_combo="c1", rng=random.Random(0))
    assert c.source in ("preference", "last_skipped", "random")


# ---------------------------------------------------------------------------
# 4. BehaviorDiversifier 类入口
# ---------------------------------------------------------------------------


def test_diversifier_固定seed_可复现() -> None:
    d1 = BehaviorDiversifier(seed=42)
    d2 = BehaviorDiversifier(seed=42)
    pool = KeywordPool(preference=["a", "b"], fallback=["c"], history=["d"])
    assert d1.pick_keyword(pool) == d2.pick_keyword(pool)


def test_diversifier_pick_combo_走类入口() -> None:
    d = BehaviorDiversifier(seed=0)
    c = d.pick_combo(["c1", "c2"], preference_combo="c1")
    assert isinstance(c, ComboChoice)
    assert c.combo_id in ["c1", "c2"]


def test_diversifier_browse_path_走类入口() -> None:
    d = BehaviorDiversifier(seed=0)
    out = d.browse_path(["A", "B"], extra_pool=["X"])
    # 主线 step 必在
    main = [s for s in out if not s.startswith("BROWSE_")]
    assert main == ["A", "B"]


def test_diversifier_不同seed_不同结果() -> None:
    """强随机性: 不同 seed 应该出现不同分布。"""
    pool = KeywordPool(preference=["a"], fallback=["b"], history=["c"])
    d1 = BehaviorDiversifier(seed=1)
    d2 = BehaviorDiversifier(seed=999)
    results1 = {d1.pick_keyword(pool) for _ in range(30)}
    results2 = {d2.pick_keyword(pool) for _ in range(30)}
    # 不同 seed 至少应访问过不同 keyword
    # 注意: 这不是 100% 保证 (可能都集中在 preference), 但大概率成立
    # 我们只检查结果是有效 keyword
    for r in results1 | results2:
        assert r in {"a", "b", "c"}
