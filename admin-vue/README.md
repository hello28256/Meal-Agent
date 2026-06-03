# admin-vue

Meal-Agent 运营管理后台（Vue 3 + Vite），按 [ADR 0001](../../docs/adr/0001-语言栈选型.md) 选型。

## 技术栈

- Vue 3.4 + TypeScript 5
- Vite 5
- Element Plus 2.7（按 ADR 选型）
- Pinia 2（状态管理）
- Vue Router 4
- Axios（HTTP 客户端，按 ADR 0002 统一返回壳）

## 启动

```bash
# 1. 安装依赖
pnpm install   # 或 npm install / yarn

# 2. 启动开发服务
pnpm dev

# 3. 访问
# http://localhost:5173
```

Vite dev server 已配置 `/api` 代理到 `VITE_BACKEND_JAVA_URL`（默认 `http://localhost:8080`）。

## 端口

- 开发：5173

## 当前状态

阶段 1 骨架 — 仪表盘页面能调 Java `/health` 显示状态。
