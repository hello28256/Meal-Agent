"""5 层异常检测器（按 ADR 0004 §3 异常自愈方案）。

检测顺序(任何一层命中即停,避免串级误判):
1. 前后帧 phash 汉明距离(0/3/12/18 四级阈值)
2. Toast OCR(裁底部 25%,关键词正则)
3. UI XML 预期元素匹配
4. 验证码/登录态检测(关键词 + Dialog)
5. UI 改版检测(与已知 phash 对比,差距 > 18 触发 VLM 兜底)

为什么"命中即停"?
- 验证码弹窗也会触发"前后帧变化大",不需要继续往下走。
- 登录失效也会触发 UI 改版,直接报"登录失效"语义更准。
- 多层同时命中会污染日志,定位困难。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from loguru import logger
from PIL import Image

from meal_agent.observer.diff import (
    HASH_REDESIGN,
    HASH_STILL,
    compute_phash,
    diff_with_known,
    hamming_distance,
)
from meal_agent.observer.ocr import get_ocr

if TYPE_CHECKING:
    import imagehash

    from meal_agent.device.session import DeviceSession


# ---------------------------------------------------------------------------
# 关键词正则(硬编码,业务方不可注入 — 注入会绕过风控)
# ---------------------------------------------------------------------------

# 风险: 美团风控弹窗关键词 — 命中走"整租户冷却"
_RISK_PATTERN = re.compile(r"频繁|风险|异常|限制|稍后再试|风控|已封")
# 业务: 库存/配送/网络问题 — 命中走"重选商家"
_BUSINESS_PATTERN = re.compile(r"库存不足|已下架|不在配送|网络异常|已售罄")
# 验证码: 滑块/拼图/旋转 — 命中走"用户接管"
_CAPTCHA_PATTERN = re.compile(r"滑块|向右滑动|拖动|拼图|旋转")
# 登录: 手机号/验证码/过期 — 命中走"用户接管"
_LOGIN_PATTERN = re.compile(r"请输入手机号|请输入验证码|登录已过期|重新登录")

# 类别 → 正则
_PATTERNS: dict[str, re.Pattern[str]] = {
    "risk": _RISK_PATTERN,
    "business": _BUSINESS_PATTERN,
    "captcha": _CAPTCHA_PATTERN,
    "login": _LOGIN_PATTERN,
}

# 严重度映射
# - captcha / login / risk → critical(必须切流程)
# - business → critical(库存/下架继续走没意义,直接重选商家)
SEVERITY_BY_CATEGORY: dict[str, Literal["warn", "critical"]] = {
    "risk": "critical",
    "business": "critical",
    "captcha": "critical",
    "login": "critical",
}


# ---------------------------------------------------------------------------
# 数据类
# ---------------------------------------------------------------------------


Severity = Literal["ok", "warn", "critical"]


@dataclass(slots=True)
class AnomalyReport:
    """异常检测报告 — observer 的输出契约。

    Attributes:
        severity: ok / warn / critical。critical 走"自愈或用户接管",warn 走"观察"。
        layer: 命中层级(1-5),None 表示未命中任何层(severity=ok)。
        category: 命中类别(risk/business/captcha/login/ui_change/static/...)。
        message: 人类可读的描述(供日志/上报用)。
        matched_text: OCR 命中的原始文本(供 debug)。
        suggested_action: 建议的自愈动作(recovery_router 会再翻译成具体执行)。
        detected_at: 检测时间戳(秒)。
        extra: 额外上下文(hash 距离、Dialog 标题等)。
    """

    severity: Severity = "ok"
    layer: int | None = None
    category: str = ""
    message: str = ""
    matched_text: str = ""
    suggested_action: str = "continue"
    detected_at: float = field(default_factory=time.time)
    extra: dict = field(default_factory=dict)

    @property
    def is_ok(self) -> bool:
        return self.severity == "ok"

    @property
    def is_critical(self) -> bool:
        return self.severity == "critical"

    @property
    def needs_handoff(self) -> bool:
        """是否需要走"用户接管"路径(验证码/登录/风控)。"""
        return self.category in {"captcha", "login", "risk"}


# ---------------------------------------------------------------------------
# 5 层检测器
# ---------------------------------------------------------------------------


class AnomalyDetector:
    """5 层异常检测器。

    Usage:
        det = AnomalyDetector(session)
        report = det.detect_all(
            current_img=screenshot,
            previous_img=prev_screenshot,
            ui_xml=session.dump_hierarchy(),
            expected_elements=["搜索框", "商家列表"],
        )
        if not report.is_ok:
            action = route_anomaly(report)  # → recovery_router
    """

    def __init__(self, session: DeviceSession | None = None) -> None:
        self._session = session
        self._ocr = get_ocr()

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def detect_all(
        self,
        *,
        current_img: Image.Image,
        previous_img: Image.Image | None = None,
        ui_xml: str | None = None,
        expected_elements: list[str] | None = None,
        known_page_hashes: dict[str, imagehash.ImageHash] | None = None,
    ) -> AnomalyReport:
        """按 1→5 层顺序检测,命中即停。"""
        # Layer 1: phash 前后帧
        if previous_img is not None:
            r = self._check_phash_diff(current_img, previous_img)
            if r is not None:
                return r

        # Layer 2: Toast OCR
        r = self._check_toast(current_img)
        if r is not None:
            return r

        # Layer 3: UI XML 预期元素
        if ui_xml and expected_elements:
            r = self._check_expected_elements(ui_xml, expected_elements)
            if r is not None:
                return r

        # Layer 4: 验证码/登录态(关键词 + Dialog)
        # 这一层同时扫 Toast 文本 + 全图 OCR,避免 Toast 区域错过登录弹窗。
        r = self._check_captcha_or_login(current_img, ui_xml)
        if r is not None:
            return r

        # Layer 5: UI 改版检测
        if known_page_hashes:
            r = self._check_ui_redesign(current_img, known_page_hashes)
            if r is not None:
                return r

        return AnomalyReport(severity="ok")

    # ------------------------------------------------------------------
    # Layer 1: phash diff
    # ------------------------------------------------------------------

    def _check_phash_diff(
        self,
        current: Image.Image,
        previous: Image.Image,
    ) -> AnomalyReport | None:
        """前后帧 phash 距离 — 0=完全静止(可疑),18+=改版(可疑)。"""
        try:
            h_curr = compute_phash(current)
            h_prev = compute_phash(previous)
        except Exception as e:  # noqa: BLE001 - phash 失败不能阻断
            logger.debug("[observer] phash 计算失败: {}", e)
            return None

        dist = hamming_distance(h_curr, h_prev)
        if dist <= HASH_STILL:
            return AnomalyReport(
                severity="warn",
                layer=1,
                category="screen_static",
                message=f"屏幕完全静止 {dist} 帧(可能 ANR/卡死)",
                suggested_action="retry_slow",
                extra={"hamming_distance": dist},
            )
        if dist >= HASH_REDESIGN:
            return AnomalyReport(
                severity="warn",
                layer=1,
                category="big_change",
                message=f"前后帧差异极大(汉明距离 {dist}),可能 UI 改版或异常弹窗",
                suggested_action="vlm_fallback",
                extra={"hamming_distance": dist},
            )
        return None

    # ------------------------------------------------------------------
    # Layer 2: Toast OCR
    # ------------------------------------------------------------------

    def _check_toast(self, current: Image.Image) -> AnomalyReport | None:
        """Toast 区域 OCR + 关键词正则。"""
        try:
            lines = self._ocr.recognize_toast(current)
        except Exception as e:  # noqa: BLE001 - OCR 失败不能阻断
            logger.debug("[observer] Toast OCR 失败: {}", e)
            return None

        for text, conf in lines:
            for category, pat in _PATTERNS.items():
                if pat.search(text):
                    return AnomalyReport(
                        severity=SEVERITY_BY_CATEGORY[category],
                        layer=2,
                        category=category,
                        message=f"Toast 命中 {category} 关键词: {text!r}",
                        matched_text=text,
                        suggested_action=self._suggest_for(category),
                        extra={"confidence": conf},
                    )
        return None

    # ------------------------------------------------------------------
    # Layer 3: UI XML 预期元素匹配
    # ------------------------------------------------------------------

    def _check_expected_elements(
        self,
        ui_xml: str,
        expected: list[str],
    ) -> AnomalyReport | None:
        """检查 UI XML 是否包含预期元素(text / content-desc / resource-id)。

        命中"业务关键词"也算 — 避免预期元素找不到时,继续走空流程。
        """
        if not ui_xml or not expected:
            return None

        for token in expected:
            if token and token in ui_xml:
                return None  # 至少一个命中,视为正常

        # 一个都没命中 — 但仍要扫一遍业务关键词,避免漏掉库存/下架提示
        for category, pat in _PATTERNS.items():
            if pat.search(ui_xml):
                return AnomalyReport(
                    severity=SEVERITY_BY_CATEGORY[category],
                    layer=3,
                    category=category,
                    message=f"UI XML 缺失预期元素 {expected!r},且命中 {category} 关键词",
                    suggested_action=self._suggest_for(category),
                )

        return AnomalyReport(
            severity="warn",
            layer=3,
            category="missing_element",
            message=f"UI XML 缺失预期元素: {expected!r}",
            suggested_action="vlm_fallback",
            extra={"expected": expected},
        )

    # ------------------------------------------------------------------
    # Layer 4: 验证码/登录态
    # ------------------------------------------------------------------

    def _check_captcha_or_login(
        self,
        current: Image.Image,
        ui_xml: str | None,
    ) -> AnomalyReport | None:
        """验证码/登录检测 — 双通道: 全文 OCR + XML Dialog 节点。

        为什么不用 Toast OCR 复用?
        - 登录弹窗往往是 Dialog,不一定出现在屏幕底部 25%。
        - 验证码弹窗可能整张图占屏,需要全局扫。
        """
        # 通道 1: 全文 OCR
        try:
            lines = self._ocr.recognize(current)
            full_text = " ".join(t for t, _ in lines)
        except Exception as e:  # noqa: BLE001
            logger.debug("[observer] 全图 OCR 失败: {}", e)
            full_text = ""

        for category in ("captcha", "login"):
            pat = _PATTERNS[category]
            m = pat.search(full_text)
            if m:
                return AnomalyReport(
                    severity="critical",
                    layer=4,
                    category=category,
                    message=f"全图 OCR 命中 {category} 关键词: {m.group()!r}",
                    matched_text=m.group(),
                    suggested_action="handoff_to_user",
                )

        # 通道 2: XML Dialog 节点(text/resource-id 包含关键词)
        if ui_xml:
            for category in ("captcha", "login"):
                pat = _PATTERNS[category]
                m = pat.search(ui_xml)
                if m:
                    return AnomalyReport(
                        severity="critical",
                        layer=4,
                        category=category,
                        message=f"UI XML 命中 {category} 关键词: {m.group()!r}",
                        matched_text=m.group(),
                        suggested_action="handoff_to_user",
                    )
        return None

    # ------------------------------------------------------------------
    # Layer 5: UI 改版
    # ------------------------------------------------------------------

    def _check_ui_redesign(
        self,
        current: Image.Image,
        known_page_hashes: dict[str, imagehash.ImageHash],
    ) -> AnomalyReport | None:
        """与已知页面 phash 对比 — 都不像 → 改版。"""
        try:
            matched = diff_with_known(current, known_page_hashes, threshold=HASH_REDESIGN)
        except Exception as e:  # noqa: BLE001
            logger.debug("[observer] UI 改版检测失败: {}", e)
            return None
        if matched == "__redesign__":
            return AnomalyReport(
                severity="warn",
                layer=5,
                category="ui_redesign",
                message="当前页与已知 phash 库都不相似,疑似 UI 改版",
                suggested_action="vlm_fallback",
            )
        return None

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    @staticmethod
    def _suggest_for(category: str) -> str:
        """关键词类别 → 建议动作。"""
        return {
            "risk": "handoff_to_user",      # 风控:整租户冷却 + 通知用户
            "business": "re_select_merchant",  # 库存/下架:重选商家
            "captcha": "handoff_to_user",   # 验证码:用户接管
            "login": "handoff_to_user",     # 登录失效:用户接管
        }.get(category, "continue")


__all__ = [
    "AnomalyDetector",
    "AnomalyReport",
    "SEVERITY_BY_CATEGORY",
]
