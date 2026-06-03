"""错峰执行 - 防止同一时刻大量 Agent 集中触发。

按 ADR 0004 §3:同一时刻若几十个用户同时点餐,美团侧会看到
"同一秒内大量 IMEI/设备指纹的同款动作"特征,极易触发风控。
用 hash(user_id) % 300 给每个用户 0-5 分钟的稳定偏移。
"""

import hashlib

# 默认错峰窗口 0-5 分钟
DEFAULT_STAGGER_WINDOW_SEC = 300


def stagger_offset(user_id: str, window_sec: int = DEFAULT_STAGGER_WINDOW_SEC) -> float:
    """根据 user_id 哈希出 0-window_sec 之间的稳定偏移秒数。

    用 SHA-256 而非内置 hash():跨进程稳定(PYTHONHASHSEED 不会影响),
    且同一 user_id 多次调用结果一致(可重放/可调试)。
    跨 user_id 充分分散,落在 [0, window_sec) 区间内。

    Args:
        user_id: 业务侧用户标识(多租户隔离,架构红线 #3)。
        window_sec: 错峰窗口秒数,默认 300(5 分钟)。

    Returns:
        偏移秒数,float 类型便于和 asyncio.sleep 直接相乘。
    """
    if not user_id:
        raise ValueError("user_id 不能为空")
    if window_sec <= 0:
        raise ValueError("window_sec 必须为正整数")

    digest = hashlib.sha256(user_id.encode("utf-8")).digest()
    # 取前 8 字节当 uint64 减少模偏
    bucket = int.from_bytes(digest[:8], "big")
    return float(bucket % window_sec)
