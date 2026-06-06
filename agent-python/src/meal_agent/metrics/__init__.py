"""监控模块（按 ADR 0006 §5 监控告警）。

子模块:
- prometheus_exporter: prometheus_client 定义所有指标 + 单例
- routes:              FastAPI /metrics 端点（独立端口由 uvicorn 起,不挂在主 app）

红线对齐:
- #2 VLM 单订单成本控制:Histogram 强制让 Grafana 画 P99
- #3 多租户隔离:标签含 user_id 时必须脱敏（只取 hash 前 8 位）
"""

from meal_agent.metrics.prometheus_exporter import (
    CounterMetric,
    HistogramMetric,
    PrometheusRegistry,
    StepTimer,
    active_emulators,
    anomaly_total,
    get_registry,
    handoff_total,
    measure,
    step_duration_seconds,
    vlm_decision_seconds,
    vlm_total,
)
from meal_agent.metrics.routes import metrics_app, metrics_endpoint_config

__all__ = [
    "CounterMetric",
    "HistogramMetric",
    "PrometheusRegistry",
    "StepTimer",
    "active_emulators",
    "anomaly_total",
    "get_registry",
    "handoff_total",
    "measure",
    "metrics_app",
    "metrics_endpoint_config",
    "step_duration_seconds",
    "vlm_decision_seconds",
    "vlm_total",
]
