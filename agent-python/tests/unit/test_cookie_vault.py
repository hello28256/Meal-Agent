"""CookieVault 单元测试 — AES-GCM + HKDF Envelope Encryption (按 ADR 0005 §2 + 红线 #5)。

覆盖:
- encrypt → decrypt 完整往返,字段全部一致
- 错 user_id 解密必失败 (AAD 绑定 / 防重放)
- 篡改密文必失败 (GCM tag 验证)
- version 不支持必失败
- 不同 user 的 key 互不影响 (envelope 隔离)
- 缺失/非 hex master key 报错
- MeituanCookie.is_expired 边界条件
- MeituanCookie.to_json / from_json 序列化
- 同一 user 同一 plaintext 多次加密密文不同 (随机 nonce)
"""

from __future__ import annotations

import time

import pytest
from cryptography.exceptions import InvalidTag

from meal_agent.auth.cookie_vault import (
    CookieBlob,
    CookieVault,
    CookieVaultDecryptError,
    CookieVaultError,
    MeituanCookie,
)


def _fresh_vault() -> CookieVault:
    """每个用例独立的新 vault,避免 master key 派生 key 互相干扰。"""
    return CookieVault(master_key=bytes.fromhex(CookieVault.generate_master_key_hex()))


# ---------------------------------------------------------------------------
# 1. 缺失 / 错误 master key
# ---------------------------------------------------------------------------


class TestMasterKeyValidation:
    """__init__ 必须先校验 master key 长度 (AES-256 = 32B)。"""

    def test_short_master_key_raises(self) -> None:
        with pytest.raises(CookieVaultError, match="MASTER KEY 长度"):
            CookieVault(master_key=b"too-short")

    def test_long_master_key_raises(self) -> None:
        with pytest.raises(CookieVaultError, match="MASTER KEY 长度"):
            CookieVault(master_key=b"x" * 64)  # 64B 超长

    def test_generate_master_key_hex_returns_64_chars(self) -> None:
        hex_key = CookieVault.generate_master_key_hex()
        assert len(hex_key) == 64  # 32B -> 64 hex chars
        # 可被 bytes.fromhex 解析
        raw = bytes.fromhex(hex_key)
        assert len(raw) == 32

    def test_generated_keys_are_random(self) -> None:
        """两次生成应不同 (99.99% 概率,种子坏了这种 case 才会失败)。"""
        k1 = CookieVault.generate_master_key_hex()
        k2 = CookieVault.generate_master_key_hex()
        assert k1 != k2


# ---------------------------------------------------------------------------
# 2. encrypt → decrypt 完整往返
# ---------------------------------------------------------------------------


class TestEncryptDecryptRoundTrip:
    """核心契约:同一 user 加密后用同一 user 解密,字段无损还原。"""

    def _vault(self) -> CookieVault:
        return _fresh_vault()

    def test_round_trip_preserves_all_fields(self) -> None:
        vault = self._vault()
        cookie = MeituanCookie(
            user_id="u_123",
            cookies={"token": "abc-123", "uuid": "xyz-789", "userid_extra": "value_1"},
            device_id="dev-A1",
            captured_at=1_700_000_000.0,
            expires_at=1_700_086_400.0,  # +1d
        )
        blob = vault.encrypt(cookie)

        restored = vault.decrypt(blob, user_id="u_123")
        assert restored.user_id == "u_123"
        assert restored.cookies == {"token": "abc-123", "uuid": "xyz-789", "userid_extra": "value_1"}
        assert restored.device_id == "dev-A1"
        assert restored.captured_at == 1_700_000_000.0
        assert restored.expires_at == 1_700_086_400.0

    def test_blob_has_correct_format(self) -> None:
        """blob = [1B version][12B nonce][N+16B ciphertext+tag]。"""
        vault = self._vault()
        blob = vault.encrypt(MeituanCookie(user_id="u_1", cookies={"k": "v"}))
        assert blob.version == 0x01
        assert len(blob.nonce) == 12
        # ciphertext 至少含 GCM tag (16B) + 实际密文
        assert len(blob.ciphertext) >= 16

    def test_to_bytes_from_bytes_round_trip(self) -> None:
        """blob 序列化为 bytes 再还原,字段必须一致。"""
        vault = self._vault()
        original = vault.encrypt(MeituanCookie(user_id="u_2", cookies={"a": "1"}))
        raw = original.to_bytes()
        assert raw[0] == 0x01  # version byte

        restored_blob = CookieBlob.from_bytes(raw)
        assert restored_blob.version == original.version
        assert restored_blob.nonce == original.nonce
        assert restored_blob.ciphertext == original.ciphertext

        # bytes → blob → decrypt 仍然能恢复
        cookie = vault.decrypt(restored_blob, user_id="u_2")
        assert cookie.cookies == {"a": "1"}

    def test_encrypt_requires_user_id(self) -> None:
        vault = self._vault()
        with pytest.raises(CookieVaultError, match="encrypt 必须带 user_id"):
            vault.encrypt(MeituanCookie(user_id="", cookies={}))

    def test_encrypt_produces_different_ciphertext_each_time(self) -> None:
        """nonce 12B 随机 → 同一 plaintext 两次密文必不同 (GCM 安全前提)。"""
        vault = self._vault()
        cookie = MeituanCookie(user_id="u_1", cookies={"k": "v"})
        b1 = vault.encrypt(cookie)
        b2 = vault.encrypt(cookie)
        # 至少 nonce 不同(整个 ciphertext 大概率也完全不同)
        assert b1.nonce != b2.nonce
        assert b1.ciphertext != b2.ciphertext


# ---------------------------------------------------------------------------
# 3. AAD 绑定 — 错 user_id 解密必失败
# ---------------------------------------------------------------------------


class TestAADBinding:
    """不同 user_id 的 AAD 不匹配 → 抛 CookieVaultDecryptError(InvalidTag)。"""

    def test_decrypt_with_wrong_user_id_fails(self) -> None:
        vault = _fresh_vault()
        blob = vault.encrypt(MeituanCookie(user_id="u_alice", cookies={"t": "alice"}))
        # 试图用 bob 的身份解 alice 的密文 → 必失败
        with pytest.raises(CookieVaultDecryptError, match="integrity check failed"):
            vault.decrypt(blob, user_id="u_bob")

    def test_decrypt_with_no_user_id_fails(self) -> None:
        vault = _fresh_vault()
        blob = vault.encrypt(MeituanCookie(user_id="u_alice", cookies={"t": "alice"}))
        with pytest.raises(CookieVaultDecryptError):
            vault.decrypt(blob, user_id="")

    def test_different_users_produce_different_keys(self) -> None:
        """envelope encryption:同 master + 不同 user_id → 派生不同 key。"""
        vault = _fresh_vault()
        # 内部方法,直接调
        k_alice = vault._derive_user_key("u_alice")
        k_bob = vault._derive_user_key("u_bob")
        k_alice2 = vault._derive_user_key("u_alice")  # 确定性
        assert k_alice != k_bob
        assert k_alice == k_alice2  # HKDF 确定性:同 input 必出同 key

    def test_aad_error_does_not_leak_user_id(self) -> None:
        """AAD 错误信息不能含 user_id(防侧信道日志)。"""
        vault = _fresh_vault()
        blob = vault.encrypt(MeituanCookie(user_id="u_alice", cookies={"t": "x"}))
        try:
            vault.decrypt(blob, user_id="u_bob")
        except CookieVaultDecryptError as e:
            # 必须只是 "integrity check failed",不能含 "alice" 或 "bob"
            assert "alice" not in str(e).lower()
            assert "bob" not in str(e).lower()


# ---------------------------------------------------------------------------
# 4. 篡改检测 — GCM tag 验证
# ---------------------------------------------------------------------------


class TestTampering:
    """密文/版本号被改 → 必失败 (GCM integrity)。"""

    def _vault(self) -> CookieVault:
        return _fresh_vault()

    def test_tampered_ciphertext_raises(self) -> None:
        vault = self._vault()
        blob = vault.encrypt(MeituanCookie(user_id="u_1", cookies={"k": "v"}))
        # 翻转 ciphertext 中间 1 字节
        raw = blob.to_bytes()
        tampered_raw = raw[:1 + 12 + 5] + bytes([raw[1 + 12 + 5] ^ 0xFF]) + raw[1 + 12 + 6:]
        tampered = CookieBlob.from_bytes(tampered_raw)

        with pytest.raises(CookieVaultDecryptError):
            vault.decrypt(tampered, user_id="u_1")

    def test_tampered_nonce_raises(self) -> None:
        vault = self._vault()
        blob = vault.encrypt(MeituanCookie(user_id="u_1", cookies={"k": "v"}))
        raw = bytearray(blob.to_bytes())
        raw[3] ^= 0x01  # flip a bit in nonce area
        tampered = CookieBlob.from_bytes(bytes(raw))

        with pytest.raises(CookieVaultDecryptError):
            vault.decrypt(tampered, user_id="u_1")

    def test_unsupported_version_raises(self) -> None:
        """未来算法升级,旧客户端用新 version 解密 → 立即拒。"""
        vault = self._vault()
        blob = vault.encrypt(MeituanCookie(user_id="u_1", cookies={"k": "v"}))
        raw = bytearray(blob.to_bytes())
        raw[0] = 0x99  # 不支持的 version
        bad = CookieBlob.from_bytes(bytes(raw))

        with pytest.raises(CookieVaultDecryptError, match="不支持的 vault version"):
            vault.decrypt(bad, user_id="u_1")


# ---------------------------------------------------------------------------
# 5. CookieBlob.from_bytes 边界
# ---------------------------------------------------------------------------


class TestCookieBlobFromBytes:
    """from_bytes 长度校验。"""

    def test_too_short_raises(self) -> None:
        """最小长度 = 1(version) + 12(nonce) + 16(tag) = 29B。"""
        with pytest.raises(CookieVaultError, match="密文长度过短"):
            CookieBlob.from_bytes(b"\x01" + b"x" * 10)  # 11B 太短

    def test_to_bytes_validates_nonce_length(self) -> None:
        blob = CookieBlob(version=1, nonce=b"short", ciphertext=b"x" * 32)
        with pytest.raises(CookieVaultError, match="nonce 长度必须"):
            blob.to_bytes()


# ---------------------------------------------------------------------------
# 6. MeituanCookie 业务方法
# ---------------------------------------------------------------------------


class TestMeituanCookie:
    """is_expired / to_json / from_json。"""

    def test_is_expired_with_no_expires_at(self) -> None:
        """未设过期时间 → 视为未过期。"""
        c = MeituanCookie(user_id="u", cookies={}, expires_at=None)
        assert c.is_expired() is False

    def test_is_expired_future(self) -> None:
        c = MeituanCookie(user_id="u", cookies={}, expires_at=time.time() + 3600)
        assert c.is_expired() is False

    def test_is_expired_past(self) -> None:
        c = MeituanCookie(user_id="u", cookies={}, expires_at=time.time() - 60)
        assert c.is_expired() is True

    def test_is_expired_explicit_now(self) -> None:
        c = MeituanCookie(user_id="u", cookies={}, expires_at=100.0)
        assert c.is_expired(now=99.0) is False
        assert c.is_expired(now=100.0) is True
        assert c.is_expired(now=101.0) is True

    def test_json_round_trip(self) -> None:
        c = MeituanCookie(
            user_id="u_3",
            cookies={"a": "1", "b": "2"},
            device_id="d-1",
            captured_at=1.5,
            expires_at=2.5,
        )
        data = c.to_json()
        assert isinstance(data, bytes)

        restored = MeituanCookie.from_json(data)
        assert restored.user_id == "u_3"
        assert restored.cookies == {"a": "1", "b": "2"}
        assert restored.device_id == "d-1"
        assert restored.captured_at == 1.5
        assert restored.expires_at == 2.5

    def test_json_round_trip_unicode(self) -> None:
        """中文 user_id / cookie 名称必须能正确编码。"""
        c = MeituanCookie(user_id="用户_001", cookies={"令牌": "中文字符串"})
        restored = MeituanCookie.from_json(c.to_json())
        assert restored.user_id == "用户_001"
        assert restored.cookies == {"令牌": "中文字符串"}


# ---------------------------------------------------------------------------
# 7. user_id mismatch 防御
# ---------------------------------------------------------------------------


class TestUserIdMismatchInPlaintext:
    """解密出 plaintext 内 user_id 与请求 user_id 不一致 → 抛错(数据被污染)。"""

    def test_user_id_mismatch_inside_plaintext_raises(self, monkeypatch) -> None:
        """构造一个密文,plaintext 内的 user_id 与 AAD 不一致。

        通过 monkeypatch _derive_user_key 注入,绕开 vault 内部检查,
        测"防御层"是否兜住。
        """
        # 由于 AAD 严格绑 user_id,正常流程下"plaintext 内 user_id 改"会
        # 触发 GCM tag 失败。这里改测另一条路径:直接模拟"已解出来"再 mismatch。
        from meal_agent.auth import cookie_vault as cv_mod

        # 拿一个 vault
        vault = _fresh_vault()
        # 构造一个 plaintext,user_id 写 "u_evil" 但以 AAD="u_evil" 加密
        evil = MeituanCookie(user_id="u_evil", cookies={"x": "1"})
        blob = vault.encrypt(evil)

        # monkeypatch from_json 让它返回 user_id="u_evil" 但 token 是
        # 经过篡改的(模拟数据污染)。
        original_from_json = cv_mod.MeituanCookie.from_json

        def fake_from_json(data: bytes) -> MeituanCookie:
            obj = original_from_json(data)
            # 模拟污染:把返回的 user_id 改掉
            return MeituanCookie(
                user_id="u_other",  # 跟 vault 解密时传的 user_id 不一致
                cookies=obj.cookies,
                device_id=obj.device_id,
                captured_at=obj.captured_at,
                expires_at=obj.expires_at,
            )

        monkeypatch.setattr(cv_mod.MeituanCookie, "from_json", staticmethod(fake_from_json))

        with pytest.raises(CookieVaultDecryptError, match="user_id mismatch inside plaintext"):
            vault.decrypt(blob, user_id="u_evil")
