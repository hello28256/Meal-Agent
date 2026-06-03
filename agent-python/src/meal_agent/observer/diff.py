"""截图感知哈希 diff（按 ADR 0004 §3 Layer 1 + Layer 5）。

设计:
- imagehash.phash: 64-bit 感知哈希,对缩放/亮度/小改动鲁棒。
- 汉明距离 < 阈值 → 视为"无变化"或"小变化"。
- 四级阈值(0/3/12/18)对应"完全静止 / 微动 / 明显变化 / 改版"。

按 ADR 0004 §3:
- 阈值 0:  屏幕完全静止(可疑 — 美团不会静止这么久,可能 ANR/卡死)
- 阈值 3:  微弱变化(背景呼吸/动画,可忽略)
- 阈值 12: 明显变化(普通页面跳转/弹窗出现)
- 阈值 18: 大改版(整页布局差异,触发 UI 改版检测)
"""

from __future__ import annotations

import imagehash
from PIL import Image

# 阈值常量(按 ADR 0004 §3 拍板,不要轻易改)
HASH_STILL = 0       # 屏幕完全静止
HASH_TINY = 3        # 微动(动画/呼吸)
HASH_CHANGE = 12     # 明显变化(弹窗/跳转)
HASH_REDESIGN = 18   # 大改版(布局差异)

# 默认 phash 哈希位数(64-bit 是 imagehash 库默认值,平衡精度与速度)
_PHASH_BITS = 8


def compute_phash(image: Image.Image) -> imagehash.ImageHash:
    """计算单张图的 phash(64-bit)。"""
    return imagehash.phash(image, hash_size=_PHASH_BITS)


def hamming_distance(hash_a: imagehash.ImageHash, hash_b: imagehash.ImageHash) -> int:
    """两个 phash 之间的汉明距离(0-64)。"""
    return int(hash_a - hash_b)


def are_similar(
    image_a: Image.Image,
    image_b: Image.Image,
    threshold: int = HASH_CHANGE,
) -> bool:
    """两张图是否"相似"(汉明距离 < threshold)。

    Args:
        image_a: 前一帧。
        image_b: 当前帧。
        threshold: 汉明距离阈值,默认 HASH_CHANGE(12)。
                   调小更严格(只有几乎一样的才算相似),调大更宽松。
    """
    return hamming(compute_phash(image_a), compute_phash(image_b)) < threshold


def hamming(
    hash_a: imagehash.ImageHash,
    hash_b: imagehash.ImageHash,
) -> int:
    """兼容 imagehash 库 `-` 运算符的别名,语义更清晰。"""
    return hash_a - hash_b


def diff_with_known(
    current: Image.Image,
    known_phantoms: dict[str, imagehash.ImageHash],
    threshold: int = HASH_REDESIGN,
) -> str | None:
    """与已知页面 phash 库对比,识别是否 UI 改版。

    Args:
        current: 当前截图。
        known_phantoms: 已知页面名 → 已知 phash,例如
                        {"merchant_list": <hash>, "cart": <hash>, ...}
        threshold: 改版阈值,默认 HASH_REDESIGN(18)。

    Returns:
        命中: 已知页面名(汉明距离 < threshold)。
        改版: 没有任何已知页面相似,但历史有记录 → 返回 "__redesign__" 触发 VLM 兜底。
        空库: 返回 None(冷启动场景,不报改版)。
    """
    if not known_phantoms:
        return None
    current_hash = compute_phash(current)
    for name, known_hash in known_phantoms.items():
        if (current_hash - known_hash) < threshold:
            return name
    return "__redesign__"


def encode_phash_to_str(h: imagehash.ImageHash) -> str:
    """phash → 16 字符 hex(便于 Redis/JSON 持久化)。"""
    return str(h)


def decode_phash_from_str(s: str) -> imagehash.ImageHash:
    """hex 字符串 → phash。"""
    return imagehash.hex_to_hash(s)


__all__ = [
    "HASH_CHANGE",
    "HASH_REDESIGN",
    "HASH_STILL",
    "HASH_TINY",
    "are_similar",
    "compute_phash",
    "decode_phash_from_str",
    "diff_with_known",
    "encode_phash_to_str",
    "hamming",
    "hamming_distance",
]
