# miniprogram-wechat

Meal-Agent 用户端（微信原生小程序），按 [ADR 0001](../../docs/adr/0001-语言栈选型.md) 选型。

## 为什么是微信原生，不用 Taro/uni-app？

按 ADR 0001 决策：VLM 看截图时，跨端框架会插入额外 DOM 层，截图辨识度下降。原生 = 截图所见即所得，Agent 兼容性最好。

## 启动

```bash
# 1. 用微信开发者工具打开本目录
#    - AppID 选择「测试号」即可
#    - 不勾选「不校验合法域名」(开发期勾上)

# 2. 在开发者工具里点击编译
```

## 目录结构

```
miniprogram-wechat/
├── app.json              # 全局配置（已注册 8 个页面）
├── app.ts                # 入口（onLaunch 解析 JWT → globalData.userId）
├── app.wxss              # 全局样式
├── project.config.json   # 微信开发者工具配置
├── sitemap.json
├── pages/
│   ├── index/            # 首页（含 4 个菜单入口）
│   ├── about/            # 关于
│   ├── login/            # 微信登录（wx.login → /api/v1/auth/wx-login）
│   ├── schedule/         # 定时设置（cron picker）
│   ├── preference/       # 偏好（预算/口味/忌口/不吃的店/地址）
│   ├── orders/           # 订单列表（待付款/已完成/全部）
│   │   └── detail/       # 订单详情（截图预览 + 唤起支付）
│   └── meituan/          # 美团账号授权（扫码登录）
└── utils/
    ├── request.ts        # 网络请求（按 ADR 0002 统一返回壳 + JWT 自动注入 + 401 跳登录）
    ├── auth.ts           # JWT 存取（wx.setStorageSync）/ 过期判断 / 跳登录
    ├── types.ts          # 类型定义
    └── api/              # 各业务模块 API 封装
        ├── auth.ts       #   wx-login / refresh
        ├── schedule.ts   #   CRUD 定时
        ├── preference.ts #   CRUD 偏好
        ├── orders.ts     #   订单查询
        ├── meituan.ts    #   美团账号 + 扫码登录
        └── index.ts      #   统一出口
```

## 多租户鉴权（按 ADR 0005 §1）

- 登录：`pages/login/login` 调 `wx.login()` 拿 code → 后端换 JWT（access 2h + refresh 30d）
- Token 存 `wx.setStorageSync`，`utils/auth.ts` 统一管理
- `utils/request.ts` 自动注入 `Authorization: Bearer <token>`
- 401 响应 → 清 token + 跳登录（保留原页路径作为 redirect）
- **多租户由后端按 JWT claims 解析 userId，前端不需要也不应该传 userId**

## 订单支付（红线 1：永远不代付）

- 订单详情页 `pages/orders/detail/detail` 调 `wx.requestPayment` 唤起支付
- 仅"唤起"SDK，"代扣"在任何代码路径都禁止
- 截图用 `wx.previewImage` 全屏预览（红线 5：截图只用于用户自己核对，不外传）

## 美团账号授权（红线 5）

- `pages/meituan/auth` 展示二维码，用户用美团 App 扫码
- 后端把 Cookie 用 AES-GCM + HKDF（per-user key）加密后存 `meituan_account.cookie_blob`
- 前端不接触明文 Cookie，更不持久化美团密码

## 当前状态

阶段 3 — 5 个新页面 + 美团授权页 + 鉴权/JWT/多租户接入。
