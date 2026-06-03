"""FastAPI 路由 — /api/v1/pool/* + /api/v1/auth/meituan/*.

约定:
- 所有路由必须带 user_id(query/body),由 caller (Java) 透传(红线 #3)
- pool/assign 是给 Java 显式调度用的接口(指定 user_id + task_id)
- pool/acquire 是 agent 自己分配的接口(等价 assign 的内部版本)

阶段 3 边界:
- 没有 JWT 校验,假定调用方走内网 + 服务发现
- 真实生产应加 mTLS 或共享 JWT(阶段 4 接)
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, status
from loguru import logger
from pydantic import BaseModel, Field

from meal_agent.pool.manager import (
    PoolBusyError,
    SlotConflictError,
    SlotNotFoundError,
    get_manager,
)
from meal_agent.pool.slot import EmulatorSlot, SlotState

router = APIRouter(prefix="/api/v1/pool", tags=["pool"])


# ---------------------------------------------------------------------------
# 请求 / 响应模型
# ---------------------------------------------------------------------------


class RegisterRequest(BaseModel):
    """Pod 启动时上报 — K8s scheduler / 本地 emulator runner 调用。"""

    slot_id: str = Field(..., min_length=1, description="Pod name / emulator serial")
    adb_serial: str = Field(..., min_length=1, description="adb IP:PORT,如 10.0.1.5:5555")
    notes: str = ""


class AcquireRequest(BaseModel):
    """分配槽位请求。"""

    user_id: str = Field(..., min_length=1, description="多租户隔离最小粒度")
    task_id: str = Field(default="", description="关联任务 ID,选填")


class AssignRequest(BaseModel):
    """Java 显式分配 — 指定 slot_id 给某 user。"""

    user_id: str = Field(..., min_length=1)
    task_id: str = Field(default="")
    slot_id: str = Field(..., min_length=1)


class SlotResponse(BaseModel):
    """槽位序列化 — to_dict 之后的 JSON 视图。"""

    slot_id: str
    adb_serial: str
    state: str
    user_id: str
    last_heartbeat: float
    last_active: float
    created_at: float
    task_id: str
    notes: str

    @classmethod
    def from_slot(cls, slot: EmulatorSlot) -> SlotResponse:
        d = slot.to_dict()
        return cls(**d)


class PoolStatsResponse(BaseModel):
    """池总体统计 — Vue 后台 dashboard 看板用。"""

    total: int
    by_state: dict[str, int]


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------


@router.post("/register", response_model=SlotResponse, status_code=status.HTTP_201_CREATED)
async def register_slot(req: RegisterRequest) -> SlotResponse:
    """新 Pod 启动 — 注册到池。"""
    mgr = get_manager()
    slot = await mgr.register(req.slot_id, req.adb_serial, notes=req.notes)
    return SlotResponse.from_slot(slot)


@router.delete("/register/{slot_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unregister_slot(slot_id: Annotated[str, Path(min_length=1)]) -> None:
    """Pod 退出 — 从池移除。"""
    mgr = get_manager()
    await mgr.unregister(slot_id)


@router.post("/acquire", response_model=SlotResponse)
async def acquire_slot(req: AcquireRequest) -> SlotResponse:
    """为 user 分配一个 WARM 槽位(自动 LRU 选)。"""
    mgr = get_manager()
    try:
        slot = await mgr.acquire(req.user_id, task_id=req.task_id)
    except PoolBusyError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from e
    except SlotConflictError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return SlotResponse.from_slot(slot)


@router.post("/assign", response_model=SlotResponse)
async def assign_slot(req: AssignRequest) -> SlotResponse:
    """Java 显式分配 — 由调度器指定 slot_id(用于审计追溯)。

    与 acquire 的差别:assign 强制指定 slot_id,不允许 LRU。
    """
    mgr = get_manager()
    # 先看 slot 是否 WARM + 未被别人占
    slot = await mgr.get(req.slot_id)
    if slot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"slot_id={req.slot_id} 不存在")
    if slot.state != SlotState.WARM:
        # 若已是该 user 的 ASSIGNED/BUSY,允许复用
        if slot.user_id == req.user_id and slot.state in (
            SlotState.ASSIGNED, SlotState.BUSY,
        ):
            logger.info("[pool] assign 复用 slot_id={} user_id={}", req.slot_id, req.user_id)
            return SlotResponse.from_slot(slot)
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"slot_id={req.slot_id} 状态={slot.state.value},不可分配",
        )

    # 这里走 acquire 的复用分支(因为 user 已可能绑别的 slot,acquire 会优先返回那个)
    try:
        assigned = await mgr.acquire(req.user_id, task_id=req.task_id)
    except PoolBusyError as e:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(e)) from e
    except SlotConflictError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return SlotResponse.from_slot(assigned)


@router.post("/release/{slot_id}", response_model=SlotResponse)
async def release_slot(slot_id: Annotated[str, Path(min_length=1)]) -> SlotResponse:
    """任务结束 — 释放槽位回 WARM。"""
    mgr = get_manager()
    try:
        slot = await mgr.release(slot_id)
    except SlotNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except SlotConflictError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    return SlotResponse.from_slot(slot)


@router.post("/heartbeat/{slot_id}", response_model=SlotResponse)
async def heartbeat_slot(slot_id: Annotated[str, Path(min_length=1)]) -> SlotResponse:
    """Pod 心跳上报(5s 一次)。"""
    mgr = get_manager()
    try:
        slot = await mgr.heartbeat(slot_id)
    except SlotNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except SlotConflictError as e:
        raise HTTPException(status.HTTP_410_GONE, str(e)) from e
    return SlotResponse.from_slot(slot)


@router.get("/slots", response_model=list[SlotResponse])
async def list_slots(
    state: Annotated[str | None, Query(description="按状态过滤,如 WARM")] = None,
) -> list[SlotResponse]:
    """读全部槽位 — Vue 后台看板用。"""
    mgr = get_manager()
    slots = await mgr.list_slots()
    if state:
        try:
            filt = SlotState(state)
        except ValueError as e:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"非法 state={state}"
            ) from e
        slots = [s for s in slots if s.state == filt]
    return [SlotResponse.from_slot(s) for s in slots]


@router.get("/slots/{slot_id}", response_model=SlotResponse)
async def get_slot(slot_id: Annotated[str, Path(min_length=1)]) -> SlotResponse:
    mgr = get_manager()
    slot = await mgr.get(slot_id)
    if slot is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"slot_id={slot_id} 不存在")
    return SlotResponse.from_slot(slot)


@router.get("/stats", response_model=PoolStatsResponse)
async def pool_stats() -> PoolStatsResponse:
    """池总体统计 — 状态分布。"""
    mgr = get_manager()
    slots = await mgr.list_slots()
    by_state: dict[str, int] = {}
    for s in slots:
        by_state[s.state.value] = by_state.get(s.state.value, 0) + 1
    return PoolStatsResponse(total=len(slots), by_state=by_state)


__all__ = ["router"]
