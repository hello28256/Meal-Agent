"""/health 端点。供 Java 业务服务确认 Agent 存活 + 接收控制命令的基础。"""

from datetime import UTC, datetime

from fastapi import APIRouter
from pydantic import BaseModel

from meal_agent import __version__
from meal_agent.config import settings

router = APIRouter()


class HealthResponse(BaseModel):
    service: str
    version: str
    status: str
    timestamp: str
    config_summary: dict


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """健康检查。返回服务基本信息 + 关键配置摘要（密码/密钥脱敏）。"""
    return HealthResponse(
        service="agent-python",
        version=__version__,
        status="UP",
        timestamp=datetime.now(UTC).isoformat(),
        config_summary={
            "http_port": settings.http_port,
            "rabbitmq_host": settings.rabbitmq_host,
            "anthropic_base_url": settings.anthropic_base_url or "(official)",
            "vlm_model": settings.vlm_model,
        },
    )
