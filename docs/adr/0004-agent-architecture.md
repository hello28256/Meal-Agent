# ADR 0004：Agent 阶段 2 模块架构设计

> 状态：已采纳 · 2026-06-02 · 阶段 2 决策（基于 2.1 三路调研）

## 背景

阶段 1 落地了 Agent 服务的骨架（仅 `/health`）。阶段 2 目标：把 Agent 从"无业务能力"升级为"能跑通美团点餐全链路的智能体"。

阶段 2 必须解决 4 个核心问题：
1. **看屏幕** — VLM 视觉模型怎么集成，控制 token 成本
2. **操控设备** — uiautomator2 3.x 怎么封装才能稳定、可恢复
3. **抗风控** — 拟人化策略怎么做（延迟/抖动/误触/错峰）
4. **不崩** — 异常自愈系统怎么设计（验证码/UI 改版/Toast）

详见 2.1 三路调研报告（本目录暂无独立 RESEARCH.md，研究结果在 orchestration transcript 中）。

## 决策

### 1. VLM 选型

- **主模型**：Anthropic Claude Sonnet 4.6（`claude-sonnet-4-6`）
- **Fallback 模型**：Claude Haiku 4.5（`claude-haiku-4-5-20251001`）— 输入价是 Sonnet 的 1/3，视觉精度 ~95%
- **SDK**：`anthropic>=0.105.2`，用 `AsyncAnthropic`（适配 FastAPI 异步事件循环）
- **API 模式**：`client.messages.create()` + image content block（base64）+ **strict tool use** 强制 JSON schema
- **图像预处理**：缩放到短边 ≤ 1092px + JPEG q=80 + `base64.standard_b64encode`
- **成本控制三板斧**：
  1. 分层决策（uiautomator2 XML 优先，仅在"找不到按钮/弹窗识别/异常恢复"时调 VLM）— 单订单 VLM 调用从 ~20 次降到 3-5 次
  2. Prompt caching（`cache_control: ephemeral ttl=5m`）— cache 命中价是输入价的 1/10
  3. `max_tokens=512` 限制输出长度
- **预算**：单订单 VLM 成本 ≤ ¥0.1（红线 2）

### 2. ADB 操控库

- **选型**：`uiautomator2>=3.0.0`（当前 3.5.2，2026-05-28 release）
- **连接**：`u2.connect("127.0.0.1:5555")` 显式传 IP:PORT
- **截图**：`d.screenshot(format="raw")` + Pillow 解码（比 opencv 快 10-30%）
- **元素定位优先级**：`d.xpath('@pkg:id/xxx')` > `d(description=...)` > `d(text=...)` > 坐标
- **拟人化基线**：`d.settings['operation_delay'] = (0.3, 0.5)` + `operation_delay_methods` 覆盖 click/swipe/drag/press/send_keys
- **外层拟人化**：`normal(mu, sigma)` 高斯分布 + `action_jitter_ratio` 抖动（项目 config 已有 min/max_action_delay_ms）
- **异常层**：`safe_action` context manager 捕获 SessionBrokenError / AdbShellError / HTTPError / HierarchyEmptyError

### 3. 异常自愈方案

- **分层检测**（任何一层命中即停，避免串级误判）：
  1. 前后帧感知哈希（imagehash.phash，汉明距离阈值 0/3/12/18 分四级）
  2. Toast OCR（PaddleOCR ch_PP-OCRv3_mobile_slim，~10MB，裁底部 25% 提速 3 倍）
  3. UI XML dump（uiautomator2 + 正则匹配预期元素）
  4. 验证码/登录态检测（关键词正则 + Dialog 高度突变）
  5. UI 改版检测（与已知页面 phash 对比，差距 > 18 触发 VLM 兜底）
- **自愈动作（5 种）**：
  - `continue`：正常
  - `retry_slow`：操作未生效，等待 8-15s 重试（沿用拟人化）
  - `vlm_fallback`：UI 改版/找不到按钮，调 VLM 兜底定位
  - `handoff_to_user`：验证码/风控弹窗/登录失效，**通知小程序让用户接管**
  - `re_select_merchant`：库存/下架，重新抽商家
- **关键决策**：**验证码和登录态失效视为硬终止条件，走"小程序弹窗用户接管"** — 不接打码平台、不自训练模型（ROI 极差，且打码日志反增加风控特征）
- **降级信号**：`risk_warning` 弹窗（"操作过于频繁"/"账号存在风险"）一旦出现，整租户冷却 ≥ 10 分钟

### 4. 模块边界

```
agent-python/src/meal_agent/
├── vlm/                    # VLM 客户端 + 决策接口
│   ├── client.py           # VLMClient (Anthropic SDK 包装, strict tool use)
│   ├── prompts.py          # 系统提示词 + 工具定义
│   └── cost.py             # Token 用量统计 + 预算控制
├── device/                 # ADB 操控封装
│   ├── session.py          # DeviceSession (连接/重连/心跳)
│   ├── actions.py          # ActionExecutor (click/swipe/input/back)
│   ├── screenshot.py       # ScreenshotService (PIL + base64)
│   └── watchers.py         # WatcherService (内置 ANR/更新弹窗)
├── decision/               # 分层决策引擎
│   ├── rule_engine.py      # 规则层: XPath/OCR/关键词
│   ├── vlm_engine.py       # VLM 层: 调用 VLM 兜底
│   └── router.py           # 决策路由: 哪一层先试
├── humanize/               # 拟人化执行器
│   ├── delay.py            # 随机延迟 (高斯分布)
│   ├── jitter.py           # 坐标抖动
│   └── stagger.py          # 错峰 (按用户 ID hash 选时间窗)
├── observer/               # 异常检测
│   ├── anomaly_detector.py # 5 层检测
│   ├── ocr.py              # PaddleOCR 包装
│   └── diff.py             # 截图 hash diff
├── tasks/                  # 任务状态机
│   ├── state_machine.py    # 点餐步骤状态机
│   ├── steps.py            # 各步骤实现 (打开App/搜索/进店/选套餐/加购)
│   └── recovery.py         # 异常时回退/重试
├── notify/                 # 通知/接管
│   ├── handoff.py          # 小程序接管 (RabbitMQ → Java → 微信订阅消息)
│   └── log.py              # 操作日志 (供后台审计)
├── config.py               # (已存在) 配置
├── main.py                 # (已存在) FastAPI 入口
└── api/
    └── health.py           # (已存在) /health
```

### 5. 任务状态机

```
[IDLE] → [LAUNCH_APP] → [SEARCH_KEYWORD] → [ENTER_MERCHANT]
                                              ↓
                          [SELECT_COMBO] → [ADD_TO_CART]
                                              ↓
                          [VERIFY_CART] → [NOTIFY_USER] → [DONE]
                                              ↓
                          [PAUSED] ← 异常 (retry/vlm/handoff)
                          [FAILED] ← 不可恢复
```

- 状态机用 Python 协程 + 显式转移表实现
- 每个步骤的执行结果（成功/失败/异常类型）由 observer 报告
- 异常时根据 AnomalyReport.suggested_action 自动路由

### 6. 与 Java 端通信（按 ADR 0003 扩展）

- **任务下发**（Java → Agent）：RabbitMQ `meal.task.<user_id>` 队列（已规划）
- **状态回执**（Agent → Java）：RabbitMQ `meal.result` 队列
- **同步控制**（Java ↔ Agent）：HTTP REST（健康检查、暂停、恢复、取消）
- **新增接口**（FastAPI 端点）：
  - `POST /api/v1/tasks/{task_id}/pause`
  - `POST /api/v1/tasks/{task_id}/resume`
  - `POST /api/v1/tasks/{task_id}/cancel`
  - `GET /api/v1/tasks/{task_id}/status`
  - `POST /api/v1/notify/handoff`（Java 转发小程序接管请求）

## 理由

### 为什么分层决策（Rule → VLM）而不是"VLM 一把梭"？
- **成本**：Sonnet 4.6 每次调用 ¥0.02-0.05，一晚上 50 单可烧 100+
- **速度**：uiautomator2 XML 解析 30-50ms，VLM 调用 2-5 秒，差 50-100 倍
- **稳定**：规则在已知 UI 上 100% 可靠，VLM 有 0.5-2% 幻觉
- **可观测**：规则失败原因可定位（哪个元素找不到），VLM 失败难归因

### 为什么验证码走"用户接管"而不是"打码平台"？
- 滑块类打码仍需 3-10 秒人工，且云端打码日志反增加自动化检测特征
- 极验 4 代做轨迹行为分析（加速度/角度变化率），单帧识别准确 ≠ 整体通过
- ROI 极差：开发 2-4 周，模型维护成本高，美团前端 wHash 检测一次就废
- 符合红线 1 的扩展 — 验证码是高风险节点，不该 Agent 替用户做

### 为什么用 PaddleOCR 而不是 Tesseract / EasyOCR？
- Tesseract 中文 F1 偏低，对美团 Toast 短文本识别率 ~75%
- PaddleOCR ch_PP-OCRv3_mobile_slim 模型 ~10MB，CPU 200-400ms，中文 F1 ~92%
- 关闭方向分类（use_angle_cls=False）可提速 30%，Toast 文字不会倒置

### 为什么 VLM 用 strict tool use 而不是"以 JSON 形式回答"？
- 严格 tool use 是 grammar-constrained decoding，输出永远合规
- "以 JSON 形式回答"只是 prompt 约束，模型可能输出非 JSON 包裹的文本
- 配合 Pydantic schema 校验，错误率 < 0.1%

## 代价

1. **依赖膨胀**：pyproject.toml 需要新增 anthropic / imagehash / paddleocr / opencv-python-headless（合计 ~50MB 镜像膨胀）
2. **VLM 仍可能幻觉**：单订单 VLM 上限 3 次（红线 2），3 次失败 → 投降给用户
3. **PaddleOCR 启动慢**：模型加载 ~2-3s，进程内单例复用
4. **Docker 镜像跨平台**：PaddleOCR 在 ARM64（M1/M2 Mac）需装额外依赖，需在 Dockerfile.agent-python 加 `libgomp` / `libpng` 等系统包

## 备选方案

### 备选 A：VLM 一把梭（不用分层）
- 优点：实现最简
- 缺点：成本 ¥2-5/单订单，违反红线 2
- 结论：舍弃

### 备选 B：纯规则（不用 VLM）
- 优点：成本 0
- 缺点：美团 UI 改版一次全崩，无兜底
- 结论：舍弃

### 备选 C：本地 Qwen2-VL-7B 替代云端 VLM
- 优点：无 API 成本，离线可用
- 缺点：精度差 10%，延迟 2-3 秒，GPU 依赖
- 结论：作为离线回放分析工具保留，不用于主链路

### 备选 D：打码平台接验证码
- 优点：全自动
- 缺点：ROI 差，反增加风控特征
- 结论：舍弃

## 参考

- [architecture.md §5 关键技术约束红线](../architecture.md#5-关键技术约束红线)
- [ADR 0001：语言栈选型](./0001-语言栈选型.md)
- [ADR 0003：Java 与 Python 通信方式](./0003-Java与Python通信方式.md)
- 阶段 2.1 调研产出（VLM / ADB / Recovery 三路研究报告）
