"""操作日志(JSON) + 截图存档(MinIO)。

按 ADR 0004 §6 notify:
- 操作日志:loguru + JSON 格式,含 task_id / user_id / step / action / anomaly
- 截图存档:上传 MinIO(config 里加 minio_endpoint/bucket/ak/sk)

为什么用自定义 JSON sink 而不是 ``serialize=True``?
- loguru 默认 serialize 会把 extra 嵌套在 ``record.extra`` 下,后端消费方解析麻烦。
- 自定义 sink 把 extra 字段平铺到顶层,直接 ``json.loads`` 可用。
"""

from __future__ import annotations

import io
import json
import sys
import time
from typing import Any
from urllib.parse import urlparse

from loguru import logger
from minio import Minio
from minio.error import S3Error

from meal_agent.config import settings

# ---------------------------------------------------------------------------
# JSON 审计 sink
# ---------------------------------------------------------------------------


def _json_format(record: dict) -> str:
    """loguru format 函数:把 record 序列化成扁平 JSON 字符串。

    顶层字段:
    - ts:      ISO-8601 时间戳(秒,带小数)
    - level:   日志级别(INFO/WARN/ERROR)
    - message: 原始消息
    - 其余字段来自 record.extra(由 ``log_event`` 通过 ``logger.bind(**kwargs)`` 注入)
    """
    payload: dict[str, Any] = {
        "ts": record["time"].timestamp(),
        "level": record["level"].name,
        "message": record["message"],
    }
    # 平铺 extra(后端消费方期望扁平结构,避免 record.extra 嵌套)
    for key, value in record["extra"].items():
        if key not in payload:
            payload[key] = value
    return json.dumps(payload, ensure_ascii=False)


def configure_logging(audit_sink_path: str | None = None) -> None:
    """配置 loguru:stdout(人类可读)+ 可选 JSON 审计 sink(后端消费)。

    Args:
        audit_sink_path: JSON 审计日志输出文件路径;None 表示只写 stdout。
            生产环境建议传 ``logs/audit.log``,由 loguru 自动按大小轮转。
    """
    # 移除 loguru 默认 sink(避免与 uvicorn / 业务 logger 重复输出)
    logger.remove()
    # 1) stdout:开发期人类可读
    logger.add(
        sys.stdout,
        level="INFO",
        format=(
            "<green>{time:HH:mm:ss.SSS}</green> | "
            "<level>{level: <7}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan> - "
            "<level>{message}</level>"
        ),
        enqueue=True,
    )
    # 2) JSON 审计 sink:可指定文件路径,生产用
    if audit_sink_path:
        logger.add(
            audit_sink_path,
            level="INFO",
            format=_json_format,
            enqueue=True,
            rotation="100 MB",
            retention="30 days",
            compression="gz",
        )


# ---------------------------------------------------------------------------
# 结构化事件入口
# ---------------------------------------------------------------------------


# log_event 注入的字段集合 —— 同时是后端审计/查询的"事实标准"。
# 改这里会破坏日志 schema,务必同步通知后端消费方。
_AUDIT_FIELDS = {
    "step",
    "action",
    "user_id",
    "task_id",
    "anomaly",
}


def log_event(
    *,
    step: str,
    action: str,
    user_id: str | None = None,
    task_id: str | None = None,
    anomaly: str | None = None,
    **extra: Any,
) -> None:
    """写一条结构化操作日志(走 JSON 审计 sink)。

    Args:
        step: 当前状态机步骤(launch_app / search / enter_merchant / ...)。
        action: 执行的动作(click / swipe / input / handoff / vlm_call / ...)。
        user_id: 多租户隔离的最小粒度(必填语义上,但允许 None 兜底)。
        task_id: 关联任务 ID。
        anomaly: 异常类别(若本步命中),与 ``AnomalyReport.category`` 对齐。
        **extra: 其他需要记录的字段(截图 key / VLM cost / 重试次数 / ...)。
    """
    bound = {
        "step": step,
        "action": action,
        "user_id": user_id,
        "task_id": task_id,
        "anomaly": anomaly,
    }
    bound.update(extra)
    # 用 loguru 的 bind 注入 extra,_json_format 会平铺到顶层
    logger.bind(**bound).info("audit")


# ---------------------------------------------------------------------------
# MinIO 截图存档
# ---------------------------------------------------------------------------


def _get_minio_client() -> Minio:
    """构造 MinIO 客户端(每次新建 —— MinIO 客户端内部已做连接池)。"""
    endpoint = settings.minio_endpoint
    # 去掉 scheme,MinIO SDK 期望 host[:port] 形式
    parsed = urlparse(endpoint) if "://" in endpoint else None
    if parsed is not None:
        endpoint = parsed.netloc or parsed.path
    return Minio(
        endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=parsed.scheme == "https" if parsed else False,
    )


def upload_screenshot(
    img_bytes: bytes,
    user_id: str,
    task_id: str,
    *,
    content_type: str = "image/jpeg",
    suffix: str = ".jpg",
) -> str:
    """上传截图到 MinIO,返回 object key(供后端查证 + handoff 关联)。

    object key 规则: ``<user_id>/<task_id>/<timestamp><suffix>`` —— 按 user_id
    隔离 + 时间戳避免覆盖。bucket 不存在会自动创建(开发期友好;生产应预创建)。

    Args:
        img_bytes: 截图字节流(JPEG/PNG 均可,content_type 须匹配)。
        user_id: 多租户隔离的最小粒度。
        task_id: 关联任务 ID(用于审计/反查)。
        content_type: MIME,默认 ``image/jpeg``。
        suffix: object key 后缀,默认 ``.jpg``。

    Returns:
        MinIO object key(不含 bucket 名),如 ``user_123/task_abc/1717372800.jpg``。

    Raises:
        S3Error: MinIO 调用失败(凭据错/桶不存在/网络不通)。
    """
    client = _get_minio_client()
    bucket = settings.minio_bucket_screenshots
    object_name = f"{user_id}/{task_id}/{int(time.time() * 1000)}{suffix}"

    # 开发期自动建桶(生产应预创建并设好权限,这里用 try/except 兜底)
    try:
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
    except S3Error as e:
        logger.warning("[notify] MinIO bucket check/create 失败: {}", e)
        raise

    client.put_object(
        bucket,
        object_name,
        io.BytesIO(img_bytes),
        length=len(img_bytes),
        content_type=content_type,
    )

    log_event(
        step="screenshot.upload",
        action="minio_put",
        user_id=user_id,
        task_id=task_id,
        screenshot_key=object_name,
        byte_size=len(img_bytes),
    )

    logger.info(
        "[notify] screenshot uploaded bucket={} key={} size={}B",
        bucket,
        object_name,
        len(img_bytes),
    )
    return object_name


__all__ = [
    "configure_logging",
    "log_event",
    "upload_screenshot",
]
