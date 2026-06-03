"""Prometheus 指标定义（按 ADR 0006 §5 关键指标）。

指标清单(按 ADR 0006 §5 关键指标 10 个,本模块先实装 5 个核心):
- Counter:
    - meal_agent_vlm_calls_total{model, decision}        VLM 调用次数
    - meal_agent_anomaly_detected_total{category, layer} 异常检测命中次数
    - meal_agent_handoff_total{reason}                   用户接管触发次数
- Histogram:
    - meal_agent_step_duration_seconds{step}             单步耗时
    - meal_agent_vlm_decision_seconds{model}             VLM 决策耗时
- Gauge:
    - meal_agent_active_emulators{state}                 当前活跃模拟器数

设计:
- 用 prometheus_client 单例 CollectorRegistry(避免重复注册)
- 提供 StepTimer / measure() context manager,简化调用方
- 标签值必须用枚举（model / decision / category / layer）— 防止 cardinality 爆炸
- 不暴露 user_id 作为 label（红线 #3 + 避免 cardinality 爆炸）

为什么不用 FastAPI app.state 全局:
- prometheus_client 自带 REGISTRY 是 thread-local 友好
- 单元测试可以 reset 单例,生产代码不动
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from loguru import logger
from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from prometheus_client.exposition import CONTENT_TYPE_LATEST


# ---------------------------------------------------------------------------
# 单例 Registry
# ---------------------------------------------------------------------------


class PrometheusRegistry:
    """指标注册中心（单例）。

    为什么不用默认 REGISTRY:
    - 测试隔离:每个测试可以 new 一个独立 registry,避免指标串扰
    - 多应用隔离:同进程跑多个 Agent（如 worker pool）不会冲突
    """

    _instance: PrometheusRegistry | None = None

    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        # Counter: VLM 调用
        self.vlm_calls_total = Counter(
            "meal_agent_vlm_calls_total",
            "VLM 调用总次数（按 model + decision 分维度）",
            labelnames=("model", "decision"),
            registry=self.registry,
        )
        # Counter: 异常检测
        self.anomaly_detected_total = Counter(
            "meal_agent_anomaly_detected_total",
            "异常检测命中次数（按 category + layer 分维度）",
            labelnames=("category", "layer"),
            registry=self.registry,
        )
        # Counter: 用户接管
        self.handoff_total = Counter(
            "meal_agent_handoff_total",
            "用户接管触发次数（按 reason 分维度）",
            labelnames=("reason",),
            registry=self.registry,
        )
        # Histogram: 单步耗时
        self.step_duration_seconds = Histogram(
            "meal_agent_step_duration_seconds",
            "单步执行耗时（秒,按 step 分维度）",
            labelnames=("step",),
            buckets=(0.5, 1, 2, 5, 10, 30, 60, 120, 300),
            registry=self.registry,
        )
        # Histogram: VLM 决策耗时
        self.vlm_decision_seconds = Histogram(
            "meal_agent_vlm_decision_seconds",
            "VLM 决策耗时（秒,按 model 分维度）",
            labelnames=("model",),
            buckets=(0.5, 1, 2, 5, 10, 30, 60),
            registry=self.registry,
        )
        # Gauge: 活跃模拟器
        self.active_emulators = Gauge(
            "meal_agent_active_emulators",
            "当前活跃模拟器数（按 state 分维度:warm/busy/dead/draining）",
            labelnames=("state",),
            registry=self.registry,
        )
        logger.debug("[metrics] PrometheusRegistry 初始化完成")

    @classmethod
    def get_default(cls) -> PrometheusRegistry:
        """获取默认单例（懒加载）。"""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_default(cls) -> None:
        """重置默认单例（仅供测试）。"""
        cls._instance = None

    def render(self) -> bytes:
        """生成 /metrics 响应体。"""
        return generate_latest(self.registry)

    def content_type(self) -> str:
        return CONTENT_TYPE_LATEST


def get_registry() -> PrometheusRegistry:
    """获取默认 PrometheusRegistry（便捷入口）。"""
    return PrometheusRegistry.get_default()


# ---------------------------------------------------------------------------
# 便捷访问（直接拿到指标对象,适合状态机 / VLMClient 内部调用）
# ---------------------------------------------------------------------------


def vlm_total() -> Counter:
    return get_registry().vlm_calls_total


def anomaly_total() -> Counter:
    return get_registry().anomaly_detected_total


def handoff_total() -> Counter:
    return get_registry().handoff_total


def step_duration_seconds() -> Histogram:
    return get_registry().step_duration_seconds


def vlm_decision_seconds() -> Histogram:
    return get_registry().vlm_decision_seconds


def active_emulators() -> Gauge:
    return get_registry().active_emulators


# ---------------------------------------------------------------------------
# 计时器（context manager / decorator helper）
# ---------------------------------------------------------------------------


class StepTimer:
    """单步耗时计时器 — 用法::

        with StepTimer("LAUNCH_APP"):
            await run_step(...)

    等价于:
        t0 = time.time()
        try:
            ...
        finally:
            step_duration_seconds.labels(step="LAUNCH_APP").observe(time.time() - t0)
    """

    def __init__(self, step: str) -> None:
        self._step = step
        self._t0: float = 0.0

    def __enter__(self) -> StepTimer:
        self._t0 = time.time()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        elapsed = time.time() - self._t0
        try:
            step_duration_seconds().labels(step=self._step).observe(elapsed)
        except Exception as e:  # noqa: BLE001 - 指标失败不能影响主流程
            logger.debug("[metrics] step_duration observe 失败 step={} err={}", self._step, e)


@contextmanager
def measure(metric: Histogram, **labels: str) -> Iterator[None]:
    """通用 Histogram 计时（用于 VLM 等非 step 场景）。

    用法::
        with measure(vlm_decision_seconds(), model="claude-sonnet-4-6"):
            await vlm.decide(...)
    """
    t0 = time.time()
    try:
        yield
    finally:
        elapsed = time.time() - t0
        try:
            metric.labels(**labels).observe(elapsed)
        except Exception as e:  # noqa: BLE001
            logger.debug("[metrics] histogram observe 失败 labels={} err={}", labels, e)


# 类型别名（让 __init__.py 导出更整洁）
CounterMetric = Counter
HistogramMetric = Histogram


__all__ = [
    "Counter",
    "CounterMetric",
    "Gauge",
    "Histogram",
    "HistogramMetric",
    "PrometheusRegistry",
    "StepTimer",
    "active_emulators",
    "anomaly_total",
    "get_registry",
    "handoff_total",
    "measure",
    "step_duration_seconds",
    "vlm_decision_seconds",
    "vlm_total",
]
