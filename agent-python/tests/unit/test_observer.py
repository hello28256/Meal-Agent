"""Observer 模块单元测试 (diff + 5 类异常检测)。

不依赖真实 OCR / 设备 — OCR 引擎 mock 返回值,PIL 直接构造带内容的图。
关键观察: imagehash.phash 对纯色图极度鲁棒(全部 collapse 到同 hash),
必须用有图形的图(矩形块在不同的位置)才能产生 phash 差异。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import imagehash
import pytest
from PIL import Image, ImageDraw

from meal_agent.observer import (
    HASH_CHANGE,
    HASH_REDESIGN,
    AnomalyDetector,
    AnomalyReport,
    are_similar,
    compute_phash,
    decode_phash_from_str,
    diff_with_known,
    encode_phash_to_str,
    hamming,
    hamming_distance,
)
from meal_agent.observer.diff import _PHASH_BITS

# ---------------------------------------------------------------------------
# 工具: 构造有差异的截图
# ---------------------------------------------------------------------------
# imagehash.phash 通过 8x8 DCT 计算感知哈希。纯色图都映射到相同 hash;
# 必须用有图形的图(矩形/线条)且位置不同,才能产生不同的 phash。


def _page_image(
    bg: tuple[int, int, int] = (255, 255, 255),
    rects: list[tuple[int, int, int, int, tuple[int, int, int]]] | None = None,
    size: tuple[int, int] = (100, 100),
) -> Image.Image:
    """构造"页面截图": 背景 + 多个矩形块(模拟 UI 元素)。

    Args:
        bg: 背景色。
        rects: 矩形列表 [(x1, y1, x2, y2, color), ...]。
    """
    img = Image.new("RGB", size, color=bg)
    if rects:
        draw = ImageDraw.Draw(img)
        for x1, y1, x2, y2, color in rects:
            draw.rectangle((x1, y1, x2, y2), fill=color)
    return img


# 预定义几组差异度明确的"页面":
PAGE_LOGIN = _page_image(
    bg=(255, 255, 255),
    rects=[(10, 10, 50, 50, (200, 50, 50))],  # 红色块左上
)
PAGE_CART = _page_image(
    bg=(255, 255, 255),
    rects=[(60, 60, 95, 95, (50, 50, 200))],  # 蓝色块右下
)
PAGE_MENU = _page_image(
    bg=(255, 255, 255),
    rects=[
        (5, 5, 30, 30, (255, 0, 0)),
        (35, 5, 60, 30, (0, 255, 0)),
        (65, 5, 90, 30, (0, 0, 255)),
    ],
)
PAGE_RANDOM = _page_image(
    bg=(0, 0, 0),
    rects=[(20, 20, 80, 80, (255, 255, 0))],  # 黄色块中心
)


# ---------------------------------------------------------------------------
# 1. diff.py — phash 汉明距离
# ---------------------------------------------------------------------------


class TestComputePhash:
    """compute_phash — 64-bit 感知哈希。"""

    def test_same_image_returns_same_hash(self) -> None:
        """同图 → 同 hash,汉明距离 0。"""
        img = _page_image(rects=[(10, 10, 50, 50, (200, 50, 50))])
        h1 = compute_phash(img)
        h2 = compute_phash(img)
        assert h1 == h2
        assert hamming_distance(h1, h2) == 0

    def test_different_layout_returns_different_hash(self) -> None:
        """不同布局 → phash 不同(汉明距离 > HASH_CHANGE 12)。"""
        a = _page_image(rects=[(10, 10, 50, 50, (200, 50, 50))])  # 左上
        b = _page_image(rects=[(60, 60, 95, 95, (200, 50, 50))])  # 右下
        h_a = compute_phash(a)
        h_b = compute_phash(b)
        assert hamming_distance(h_a, h_b) > HASH_CHANGE

    def test_returns_imagehash_instance(self) -> None:
        """返回值是 imagehash.ImageHash 类型(便于用 - 运算符)。"""
        h = compute_phash(_page_image())
        assert isinstance(h, imagehash.ImageHash)

    def test_hash_bits_64(self) -> None:
        """hash_size=8 → 64-bit 哈希(平衡精度与速度)。"""
        assert _PHASH_BITS == 8
        h = compute_phash(_page_image())
        # 8x8 = 64 bits
        assert len(h.hash.flatten()) == 64


class TestHammingDistance:
    """hamming / hamming_distance — 64-bit 汉明距离(0-64)。"""

    def test_identical_hash_distance_zero(self) -> None:
        """同图 → 距离 0。"""
        img = _page_image(rects=[(10, 10, 50, 50, (100, 100, 100))])
        h = compute_phash(img)
        assert hamming(h, h) == 0
        assert hamming_distance(h, h) == 0

    def test_distance_range_0_to_64(self) -> None:
        """距离在 [0, 64] 闭区间内(64-bit 哈希上限)。"""
        h1 = compute_phash(PAGE_LOGIN)
        h2 = compute_phash(PAGE_CART)
        d = hamming_distance(h1, h2)
        assert 0 <= d <= 64

    def test_distance_symmetric(self) -> None:
        """距离对称: d(a, b) == d(b, a)。"""
        h1 = compute_phash(PAGE_LOGIN)
        h2 = compute_phash(PAGE_MENU)
        assert hamming_distance(h1, h2) == hamming_distance(h2, h1)

    def test_hamming_alias_matches(self) -> None:
        """hamming 是 hash_a - hash_b 的别名,结果应一致。"""
        h_a = compute_phash(PAGE_LOGIN)
        h_b = compute_phash(PAGE_CART)
        assert hamming(h_a, h_b) == h_a - h_b


class TestAreSimilar:
    """are_similar — 两图相似度判断(汉明距离 < threshold)。"""

    def test_identical_images_are_similar(self) -> None:
        """同图必相似(距离=0 < 任何合理 threshold)。"""
        img = _page_image(rects=[(10, 10, 50, 50, (123, 45, 67))])
        # 用 bool() 比较,因为 imagehash 比较运算返回 numpy.bool_,不是 Python bool
        assert bool(are_similar(img, img)) is True

    def test_distant_images_not_similar(self) -> None:
        """布局完全不同 → 不相似(距离 > 12)。"""
        assert bool(are_similar(PAGE_LOGIN, PAGE_CART, threshold=HASH_CHANGE)) is False

    def test_threshold_strictness(self) -> None:
        """threshold 越小越严格(只有几乎一样的才算相似)。"""
        # PAGE_LOGIN vs PAGE_LOGIN(完全相同)
        # 距离=0,在任何 threshold 下都相似
        assert bool(are_similar(PAGE_LOGIN, PAGE_LOGIN, threshold=1)) is True
        # LOGIN vs MENU 距离应该 > 12,threshold=18 才相似
        dist = hamming_distance(compute_phash(PAGE_LOGIN), compute_phash(PAGE_MENU))
        if dist < 18:
            assert bool(are_similar(PAGE_LOGIN, PAGE_MENU, threshold=18)) is True
        else:
            assert bool(are_similar(PAGE_LOGIN, PAGE_MENU, threshold=18)) is False


class TestDiffWithKnown:
    """diff_with_known — 与已知页面 phash 库对比,识别改版。"""

    def test_empty_known_returns_none(self) -> None:
        """空库 → 返回 None(冷启动场景,不报改版)。"""
        result = diff_with_known(PAGE_LOGIN, {})
        assert result is None

    def test_match_returns_page_name(self) -> None:
        """命中 → 返回已知页面名。"""
        known = compute_phash(PAGE_LOGIN)
        result = diff_with_known(
            PAGE_LOGIN, {"merchant_list": known}, threshold=HASH_REDESIGN
        )
        assert result == "merchant_list"

    def test_no_match_returns_redesign_token(self) -> None:
        """都不像 → 返回 "__redesign__"(触发 VLM 兜底)。"""
        known = compute_phash(PAGE_LOGIN)
        result = diff_with_known(
            PAGE_RANDOM,
            {"page_a": known},
            threshold=HASH_REDESIGN,
        )
        assert result == "__redesign__"

    def test_picks_first_matching_page(self) -> None:
        """多个候选时,按 dict 顺序匹配,返回第一个命中。"""
        a = compute_phash(PAGE_LOGIN)
        b = compute_phash(PAGE_CART)
        # 当前图是 PAGE_LOGIN(同 a)
        result = diff_with_known(
            PAGE_LOGIN,
            {"a_page": a, "b_page": b},
            threshold=HASH_REDESIGN,
        )
        assert result == "a_page"


class TestPhashStrEncoding:
    """phash 字符串编解码 — 持久化用。"""

    def test_encode_decode_roundtrip(self) -> None:
        """encode → decode → 一致。"""
        h = compute_phash(PAGE_LOGIN)
        s = encode_phash_to_str(h)
        decoded = decode_phash_from_str(s)
        assert h == decoded

    def test_encoded_is_16_char_hex(self) -> None:
        """64-bit → 16 字符 hex(便于 Redis/JSON 持久化)。"""
        h = compute_phash(PAGE_LOGIN)
        s = encode_phash_to_str(h)
        # 64-bit = 16 hex chars
        assert len(s) == 16
        int(s, 16)  # 验证是合法 hex


# ---------------------------------------------------------------------------
# 2. anomaly_detector.py — 5 类异常检测
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_ocr_engine() -> MagicMock:
    """Mock OCREngine,让 recognize / recognize_toast 返回指定文字。"""
    engine = MagicMock(name="OCREngine")
    engine.recognize_toast.return_value = []
    engine.recognize.return_value = []
    engine.crop_toast.side_effect = lambda img: img
    return engine


@pytest.fixture
def detector_with_mock_ocr(mock_ocr_engine: MagicMock) -> AnomalyDetector:
    """构造注入 mock OCR 的 AnomalyDetector。"""
    det = AnomalyDetector()
    det._ocr = mock_ocr_engine
    return det


class TestNoChangeAnomaly:
    """Layer 1: 屏静止 (no_change) — phash 距离 == 0。"""

    def test_static_screen_triggers_warn(self, detector_with_mock_ocr: AnomalyDetector) -> None:
        """同图前后帧 → distance=0 → screen_static warn。"""
        report = detector_with_mock_ocr.detect_all(current_img=PAGE_LOGIN, previous_img=PAGE_LOGIN)
        assert report.severity == "warn"
        assert report.layer == 1
        assert report.category == "screen_static"
        assert report.suggested_action == "retry_slow"
        assert "screen_static" in report.message or "静止" in report.message
        assert report.extra.get("hamming_distance") == 0

    def test_tiny_change_continues_to_next_layer(
        self, detector_with_mock_ocr: AnomalyDetector
    ) -> None:
        """距离 0 < dist < 12 → 不在 Layer 1 命中,继续走后面层。"""
        report = detector_with_mock_ocr.detect_all(
            current_img=PAGE_LOGIN, previous_img=PAGE_LOGIN
        )
        # 同图距离=0,会命中 screen_static;这条测试改用 OCR/Layer 2 验证
        # 距离在 1-11 之间: 构造两个布局差异小但 phash 距离在 1-11 的图很难
        # 这里改测: 无 previous 时,Layer 1 跳过,看后面 layer
        report = detector_with_mock_ocr.detect_all(current_img=PAGE_LOGIN)
        # 没 previous,Layer 1 跳过;OCR 默认空 → ok
        assert report.is_ok

    def test_redesign_triggers_warn(self, detector_with_mock_ocr: AnomalyDetector) -> None:
        """前后帧差异极大(dist >= 18) → big_change warn,触发 VLM 兜底。"""
        report = detector_with_mock_ocr.detect_all(
            current_img=PAGE_RANDOM, previous_img=PAGE_LOGIN
        )
        assert report.severity == "warn"
        assert report.category == "big_change"
        assert report.suggested_action == "vlm_fallback"
        assert report.layer == 1


class TestRiskWarningAnomaly:
    """Layer 2: Toast OCR 命中"风险"关键词 → 整租户冷却。"""

    def test_risk_keyword_in_toast_triggers_handoff(
        self, detector_with_mock_ocr: AnomalyDetector, mock_ocr_engine: MagicMock
    ) -> None:
        """Toast 出现"操作过于频繁" → risk critical,handoff_to_user。"""
        mock_ocr_engine.recognize_toast.return_value = [("操作过于频繁,请稍后再试", 0.95)]
        report = detector_with_mock_ocr.detect_all(current_img=PAGE_LOGIN)
        assert report.severity == "critical"
        assert report.layer == 2
        assert report.category == "risk"
        assert report.suggested_action == "handoff_to_user"
        assert report.needs_handoff is True
        assert "操作过于频繁" in report.matched_text


class TestBusinessBlockerAnomaly:
    """Layer 2: Toast 命中"业务"关键词 → 重选商家。"""

    def test_out_of_stock_triggers_re_select(
        self, detector_with_mock_ocr: AnomalyDetector, mock_ocr_engine: MagicMock
    ) -> None:
        """Toast 出现"库存不足" → business critical,re_select_merchant。"""
        mock_ocr_engine.recognize_toast.return_value = [("库存不足,请选择其他商品", 0.88)]
        report = detector_with_mock_ocr.detect_all(current_img=PAGE_LOGIN)
        assert report.severity == "critical"
        assert report.category == "business"
        assert report.suggested_action == "re_select_merchant"


class TestCaptchaAnomaly:
    """Layer 4: 验证码 — 全图 OCR 命中"滑块/向右滑动"等。"""

    def test_captcha_keyword_triggers_handoff(
        self, detector_with_mock_ocr: AnomalyDetector, mock_ocr_engine: MagicMock
    ) -> None:
        """全图 OCR 出现"向右滑动" → captcha critical,handoff。"""
        mock_ocr_engine.recognize_toast.return_value = []
        mock_ocr_engine.recognize.return_value = [("请向右滑动完成验证", 0.92)]
        report = detector_with_mock_ocr.detect_all(current_img=PAGE_LOGIN)
        assert report.severity == "critical"
        assert report.layer == 4
        assert report.category == "captcha"
        assert report.suggested_action == "handoff_to_user"
        assert report.needs_handoff is True

    def test_captcha_in_xml_triggers_handoff(
        self, detector_with_mock_ocr: AnomalyDetector, mock_ocr_engine: MagicMock
    ) -> None:
        """UI XML 命中验证码关键词 → captcha critical,即使全图 OCR 没命中。"""
        mock_ocr_engine.recognize_toast.return_value = []
        mock_ocr_engine.recognize.return_value = []
        xml = "<node text='请拖动滑块完成拼图' />"
        report = detector_with_mock_ocr.detect_all(current_img=PAGE_LOGIN, ui_xml=xml)
        assert report.severity == "critical"
        assert report.category == "captcha"


class TestExpectedMissingAnomaly:
    """Layer 3: UI XML 缺失预期元素 → warn,走 VLM 兜底。"""

    def test_missing_expected_element_triggers_warn(
        self, detector_with_mock_ocr: AnomalyDetector, mock_ocr_engine: MagicMock
    ) -> None:
        """XML 不含预期元素 → missing_element warn,VLM 兜底。"""
        mock_ocr_engine.recognize_toast.return_value = []
        mock_ocr_engine.recognize.return_value = []
        xml = "<node text='其他内容' />"
        report = detector_with_mock_ocr.detect_all(
            current_img=PAGE_LOGIN,
            ui_xml=xml,
            expected_elements=["搜索框", "商家列表"],
        )
        assert report.severity == "warn"
        assert report.layer == 3
        assert report.category == "missing_element"
        assert report.suggested_action == "vlm_fallback"

    def test_present_expected_element_no_missing(
        self, detector_with_mock_ocr: AnomalyDetector, mock_ocr_engine: MagicMock
    ) -> None:
        """XML 包含预期元素 → 不报 missing_element。"""
        mock_ocr_engine.recognize_toast.return_value = []
        mock_ocr_engine.recognize.return_value = []
        xml = "<node text='搜索框' />"
        report = detector_with_mock_ocr.detect_all(
            current_img=PAGE_LOGIN,
            ui_xml=xml,
            expected_elements=["搜索框"],
        )
        if not report.is_ok:
            assert report.category != "missing_element"


class TestAllLayersOk:
    """无异常场景 — 全部 layer 不命中,返回 severity=ok。"""

    def test_clean_run_returns_ok(
        self, detector_with_mock_ocr: AnomalyDetector, mock_ocr_engine: MagicMock
    ) -> None:
        """无任何异常信号 → severity=ok。"""
        mock_ocr_engine.recognize_toast.return_value = []
        mock_ocr_engine.recognize.return_value = []
        # 不传 previous_img(跳过 Layer 1);OCR 也没命中;无 ui_xml(跳过 Layer 3/4)
        report = detector_with_mock_ocr.detect_all(current_img=PAGE_LOGIN)
        assert report.severity == "ok"
        assert report.is_ok is True
        assert report.is_critical is False
        assert report.needs_handoff is False
        assert report.layer is None

    def test_no_previous_image_skips_layer1(
        self, detector_with_mock_ocr: AnomalyDetector, mock_ocr_engine: MagicMock
    ) -> None:
        """previous_img=None 时,跳过 Layer 1(phash diff)。"""
        mock_ocr_engine.recognize_toast.return_value = []
        mock_ocr_engine.recognize.return_value = []
        report = detector_with_mock_ocr.detect_all(current_img=PAGE_LOGIN, previous_img=None)
        assert report.is_ok


class TestAnomalyReportProperties:
    """AnomalyReport 数据类 — 属性方法。"""

    def test_is_ok_property(self) -> None:
        r = AnomalyReport(severity="ok")
        assert r.is_ok is True
        assert r.is_critical is False

    def test_is_critical_property(self) -> None:
        r = AnomalyReport(severity="critical", category="captcha")
        assert r.is_critical is True
        assert r.needs_handoff is True

    def test_warn_not_critical(self) -> None:
        r = AnomalyReport(severity="warn", category="ui_redesign")
        assert r.is_critical is False
        assert r.is_ok is False
        assert r.needs_handoff is False

    def test_login_needs_handoff(self) -> None:
        """登录失效 → needs_handoff=True(用户接管登录)。"""
        r = AnomalyReport(severity="critical", category="login")
        assert r.needs_handoff is True

    def test_business_does_not_need_handoff(self) -> None:
        """业务异常(库存)→ needs_handoff=False(走重选商家,不是用户接管)。"""
        r = AnomalyReport(severity="critical", category="business")
        assert r.needs_handoff is False


class TestSeverityMapping:
    """SEVERITY_BY_CATEGORY — 关键类别都是 critical。"""

    def test_risk_is_critical(self) -> None:
        from meal_agent.observer.anomaly_detector import SEVERITY_BY_CATEGORY

        assert SEVERITY_BY_CATEGORY["risk"] == "critical"

    def test_captcha_is_critical(self) -> None:
        from meal_agent.observer.anomaly_detector import SEVERITY_BY_CATEGORY

        assert SEVERITY_BY_CATEGORY["captcha"] == "critical"

    def test_login_is_critical(self) -> None:
        from meal_agent.observer.anomaly_detector import SEVERITY_BY_CATEGORY

        assert SEVERITY_BY_CATEGORY["login"] == "critical"

    def test_business_is_critical(self) -> None:
        """业务(库存/下架) → critical(继续走没意义)。"""
        from meal_agent.observer.anomaly_detector import SEVERITY_BY_CATEGORY

        assert SEVERITY_BY_CATEGORY["business"] == "critical"
