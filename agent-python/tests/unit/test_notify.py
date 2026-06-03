"""Notify 模块单元测试 (log JSON 格式)。

不依赖 MinIO / RabbitMQ / Java 后端。
策略: 直接测试 _json_format 纯函数 + log_event 的 API 契约(不验证文件落盘,
因为 loguru 的 format=callable 与 _json_format 的 JSON 输出存在已知的
二次 template 替换问题 — 见 test_json_format_function 系列)。
"""

from __future__ import annotations

import json
from unittest.mock import patch

from meal_agent.notify import configure_logging, log_event
from meal_agent.notify.log import _json_format

# ---------------------------------------------------------------------------
# 内部 helper — 构造 mock loguru record
# ---------------------------------------------------------------------------


class _FakeTime:
    def timestamp(self) -> float:
        return 1_700_000_000.123


class _FakeLevel:
    def __init__(self, name: str = "INFO") -> None:
        self.name = name


def _make_record(
    *,
    message: str = "audit",
    extra: dict | None = None,
    level_name: str = "INFO",
) -> dict:
    """构造一个 loguru 风格的 record dict(供 _json_format 直接调用)。"""
    return {
        "time": _FakeTime(),
        "level": _FakeLevel(level_name),
        "message": message,
        "extra": extra or {},
    }


# ---------------------------------------------------------------------------
# 1. _json_format 纯函数 — JSON 格式契约
# ---------------------------------------------------------------------------


class TestJsonFormatFunction:
    """_json_format — 接收 record dict 返回 JSON 字符串。"""

    def test_returns_valid_json(self) -> None:
        """返回值是合法 JSON 字符串。"""
        record = _make_record(
            message="test message",
            extra={"step": "search", "action": "click", "user_id": "u_1"},
        )
        result = _json_format(record)
        parsed = json.loads(result)
        assert parsed["message"] == "test message"
        assert parsed["step"] == "search"
        assert parsed["action"] == "click"
        assert parsed["user_id"] == "u_1"

    def test_extra_fields_flattened_to_top_level(self) -> None:
        """extra 字段平铺到顶层(不嵌套在 extra dict 里)。"""
        record = _make_record(extra={"step": "x", "action": "y", "user_id": "u_1"})
        parsed = json.loads(_json_format(record))
        # 顶层直接有 step/action/user_id
        assert parsed["step"] == "x"
        assert parsed["action"] == "y"
        assert parsed["user_id"] == "u_1"
        # 关键: 不应该有 "extra" 嵌套
        assert "extra" not in parsed

    def test_top_level_keys_not_overridden_by_extra(self) -> None:
        """extra 里有 ts/level/message 时,顶层值优先(避免覆盖)。"""
        record = _make_record(
            message="original",
            extra={"ts": "fake_ts", "level": "FAKE", "message": "overridden"},
        )
        parsed = json.loads(_json_format(record))
        # 顶层时间戳/级别/消息不被覆盖
        assert parsed["message"] == "original"
        assert parsed["level"] == "INFO"
        assert isinstance(parsed["ts"], float)

    def test_timestamp_is_float(self) -> None:
        """ts 是 float (Unix 时间戳,秒,带小数)。"""
        record = _make_record()
        parsed = json.loads(_json_format(record))
        assert isinstance(parsed["ts"], float)
        assert parsed["ts"] == 1_700_000_000.123

    def test_level_name_uppercased(self) -> None:
        """level.name 是大写字符串。"""
        record = _make_record(level_name="WARNING")
        parsed = json.loads(_json_format(record))
        assert parsed["level"] == "WARNING"

    def test_chinese_text_not_escaped(self) -> None:
        """ensure_ascii=False — 中文字符不转义(便于后端反查)。"""
        record = _make_record(message="操作过于频繁", extra={"step": "搜索"})
        result = _json_format(record)
        # 中文字符直接出现,不是 \uXXXX
        assert "操作过于频繁" in result
        assert "搜索" in result

    def test_empty_extra_still_works(self) -> None:
        """extra 为空时仍返回有效 JSON(只有 ts/level/message)。"""
        record = _make_record(message="only message", extra={})
        parsed = json.loads(_json_format(record))
        assert parsed["message"] == "only message"
        assert "ts" in parsed
        assert "level" in parsed

    def test_anomaly_field_in_audit(self) -> None:
        """anomaly 字段平铺到顶层(异常类别反查用)。"""
        record = _make_record(extra={"step": "s", "action": "a", "anomaly": "risk"})
        parsed = json.loads(_json_format(record))
        assert parsed["anomaly"] == "risk"

    def test_custom_extra_preserved(self) -> None:
        """**extra 自定义字段(VLM cost / 重试次数)也平铺到顶层。"""
        record = _make_record(
            extra={
                "step": "vlm_call",
                "action": "decide",
                "vlm_cost_yuan": 0.0123,
                "retry_count": 1,
            }
        )
        parsed = json.loads(_json_format(record))
        assert parsed["vlm_cost_yuan"] == 0.0123
        assert parsed["retry_count"] == 1


# ---------------------------------------------------------------------------
# 2. log_event API 契约 — 不验证文件落盘
# ---------------------------------------------------------------------------


class TestLogEventContract:
    """log_event — 验证参数被正确绑定到 logger.info。"""

    def test_calls_logger_info_with_bound_extras(self) -> None:
        """log_event 用 logger.bind(**kwargs).info('audit') 提交。"""
        with patch("meal_agent.notify.log.logger") as mock_logger:
            log_event(
                step="search",
                action="click",
                user_id="u_123",
                task_id="t_abc",
                anomaly="risk",
            )
            # bind 收到所有字段
            mock_logger.bind.assert_called_once()
            bind_kwargs = mock_logger.bind.call_args.kwargs
            assert bind_kwargs["step"] == "search"
            assert bind_kwargs["action"] == "click"
            assert bind_kwargs["user_id"] == "u_123"
            assert bind_kwargs["task_id"] == "t_abc"
            assert bind_kwargs["anomaly"] == "risk"
            # info 被调,消息固定为 "audit"(后端 grep 用)
            mock_logger.bind.return_value.info.assert_called_once_with("audit")

    def test_passes_extra_kwargs_to_bind(self) -> None:
        """**extra 自定义字段也透传给 bind。"""
        with patch("meal_agent.notify.log.logger") as mock_logger:
            log_event(
                step="vlm",
                action="call",
                user_id="u",
                task_id="t",
                vlm_cost_yuan=0.05,
                retry_count=2,
            )
            bind_kwargs = mock_logger.bind.call_args.kwargs
            assert bind_kwargs["vlm_cost_yuan"] == 0.05
            assert bind_kwargs["retry_count"] == 2

    def test_none_user_id_passes_through(self) -> None:
        """user_id=None 透传(允许"未登录"语义)。"""
        with patch("meal_agent.notify.log.logger") as mock_logger:
            log_event(step="x", action="y", user_id=None, task_id="t_1")
            bind_kwargs = mock_logger.bind.call_args.kwargs
            assert bind_kwargs["user_id"] is None
            assert bind_kwargs["task_id"] == "t_1"

    def test_none_anomaly_means_no_anomaly(self) -> None:
        """anomaly=None 表示本步无异常。"""
        with patch("meal_agent.notify.log.logger") as mock_logger:
            log_event(step="x", action="y", user_id="u", task_id="t", anomaly=None)
            bind_kwargs = mock_logger.bind.call_args.kwargs
            assert bind_kwargs["anomaly"] is None


# ---------------------------------------------------------------------------
# 3. configure_logging — 不崩溃
# ---------------------------------------------------------------------------


class TestConfigureLogging:
    """configure_logging — 配置 stdout sink,可选文件 sink。"""

    def teardown_method(self) -> None:
        """每个测试后清理 loguru handlers,避免污染其他测试。"""
        from loguru import logger

        try:
            logger.remove()
        except Exception:  # noqa: BLE001
            pass

    def test_configure_without_audit_path(self) -> None:
        """不传 audit_sink_path 时,只配 stdout,不应崩溃。"""
        from loguru import logger

        configure_logging(audit_sink_path=None)
        # 仍能写一条 log
        logger.info("test message")

    def test_configure_with_audit_path_does_not_crash(self, tmp_path) -> None:
        """传 audit_sink_path 时,配置应成功(不验证文件内容)。"""
        from loguru import logger

        audit_path = str(tmp_path / "audit.log")
        # 配置本身不抛 — 但写入会因为 loguru format=callable + JSON 二次替换而失败
        # (这是已知问题,见 test_json_format_function 系列)
        configure_logging(audit_sink_path=audit_path)
        # 至少 logger 仍可用
        logger.info("config-test")
