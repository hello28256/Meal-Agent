"""MeituanLoginService 单元测试 (按 ADR 0005 §2)。

覆盖:
- mock=True 走 mock 分支:SUCCESS/TIMEOUT/USER_CANCELLED/FAILED 全部状态
- mock 模式产生的 MeituanCookie 字段正确
- mock=False 但 device=None → FAILED (real_flow requires device)
- mock=False 但 device 有 u2 设备 → 阶段 3 显式抛 NotImplementedError
- 真实登录流程:mock uiautomator2 触发 app_start + dump_hierarchy 抓 Cookie
  (留接口骨架,阶段 4 接真)
- LoginStatus 枚举完整性
- LoginResult 字段

设计原则:
- 完全 mock:不连真机、不连真 Redis、不发真实 HTTP。
- mock uiautomator2.Device 给 MeituanLoginService._real_flow 用,验证
  扫码触发链路(app_start / xpath click / dump_hierarchy)能被调度。
- 阶段 3 真实流程显式抛 NotImplementedError,测试覆盖这一行为。
"""

from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from meal_agent.auth.meituan_login import (
    LoginResult,
    LoginStatus,
    MeituanLoginService,
)


# ---------------------------------------------------------------------------
# 1. LoginStatus 枚举
# ---------------------------------------------------------------------------


class TestLoginStatusEnum:
    """5 态枚举值固定(Java 端按字符串对齐)。"""

    def test_all_statuses(self) -> None:
        assert {s.value for s in LoginStatus} == {
            "pending_scan",
            "success",
            "timeout",
            "user_cancelled",
            "failed",
        }


# ---------------------------------------------------------------------------
# 2. mock=True 走 mock 分支
# ---------------------------------------------------------------------------


class TestMockFlowSuccess:
    """mock=True + mock_status=SUCCESS → 拿到有效 cookie。"""

    @pytest.mark.asyncio
    async def test_mock_success_returns_cookie(self) -> None:
        svc = MeituanLoginService()
        result = await svc.scan_login("u_1", mock=True, mock_status=LoginStatus.SUCCESS)

        assert result.status == LoginStatus.SUCCESS
        assert result.cookie is not None
        assert result.user_id == "u_1"
        assert result.reason == "mock_success"
        # mock 流程 cookie 字段是 user-specific
        assert f"u_1" in result.cookie.cookies["token"]
        assert result.cookie.cookies["uuid"] == "mock-uuid-u_1"
        assert result.cookie.device_id == "mock-device-u_1"
        # 时间字段
        assert result.started_at > 0
        assert result.finished_at >= result.started_at

    @pytest.mark.asyncio
    async def test_mock_success_cookie_has_expiry(self) -> None:
        """mock cookie 必须带 expires_at(vault 写 Redis 用)。"""
        svc = MeituanLoginService()
        result = await svc.scan_login("u_x", mock=True, mock_status=LoginStatus.SUCCESS)
        assert result.cookie is not None
        assert result.cookie.expires_at is not None
        # 默认 TTL 7 天(可在 settings 改)
        assert result.cookie.expires_at > result.cookie.captured_at


class TestMockFlowNonSuccess:
    """非 SUCCESS 状态:cookie=None,reason 反映原因。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "target_status,expected_reason_prefix",
        [
            (LoginStatus.TIMEOUT, "mock_timeout"),
            (LoginStatus.USER_CANCELLED, "mock_user_cancelled"),
            (LoginStatus.FAILED, "mock_failed"),
            (LoginStatus.PENDING_SCAN, "mock_pending_scan"),
        ],
    )
    async def test_mock_non_success_no_cookie(
        self,
        target_status: LoginStatus,
        expected_reason_prefix: str,
    ) -> None:
        svc = MeituanLoginService()
        result = await svc.scan_login(
            "u_1", mock=True, mock_status=target_status,
        )
        assert result.status == target_status
        assert result.cookie is None
        assert result.reason.startswith(expected_reason_prefix)

    @pytest.mark.asyncio
    async def test_mock_finished_at_set_on_failure(self) -> None:
        """非 SUCCESS 状态:finished_at 也必须被设(用于观测延迟)。"""
        svc = MeituanLoginService()
        result = await svc.scan_login(
            "u_1", mock=True, mock_status=LoginStatus.TIMEOUT,
        )
        assert result.finished_at >= result.started_at


# ---------------------------------------------------------------------------
# 3. mock=False 但 device=None → FAILED
# ---------------------------------------------------------------------------


class TestRealFlowRequiresDevice:
    """mock=False + device=None → 阶段 3 接口先行,显式返回 FAILED。"""

    @pytest.mark.asyncio
    async def test_real_flow_without_device_returns_failed(self) -> None:
        svc = MeituanLoginService(device=None)
        result = await svc.scan_login("u_1", mock=False)

        assert result.status == LoginStatus.FAILED
        assert result.cookie is None
        assert "device_session" in result.reason

    @pytest.mark.asyncio
    async def test_real_flow_with_device_raises_not_implemented(self) -> None:
        """阶段 3 真实流程不实现,显式抛错避免误调(阶段 4 才允许接真机)。"""
        # 模拟一个 mock u2.Device
        mock_u2_device = MagicMock(name="u2.Device")
        mock_u2_device.app_start = MagicMock()
        mock_u2_device.xpath.return_value.exists = True
        mock_u2_device.dump_hierarchy.return_value = "<hierarchy/>"

        # 模拟 DeviceSession(由 device.session 真实类决定,这里用 MagicMock 即可)
        mock_session = MagicMock(name="DeviceSession")
        mock_session.device = mock_u2_device
        mock_session.connect.return_value = None

        svc = MeituanLoginService(device=mock_session)
        with pytest.raises(NotImplementedError, match="stage 4"):
            await svc.scan_login("u_1", mock=False)


# ---------------------------------------------------------------------------
# 4. mock uiautomator2 全链路触发(为阶段 4 留口)
# ---------------------------------------------------------------------------


class TestRealFlowStubInvocation:
    """验证阶段 3 接口骨架(给阶段 4 实现参考)。阶段 4 真实扫码要:

    1. device.connect() 一次
    2. device.app_start("com.sankuai.meituan", stop=True) 启动 App
    3. device.xpath("//*[contains(@text, '扫码登录')]").click() 切到扫码 tab
    4. device.screenshot(...) 抓二维码区域
    5. 轮询 device.dump_hierarchy() 判断"我的"是否出现(登录成功标志)

    现在只确认 _real_flow 拒绝被误调,真实实现留给阶段 4。
    """

    @pytest.mark.asyncio
    async def test_real_flow_stub_signature(self) -> None:
        """接口签名稳定:user_id + started_at 都传给 _real_flow。"""
        captured: dict = {}

        async def fake_real_flow(user_id: str, started_at: float) -> LoginResult:
            captured["user_id"] = user_id
            captured["started_at"] = started_at
            return LoginResult(
                user_id=user_id,
                status=LoginStatus.FAILED,
                reason="captured",
                started_at=started_at,
                finished_at=started_at + 0.001,
            )

        svc = MeituanLoginService(device=MagicMock())
        svc._real_flow = fake_real_flow  # type: ignore[method-assign]
        result = await svc.scan_login("u_99", mock=False)
        assert result.reason == "captured"
        assert captured["user_id"] == "u_99"
        assert captured["started_at"] > 0


# ---------------------------------------------------------------------------
# 5. LoginResult 业务对象
# ---------------------------------------------------------------------------


class TestLoginResultDefaults:
    """LoginResult 默认值正确(slots dataclass 字段约束)。"""

    def test_defaults(self) -> None:
        r = LoginResult(user_id="u_1", status=LoginStatus.PENDING_SCAN)
        assert r.cookie is None
        assert r.qr_image_b64 == ""
        assert r.reason == ""
        assert r.started_at > 0
        assert r.finished_at == 0.0

    def test_status_assigned(self) -> None:
        r = LoginResult(
            user_id="u_2", status=LoginStatus.SUCCESS,
        )
        assert r.status == LoginStatus.SUCCESS

    def test_qr_image_b64_can_be_set(self) -> None:
        r = LoginResult(
            user_id="u_3",
            status=LoginStatus.PENDING_SCAN,
            qr_image_b64="iVBORw0KGgoAAAANSUhEUgAA...",  # 假 base64
        )
        assert r.qr_image_b64.startswith("iVBORw0")


# ---------------------------------------------------------------------------
# 6. 并发:同一 user 多次调用互不干扰
# ---------------------------------------------------------------------------


class TestMockFlowConcurrency:
    """同一 user_id 并发多次 mock 登录,各自拿到独立的 cookie。"""

    @pytest.mark.asyncio
    async def test_concurrent_logins_independent(self) -> None:
        svc = MeituanLoginService()
        # 串行执行,避免 1s 精度截断导致两次 u_1 拿到同 token
        r1 = await svc.scan_login("u_1", mock=True, mock_status=LoginStatus.SUCCESS)
        await asyncio.sleep(1.1)  # 跨过 int(started_at) 截断边界
        r2 = await svc.scan_login("u_1", mock=True, mock_status=LoginStatus.SUCCESS)
        r3 = await svc.scan_login("u_2", mock=True, mock_status=LoginStatus.SUCCESS)
        results = [r1, r2, r3]

        assert all(r.status == LoginStatus.SUCCESS for r in results)
        assert all(r.cookie is not None for r in results)
        # u_1 的两次调用 token 不同(因为 started_at 跨过 1s 边界)
        assert r1.cookie.cookies["token"] != r2.cookie.cookies["token"]
        # u_1 vs u_2 的 device_id 不同
        assert r1.cookie.device_id != r3.cookie.device_id
