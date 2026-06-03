"""异常自愈系统(按 ADR 0004 §3)。

子模块:
- anomaly_detector: 5 层异常检测(phash/Toast/UI XML/验证码/UI 改版)
- ocr:              PaddleOCR 进程内单例 + Toast 裁剪
- diff:             imagehash.phash + 汉明距离
- recovery_router:  AnomalyReport -> ActionPlan 自愈路由

对外暴露:
- AnomalyDetector: 异常检测入口(组合 5 层)
- AnomalyReport:   检测报告(severity/category/suggested_action)
- OCREngine / get_ocr: OCR 单例(供测试/复用)
- ActionPlan / route_anomaly: 异常 -> 自愈动作
- diff 模块全部公开函数(phash/汉明距离/与已知页面比)
"""

from meal_agent.observer.anomaly_detector import AnomalyDetector, AnomalyReport
from meal_agent.observer.diff import (
    HASH_CHANGE,
    HASH_REDESIGN,
    HASH_STILL,
    HASH_TINY,
    are_similar,
    compute_phash,
    decode_phash_from_str,
    diff_with_known,
    encode_phash_to_str,
    hamming,
    hamming_distance,
)
from meal_agent.observer.ocr import OCREngine, get_ocr
from meal_agent.observer.recovery_router import (
    MAX_RETRY_BEFORE_HANDOFF,
    ActionKind,
    ActionPlan,
    route_anomaly,
)

__all__ = [
    "ActionKind",
    "ActionPlan",
    "AnomalyDetector",
    "AnomalyReport",
    "HASH_CHANGE",
    "HASH_REDESIGN",
    "HASH_STILL",
    "HASH_TINY",
    "MAX_RETRY_BEFORE_HANDOFF",
    "OCREngine",
    "are_similar",
    "compute_phash",
    "decode_phash_from_str",
    "diff_with_known",
    "encode_phash_to_str",
    "get_ocr",
    "hamming",
    "hamming_distance",
    "route_anomaly",
]
