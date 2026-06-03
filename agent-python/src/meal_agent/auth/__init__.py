"""美团账号授权模块(按 ADR 0005 §2 + 红线 #5)。

子模块:
- cookie_vault:    AES-GCM + HKDF 加密/解密 Cookie blob(per-user 派生密钥)
- meituan_login:   uiautomator2 扫码登录 + Cookie 抓取(阶段 3 mock,阶段 4 接真)
- cookie_refresh:  Cookie 过期检测 + 自动续登
- routes:          /api/v1/auth/meituan/* FastAPI 路由

对外暴露:
- CookieVault:     加密 vault(envelope encryption)
- CookieBlob:      密文容器(nonce + ciphertext + tag,序列化为 bytes)
- MeituanCookie:   解密后的 Cookie 业务对象(供 device 注入用)
- MeituanLoginService: 扫码登录入口(返回 Cookie 后写 vault)
- CookieRefresher: 过期检测 + 调度续登

红线对齐:
- #3 多租户隔离:vault 按 user_id 派生 per-user key
- #5 不持久化美团密码:本模块从不接收密码,仅处理 Cookie;且 Cookie 必须加密存
"""

from meal_agent.auth.cookie_refresh import CookieRefresher
from meal_agent.auth.cookie_vault import (
    CookieBlob,
    CookieVault,
    CookieVaultError,
    MeituanCookie,
)
from meal_agent.auth.meituan_login import (
    LoginResult,
    LoginStatus,
    MeituanLoginService,
)

__all__ = [
    "CookieBlob",
    "CookieRefresher",
    "CookieVault",
    "CookieVaultError",
    "LoginResult",
    "LoginStatus",
    "MeituanCookie",
    "MeituanLoginService",
]
