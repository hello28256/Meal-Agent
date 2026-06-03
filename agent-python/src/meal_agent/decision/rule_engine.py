"""规则层 — uiautomator2 探测 UI,按 text/xpath 模板匹配。

按 ADR 0004 §3:
- 规则层先试,命中即返回,避免 VLM 调用(快 50-100 倍,省 ¥)。
- 元素定位优先级(按 ADR 0004 §2): xpath > content-desc > text。
- 本层只用 uiautomator2 同步 API,不上 VLM,不阻塞等待。
"""
from __future__ import annotations

import re

from loguru import logger

from meal_agent.decision import Intent, RuleMatch
from meal_agent.device.session import DeviceSession, get_session

# uiautomator2 bounds 格式: "[x1,y1][x2,y2]"
_BOUND_PATTERN = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


def _parse_bounds(bounds_str: str) -> tuple[int, int, int, int] | None:
    """解析 uiautomator2 bounds 字符串。失败返回 ``None``(节点被遮挡/瞬时消失)。"""
    if not bounds_str:
        return None
    m = _BOUND_PATTERN.match(bounds_str)
    if not m:
        return None
    return (int(m[1]), int(m[2]), int(m[3]), int(m[4]))


def _center(bounds: tuple[int, int, int, int]) -> tuple[int, int]:
    x1, y1, x2, y2 = bounds
    return ((x1 + x2) // 2, (y1 + y2) // 2)


class RuleEngine:
    """规则层: 按 ``expected_text`` / ``expected_xpath`` 探测当前 UI。

    探测顺序: xpath(优先级高)→ text。命中即返回第一个节点的中心坐标。
    """

    def __init__(self, session: DeviceSession | None = None) -> None:
        self._session = session or get_session()

    @property
    def session(self) -> DeviceSession:
        return self._session

    def find(self, intent: Intent) -> RuleMatch | None:
        """按意图探测 UI。命中返回 ``RuleMatch``,未命中返回 ``None``。"""
        self._session.connect()
        # xpath 优先(按 ADR 0004 §2 元素定位优先级)
        for xpath in intent.expected_xpath:
            try:
                match = self._probe_xpath(xpath)
            except Exception as e:  # noqa: BLE001 - xpath 解析失败不应阻塞
                logger.debug("[RuleEngine] xpath 探测异常 {}: {}", xpath, e)
                continue
            if match is not None:
                logger.debug("[RuleEngine] xpath 命中 {} -> ({}, {})", xpath, match.x, match.y)
                return match
        for text in intent.expected_text:
            try:
                match = self._probe_text(text)
            except Exception as e:  # noqa: BLE001
                logger.debug("[RuleEngine] text 探测异常 {}: {}", text, e)
                continue
            if match is not None:
                logger.debug("[RuleEngine] text 命中 {} -> ({}, {})", text, match.x, match.y)
                return match
        return None

    # ------------------------------------------------------------------
    # 内部:具体探测
    # ------------------------------------------------------------------

    def _probe_xpath(self, xpath: str) -> RuleMatch | None:
        selector = self._session.device.xpath(xpath)
        if not selector.exists:
            return None
        elements = selector.all()
        if not elements:
            return None
        node = elements[0]
        bounds = _parse_bounds(node.attrib.get("bounds", ""))
        if bounds is None:
            return None
        cx, cy = _center(bounds)
        return RuleMatch(
            xpath=xpath,
            text=node.attrib.get("text") or None,
            x=cx,
            y=cy,
            bounds=bounds,
        )

    def _probe_text(self, text: str) -> RuleMatch | None:
        ui = self._session.device(text=text)
        if not ui.exists:
            return None
        info = ui.info
        bounds_dict = info.get("bounds") or {}
        bounds = (
            int(bounds_dict.get("left", 0)),
            int(bounds_dict.get("top", 0)),
            int(bounds_dict.get("right", 0)),
            int(bounds_dict.get("bottom", 0)),
        )
        # 退化保护: 0 尺寸多半是元素已消失
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            return None
        cx, cy = _center(bounds)
        return RuleMatch(
            xpath="",
            text=text,
            x=cx,
            y=cy,
            bounds=bounds,
        )


__all__ = ["RuleEngine"]
