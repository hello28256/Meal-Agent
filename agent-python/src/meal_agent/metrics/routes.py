"""Prometheus /metrics 端点(按 ADR 0006 §5 关键指标)。

设计:
- 用独立 FastAPI app + 独立端口（settings.prometheus_port,默认 9090）
- 跟主 Agent HTTP 服务解耦,避免 /metrics 拖慢主业务
- 真实部署:Prometheus 直接抓 http://agent:9090/metrics

为什么独立 FastAPI app(不挂主 app):
- 抓 metrics 不需要 JWT/cookie,挂主 app 反而引入鉴权复杂度
- 独立端口便于 K8s Service 单独暴露(只对内网开放)
- prometheus_port 跟 http_port 解耦(主 8000 / 监控 9090)

为什么不直接 start_http_server:
- prometheus_client.start_http_server 用的是 wsgi,跟 FastAPI 异步生态不匹配
- 独立 FastAPI app 可以共享同一个 prometheus_client REGISTRY
- 单元测试可以用 httpx.AsyncClient 测本 app,无需起 socket
"""

from __future__ import annotations

from fastapi import FastAPI, Response

from meal_agent.config import settings
from meal_agent.metrics.prometheus_exporter import get_registry

# 独立 FastAPI app — 由 main.py lifespan 中用 uvicorn 单独拉起
metrics_app = FastAPI(
    title="Meal-Agent Metrics",
    version="0.1.0",
    description="Prometheus 抓取端点(独立端口)",
    # 显式禁用 docs(监控端点不需要交互文档)
    docs_url=None,
    redoc_url=None,
)


@metrics_app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    """Prometheus 标准抓取端点。

    响应 Content-Type 必须是 ``text/plain; version=0.0.4; charset=utf-8``(prom 协议)。
    """
    registry = get_registry()
    body = registry.render()
    return Response(
        content=body,
        media_type=registry.content_type(),
    )


@metrics_app.get("/health", include_in_schema=False)
async def health() -> dict[str, str]:
    """监控服务自身的健康检查(供 K8s liveness probe)。"""
    return {"status": "ok"}


def metrics_endpoint_config() -> dict[str, int | str]:
    """返回启动 uvicorn 需要的 host/port(供 main.py lifespan 调用)。"""
    return {
        "host": settings.http_host,
        "port": settings.prometheus_port,
    }


__all__ = [
    "metrics_app",
    "metrics_endpoint_config",
]
