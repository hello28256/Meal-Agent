"""FastAPI 应用入口。"""

import asyncio
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from loguru import logger

from meal_agent.api import health
from meal_agent.auth import routes as auth_routes
from meal_agent.config import settings
from meal_agent.metrics.routes import metrics_app, metrics_endpoint_config
from meal_agent.pool import routes as pool_routes
from meal_agent.pool.lifecycle import start_pool_lifecycle, stop_pool_lifecycle
from meal_agent.tasks.runner import (
    fetch_active_users,
    get_registry,
    start_consumer,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Meal-Agent Agent 启动, port={}", settings.http_port)
    # 0) 启动 Prometheus /metrics 端点(独立端口,跟主业务解耦)
    metrics_config = metrics_endpoint_config()
    metrics_server = uvicorn.Server(
        uvicorn.Config(
            metrics_app,
            host=metrics_config["host"],
            port=metrics_config["port"],  # type: ignore[arg-type]
            log_level="warning",
            access_log=False,
        )
    )
    metrics_task = asyncio.create_task(metrics_server.serve())
    logger.info(
        "[lifespan] Prometheus /metrics 启动 port={}", metrics_config["port"],
    )
    # 1) 启动模拟器池后台循环(心跳 reaper + 闲置 reaper)
    await start_pool_lifecycle()
    # 2) 从 Java 拉活跃用户列表 + 注册每个 user 的 MQ consumer
    users = await fetch_active_users()
    logger.info("[lifespan] 拉到活跃用户 {} 个: {}", len(users), users)
    start_consumer(users)
    try:
        yield
    finally:
        logger.info("Meal-Agent Agent 关闭中")
        registry = get_registry()
        if registry is not None:
            registry.stop_all()
        await stop_pool_lifecycle()
        # 停 /metrics 服务
        metrics_server.should_exit = True
        try:
            await asyncio.wait_for(metrics_task, timeout=3.0)
        except (TimeoutError, asyncio.CancelledError):
            metrics_task.cancel()
        logger.info("Meal-Agent Agent 已关闭")


app = FastAPI(
    title="Meal-Agent Agent",
    version="0.1.0",
    description="Android 模拟器操控 + VLM 决策 + 拟人化策略",
    lifespan=lifespan,
)

# 路由注册
app.include_router(health.router, prefix="/api/v1", tags=["health"])
app.include_router(pool_routes.router)
app.include_router(auth_routes.router)
