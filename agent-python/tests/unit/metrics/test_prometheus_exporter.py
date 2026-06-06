"""Prometheus exporter 单元测试（按 ADR 0006 §5 关键指标）。

测试要点:
- 单例 registry: get_default 多次返回同一实例
- 重置: reset_default 可让下次拿新实例
- 5 个核心指标 (Counter/Counter/Counter/Histogram/Histogram/Gauge) 全部注册
- Counter.labels().inc() 后 render() 输出含指标名 + labels
- Histogram.observe() 后 render() 包含 _bucket/_sum/_count
- Gauge.labels().set() 后 render() 包含值
- StepTimer / measure context manager 正常计时
- content_type 是 text/plain version=0.0.4
- /metrics 端点: 指标格式 (line format) 合规
"""

from __future__ import annotations

import time

import pytest

from meal_agent.metrics.prometheus_exporter import (
    PrometheusRegistry,
    StepTimer,
    measure,
)


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_singleton() -> None:
    """每个测试前重置默认单例, 防止 counter 值累加干扰。"""
    PrometheusRegistry.reset_default()
    yield
    PrometheusRegistry.reset_default()


@pytest.fixture
def reg() -> PrometheusRegistry:
    return PrometheusRegistry.get_default()


# ---------------------------------------------------------------------------
# 1. 单例 / 重置
# ---------------------------------------------------------------------------


def test_get_default_singleton() -> None:
    a = PrometheusRegistry.get_default()
    b = PrometheusRegistry.get_default()
    assert a is b, "get_default 应返回同一实例"


def test_reset_default_creates_new() -> None:
    a = PrometheusRegistry.get_default()
    PrometheusRegistry.reset_default()
    b = PrometheusRegistry.get_default()
    assert a is not b, "reset_default 后应拿到新实例"


def test_independent_registries_isolated() -> None:
    """两个独立 registry, 一个 inc 不会影响另一个。"""
    a = PrometheusRegistry()
    b = PrometheusRegistry()
    a.vlm_calls_total.labels(model="claude-sonnet-4-6", decision="click").inc()
    # b 的同名指标值是 0
    assert b.vlm_calls_total.labels(model="claude-sonnet-4-6", decision="click")._value.get() == 0


# ---------------------------------------------------------------------------
# 2. 指标对象类型
# ---------------------------------------------------------------------------


def test_registry_has_5_core_metrics(reg: PrometheusRegistry) -> None:
    """ADR §5 要求 5 类指标全部存在。"""
    assert reg.vlm_calls_total is not None
    assert reg.anomaly_detected_total is not None
    assert reg.handoff_total is not None
    assert reg.step_duration_seconds is not None
    assert reg.vlm_decision_seconds is not None
    assert reg.active_emulators is not None


def test_metric_types(reg: PrometheusRegistry) -> None:
    """指标必须是 Counter / Histogram / Gauge 类型。"""
    from prometheus_client import Counter, Gauge, Histogram

    assert isinstance(reg.vlm_calls_total, Counter)
    assert isinstance(reg.anomaly_detected_total, Counter)
    assert isinstance(reg.handoff_total, Counter)
    assert isinstance(reg.step_duration_seconds, Histogram)
    assert isinstance(reg.vlm_decision_seconds, Histogram)
    assert isinstance(reg.active_emulators, Gauge)


# ---------------------------------------------------------------------------
# 3. Counter labels().inc() 触发
# ---------------------------------------------------------------------------


def test_counter_inc_appears_in_render(reg: PrometheusRegistry) -> None:
    reg.vlm_calls_total.labels(model="claude-sonnet-4-6", decision="click").inc(3)
    out = reg.render().decode("utf-8")
    # Prometheus line format: meal_agent_vlm_calls_total{model="...",decision="..."} 3.0
    assert "meal_agent_vlm_calls_total" in out
    assert 'model="claude-sonnet-4-6"' in out
    assert 'decision="click"' in out


def test_counter_accumulates(reg: PrometheusRegistry) -> None:
    """多次 inc, 值累加。"""
    c = reg.vlm_calls_total.labels(model="haiku", decision="decide")
    c.inc()
    c.inc()
    c.inc(5)
    # Prometheus client 内部用 _value.get() 拿当前值
    assert c._value.get() == 7


def test_anomaly_counter_with_labels(reg: PrometheusRegistry) -> None:
    reg.anomaly_detected_total.labels(category="captcha", layer="layer1").inc()
    out = reg.render().decode("utf-8")
    assert "meal_agent_anomaly_detected_total" in out
    assert 'category="captcha"' in out
    assert 'layer="layer1"' in out


def test_handoff_counter(reg: PrometheusRegistry) -> None:
    reg.handoff_total.labels(reason="captcha").inc(2)
    out = reg.render().decode("utf-8")
    assert "meal_agent_handoff_total" in out
    assert 'reason="captcha"' in out


# ---------------------------------------------------------------------------
# 4. Histogram
# ---------------------------------------------------------------------------


def test_histogram_observe_appears_in_render(reg: PrometheusRegistry) -> None:
    h = reg.step_duration_seconds.labels(step="LAUNCH_APP")
    h.observe(0.5)
    h.observe(1.5)
    h.observe(3.0)
    out = reg.render().decode("utf-8")
    # histogram 输出 _bucket / _sum / _count
    assert "meal_agent_step_duration_seconds_bucket" in out
    assert "meal_agent_step_duration_seconds_sum" in out
    assert "meal_agent_step_duration_seconds_count" in out
    assert 'step="LAUNCH_APP"' in out


def test_histogram_count_correct(reg: PrometheusRegistry) -> None:
    h = reg.vlm_decision_seconds.labels(model="sonnet")
    for _ in range(5):
        h.observe(0.7)
    out = reg.render().decode("utf-8")
    # 找 _count 行
    for line in out.splitlines():
        if 'meal_agent_vlm_decision_seconds_count' in line and 'model="sonnet"' in line:
            assert "5.0" in line
            return
    pytest.fail("未找到 _count 行")


# ---------------------------------------------------------------------------
# 5. Gauge
# ---------------------------------------------------------------------------


def test_gauge_set_appears_in_render(reg: PrometheusRegistry) -> None:
    reg.active_emulators.labels(state="warm").set(8)
    reg.active_emulators.labels(state="busy").set(3)
    out = reg.render().decode("utf-8")
    assert "meal_agent_active_emulators" in out
    assert 'state="warm"' in out
    assert 'state="busy"' in out


def test_gauge_can_increment_and_decrement(reg: PrometheusRegistry) -> None:
    g = reg.active_emulators.labels(state="dead")
    g.set(5)
    g.inc(2)  # 7
    g.dec(3)  # 4
    assert g._value.get() == 4


# ---------------------------------------------------------------------------
# 6. /metrics 端点输出格式
# ---------------------------------------------------------------------------


def test_render_content_type(reg: PrometheusRegistry) -> None:
    """content_type 必须是 Prometheus 标准格式 (text/plain + version)。"""
    ct = reg.content_type()
    assert ct.startswith("text/plain;")
    assert "charset=utf-8" in ct
    # 兼容 0.0.4 (老 prom client) 和 1.0.0 (新 prom client)
    assert ("version=0.0.4" in ct) or ("version=1.0.0" in ct)


def test_render_contains_help_lines(reg: PrometheusRegistry) -> None:
    """Prometheus 格式每个 metric 都有 # HELP 行。"""
    reg.vlm_calls_total.labels(model="m", decision="d").inc()
    out = reg.render().decode("utf-8")
    assert "# HELP meal_agent_vlm_calls_total" in out
    assert "# TYPE meal_agent_vlm_calls_total counter" in out


# ---------------------------------------------------------------------------
# 7. StepTimer / measure
# ---------------------------------------------------------------------------


def test_step_timer_records_duration(reg: PrometheusRegistry) -> None:
    with StepTimer("LAUNCH_APP"):
        time.sleep(0.05)  # 50ms

    out = reg.render().decode("utf-8")
    # 至少 _count 应该是 1
    for line in out.splitlines():
        if "step_duration_seconds_count" in line and 'step="LAUNCH_APP"' in line:
            assert "1.0" in line
            return
    pytest.fail("未找到 step_duration_seconds_count")


def test_step_timer_handles_exception(reg: PrometheusRegistry) -> None:
    """异常时也要 observe (finally 语义)。"""
    with pytest.raises(RuntimeError):
        with StepTimer("BAD_STEP"):
            time.sleep(0.01)
            raise RuntimeError("boom")

    out = reg.render().decode("utf-8")
    for line in out.splitlines():
        if "step_duration_seconds_count" in line and 'step="BAD_STEP"' in line:
            assert "1.0" in line
            return
    pytest.fail("异常路径下未观察 step_duration")


def test_measure_context_manager(reg: PrometheusRegistry) -> None:
    with measure(reg.vlm_decision_seconds, model="sonnet"):
        time.sleep(0.02)

    out = reg.render().decode("utf-8")
    for line in out.splitlines():
        if "vlm_decision_seconds_count" in line and 'model="sonnet"' in line:
            assert "1.0" in line
            return
    pytest.fail("measure 未观察 histogram")


# ---------------------------------------------------------------------------
# 8. 不暴露 user_id label (红线 #3 多租户隔离)
# ---------------------------------------------------------------------------


def test_no_user_id_label_in_metric_names() -> None:
    """指标名 / 标签名都不能含 user_id (避免 cardinality 爆炸 + 多租户泄露)。"""
    r = PrometheusRegistry()
    metric_names = [
        r.vlm_calls_total._name,
        r.anomaly_detected_total._name,
        r.handoff_total._name,
        r.step_duration_seconds._name,
        r.vlm_decision_seconds._name,
        r.active_emulators._name,
    ]
    for name in metric_names:
        assert "user" not in name.lower(), f"指标名含 'user': {name}"
        assert "user_id" not in name, f"指标名含 'user_id': {name}"


def test_known_label_values_dont_leak_user() -> None:
    """label 必须是有限枚举 (model / decision / state / reason / category / layer / step)，
    不应有 user_id。"""
    r = PrometheusRegistry()
    r.vlm_calls_total.labels(model="m", decision="d").inc()
    # 取 labelnames
    assert r.vlm_calls_total._labelnames == ("model", "decision")
    assert r.anomaly_detected_total._labelnames == ("category", "layer")
    assert r.handoff_total._labelnames == ("reason",)
    assert r.active_emulators._labelnames == ("state",)
