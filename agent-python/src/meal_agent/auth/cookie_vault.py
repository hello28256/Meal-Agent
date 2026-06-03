"""Cookie 加密 Vault — AES-GCM + HKDF Envelope Encryption(按 ADR 0005 §2 + 红线 #5)。

威胁模型:
- Redis 快照泄露 -> 单个 user_id 的 cookie blob 暴露
- 进程内存被 dump -> MASTER KEY 暴露(只能靠 KMS + 运行时隔离防御)
- 攻击者拿到 ciphertext + 不同 user_id 的 AAD 构造重放 -> AAD 绑定 user_id 失败

为什么 envelope encryption(per-user 派生 key)而不是直接 MASTER KEY 加密?
- 一次性密钥泄露不会牵连其他用户
- HKDF 派生 1ms 级,性能可忽略
- 符合金融级标准做法(KMS/HSM 不直接加密数据,只发放 DEK)

为什么 AAD = user_id?
- 防重放:把 user_A 的密文复制到 user_B 的 Redis key,解密时 AAD 不匹配 -> InvalidTag
- 这是 GCM 模式的核心安全保证,必须传

加密格式(bytes 直接进 Redis):
  [version: 1B][nonce: 12B][ciphertext + tag: N+16B]
  version = 0x01,预留版本字段方便未来轮换算法
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from loguru import logger

from meal_agent.config import settings

# 加密格式版本号,改 algorithm 时递增(留向后兼容空间)
_VAULT_VERSION = 0x01
_NONCE_LEN = 12       # GCM 推荐 96-bit
_KEY_LEN = 32         # AES-256
_TAG_LEN = 16         # GCM 标准 tag


class CookieVaultError(Exception):
    """Vault 操作失败的统一异常基类。"""


class CookieVaultDecryptError(CookieVaultError):
    """解密失败(密钥错/AAD 不匹配/密文被篡改)。"""


@dataclass(slots=True)
class MeituanCookie:
    """解密后的 Cookie 业务对象 — 供 device session 注入用。

    Attributes:
        user_id:     所属用户(必填,与 vault AAD 对齐)。
        cookies:     键值对,如 {"token": "xxx", "uuid": "yyy"}。
        device_id:   美团 device_id(模拟器固定,避免漂移触发"新设备登录")。
        captured_at: Cookie 抓取时间戳(秒)。
        expires_at:  预估过期时间戳(秒),None 表示未知。
    """

    user_id: str
    cookies: dict[str, str]
    device_id: str = ""
    captured_at: float = field(default_factory=time.time)
    expires_at: float | None = None

    def is_expired(self, *, now: float | None = None) -> bool:
        """判断 Cookie 是否已过期(基于 expires_at,未知时返回 False)。"""
        if self.expires_at is None:
            return False
        return (now or time.time()) >= self.expires_at

    def to_json(self) -> bytes:
        """序列化为 JSON bytes(加密前 plaintext)。"""
        return json.dumps(
            {
                "user_id": self.user_id,
                "cookies": self.cookies,
                "device_id": self.device_id,
                "captured_at": self.captured_at,
                "expires_at": self.expires_at,
            },
            ensure_ascii=False,
        ).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes) -> MeituanCookie:
        d: dict[str, Any] = json.loads(data)
        return cls(
            user_id=str(d["user_id"]),
            cookies=dict(d.get("cookies") or {}),
            device_id=str(d.get("device_id", "")),
            captured_at=float(d.get("captured_at", time.time())),
            expires_at=float(d["expires_at"]) if d.get("expires_at") is not None else None,
        )


@dataclass(slots=True, frozen=True)
class CookieBlob:
    """加密容器 — 序列化为 bytes 后直接进 Redis VARBINARY。

    版本字节预留,便于将来切 ChaCha20-Poly1305 等算法时灰度迁移。
    """

    version: int
    nonce: bytes
    ciphertext: bytes  # 含 16B GCM tag

    def to_bytes(self) -> bytes:
        if len(self.nonce) != _NONCE_LEN:
            raise CookieVaultError(f"nonce 长度必须 {_NONCE_LEN}B,实际 {len(self.nonce)}")
        return bytes([self.version]) + self.nonce + self.ciphertext

    @classmethod
    def from_bytes(cls, raw: bytes) -> CookieBlob:
        if len(raw) < 1 + _NONCE_LEN + _TAG_LEN:
            raise CookieVaultError(f"密文长度过短: {len(raw)}")
        return cls(
            version=raw[0],
            nonce=raw[1 : 1 + _NONCE_LEN],
            ciphertext=raw[1 + _NONCE_LEN :],
        )


class CookieVault:
    """Cookie 加密/解密 Vault。

    依赖 ``settings.cookie_master_key_hex``(64 hex chars = 32 bytes)。
    生产从 K8s Secret -> env 注入,开发期可用 ``CookieVault.generate_master_key_hex()`` 生成。
    """

    def __init__(self, master_key: bytes | None = None, *, salt: bytes | None = None) -> None:
        """初始化 Vault。

        Args:
            master_key: 32 字节 MASTER KEY。None 时从 settings.cookie_master_key_hex 读。
            salt:       HKDF salt(全局固定,所有 user 共享)。None 时用 settings 默认。

        Raises:
            CookieVaultError: master key 缺失或长度不对。
        """
        if master_key is None:
            hex_key = settings.cookie_master_key_hex.strip()
            if not hex_key:
                raise CookieVaultError(
                    "cookie_master_key_hex 未配置 — 生产应由 KMS 注入,"
                    "开发期可用 CookieVault.generate_master_key_hex() 生成"
                )
            try:
                master_key = bytes.fromhex(hex_key)
            except ValueError as e:
                raise CookieVaultError(f"cookie_master_key_hex 非合法 hex: {e}") from e

        if len(master_key) != _KEY_LEN:
            raise CookieVaultError(
                f"MASTER KEY 长度必须 {_KEY_LEN}B(AES-256),实际 {len(master_key)}B"
            )

        self._master_key = master_key
        self._salt = salt or settings.cookie_hkdf_salt.encode("utf-8")

    @staticmethod
    def generate_master_key_hex() -> str:
        """开发期辅助 — 生成一个合法 hex MASTER KEY(生产应由 KMS 出)。"""
        return os.urandom(_KEY_LEN).hex()

    def _derive_user_key(self, user_id: str) -> bytes:
        """HKDF(MASTER_KEY, salt=固定, info=userId) -> 32B 用户级密钥。

        每个 user_id 派生独立密钥 -> 单 user 密钥泄露不牵连其他用户。
        HKDF 是确定性的:同 master + salt + info 永远派生出同 key,解密时无需存。
        """
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=_KEY_LEN,
            salt=self._salt,
            info=user_id.encode("utf-8"),
        )
        return hkdf.derive(self._master_key)

    def encrypt(self, cookie: MeituanCookie) -> CookieBlob:
        """加密 MeituanCookie。

        AAD = user_id(防止把别人的密文重放到当前 user 的 key)。
        Nonce 12B 随机(GCM 安全前提:同 key 永不重用 nonce,随机即满足)。
        """
        if not cookie.user_id:
            raise CookieVaultError("encrypt 必须带 user_id(AAD 绑定)")

        user_key = self._derive_user_key(cookie.user_id)
        aesgcm = AESGCM(user_key)
        nonce = os.urandom(_NONCE_LEN)
        aad = cookie.user_id.encode("utf-8")
        plaintext = cookie.to_json()
        ct = aesgcm.encrypt(nonce, plaintext, aad)

        # 清理 user_key 内存引用(Python 不保证立刻 GC,但显式 del 表达意图)
        del user_key

        return CookieBlob(version=_VAULT_VERSION, nonce=nonce, ciphertext=ct)

    def decrypt(self, blob: CookieBlob, *, user_id: str) -> MeituanCookie:
        """解密 — 需传当前 user_id 作 AAD,不匹配会抛 CookieVaultDecryptError。

        Args:
            blob: 加密容器(从 Redis 读出后用 CookieBlob.from_bytes 还原)。
            user_id: 期望的用户 ID(与 vault 加密时的 AAD 必须一致)。

        Raises:
            CookieVaultDecryptError: AAD 不匹配 / 密钥错 / 密文被改 / 版本不支持。
        """
        if blob.version != _VAULT_VERSION:
            raise CookieVaultDecryptError(
                f"不支持的 vault version={blob.version},当前期望 {_VAULT_VERSION}"
            )
        user_key = self._derive_user_key(user_id)
        aesgcm = AESGCM(user_key)
        try:
            plaintext = aesgcm.decrypt(blob.nonce, blob.ciphertext, user_id.encode("utf-8"))
        except InvalidTag as e:
            # 不在错误信息里泄露 user_id / 密钥任何细节(防侧信道)
            raise CookieVaultDecryptError("integrity check failed") from e
        finally:
            del user_key

        cookie = MeituanCookie.from_json(plaintext)
        if cookie.user_id != user_id:
            # plaintext 内部 user_id 与请求 user_id 不一致 — 数据被人为污染
            logger.error(
                "[cookie_vault] 解密出的 cookie.user_id={} 与请求 user_id={} 不一致",
                cookie.user_id, user_id,
            )
            raise CookieVaultDecryptError("user_id mismatch inside plaintext")
        return cookie


__all__ = [
    "CookieBlob",
    "CookieVault",
    "CookieVaultDecryptError",
    "CookieVaultError",
    "MeituanCookie",
]
