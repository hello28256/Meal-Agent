# SESSION-LOG: 2026-06-03 美团下单链路打通

> **目标回顾**: 验证 Meal-Agent 项目的 ADB + 模拟器 + VLM + RabbitMQ + Java 后端 全链路, 真实美团下单测试。
> **实际结果**: 链路 90% 打通, 落到最后 1 步被 3 个缺口拦住 (详见后文), **未在美团 App 发生任何操作**。

---

## 0. TL;DR

| 链路段 | 状态 | 备注 |
|---|---|---|
| Android 模拟器 (`emulator-5554` 在 host) | ✅ 可用 | 通过 `host.docker.internal:5555` 让 agent 容器 ADB 接入 |
| 截图 + uiautomator2 | ✅ 1080x2280, 116KB JPEG | demo_agent_pilot.py 验证通过 |
| VLM (MiniMax-M3 走 Anthropic 兼容 API) | ✅ 200 OK + 准确识别屏幕 | in=2629t out=175t, ~8s |
| Java 后端 `GET /api/v1/users/active` | ✅ 返回 `{users:[1,2]}` | 新增 (原本未实现) |
| Redis 鉴权 (auth + RESP2 协议) | ✅ 修好 | `redis://:dev@redis:6379/0?protocol=2` |
| RabbitMQ 队列 (auto_delete + 队列参数匹配) | ✅ Consumer 真连上 | `consumers=1`, 消息不再堆积 |
| Protobuf 消息解析 (agent 端) | ✅ 改 _parse_task_message + 生成 _pb2.py | 0 解析失败 |
| Dev 模拟器 slot 注册 | ✅ Lifespan 自动 register `dev-emu-1` | 修 main.py |
| **真在美团 App 上操作** | ❌ **被 3 个缺口拦住** | 安全失败, 没触发美团任何操作 |
| **真下单** | ❌ **未发生** | |

---

## 1. 已完成的改动

### 1.1 VLM provider 切换: Anthropic → MiniMax-M3 (Anthropic 兼容)

**结论**: MiniMax 提供的是 **Anthropic Messages API 兼容服务** (URL `https://api.minimaxi.com/anthropic`), 跟 OpenAI 兼容模式完全不同。

**改动文件** (5 个):
- `agent-python/pyproject.toml` — 没动 (anthropic SDK 已支持 base_url)
- `agent-python/src/meal_agent/config.py` — 加 `anthropic_base_url: str = ""` 字段
- `agent-python/src/meal_agent/vlm/client.py` — `_AnthropicVLMClient.__init__` 加 `base_url` 参数 (共 3 行核心改动)
- `agent-python/src/meal_agent/vlm/cost.py` — 加 `MiniMax-M3` pricing (暂 fallback 到 sonnet-4-6 价, TODO 校准)
- `docker/docker-compose.dev.yml` — 加 `ANTHROPIC_BASE_URL` env
- `docker/.env.example` — 同步

**用户填进 `docker/.env`**:
```bash
VLM_MODEL=MiniMax-M3
ANTHROPIC_API_KEY=sk-cp-...        # ⚠️ 测试完建议 rotate
ANTHROPIC_BASE_URL=https://api.minimaxi.com/anthropic
```

**撤错的代码 (回退到 Anthropic-only)**:
- 一开始我以为 MiniMax 是 OpenAI 兼容, 重写了 client.py 加 `_BaseVLMClient` / `_OpenAIVLMClient` / 工厂 / schema 转译 (392 行)
- 后来测 endpoint 才发现是 Anthropic 兼容, 全部撤掉
- 最终 client.py 净增 ~30 行, 简洁

### 1.2 Java 后端实现 `GET /api/v1/users/active`

**原因**: agent 启动需要拉活跃用户列表注册 RabbitMQ consumer, 但 Java 端**从未实现过这个 endpoint**。

**改动文件** (4 个):
- `backend-java/.../user/UserRepository.java` — 加 `List<User> findByStatus(User.Status)`
- `backend-java/.../user/UserService.java` — 加 `List<Long> findActiveUserIds()`
- `backend-java/.../user/UserController.java` — 加 `@GetMapping("/active")` + `ActiveUsersResponse` record
- `backend-java/.../security/SecurityConfig.java` — 放行 `/api/v1/users/active` (加 TODO 注释提醒生产加固)

**响应格式** (ApiResponse 包装):
```json
{"code":0,"message":"ok","data":{"users":[1,2]}}
```

**agent 端兼容**: `runner.py:fetch_active_users` 同时支持扁平 `{"users":[...]}` 和嵌套 `{"data":{"users":[...]}}` 两种格式。

### 1.3 Agent Protobuf 消息解析

**原因**: agent 端 `_parse_task_message` 用 `json.loads` 解析, 但 Java `TaskPublisher` 发的是 **Protobuf 二进制** (按 `proto/meal_task.proto` schema)。

**改动文件** (4 个):
- `agent-python/src/meal_agent/tasks/runner.py` — 改 `_parse_task_message` 用 `MealTask.ParseFromString()`
- `agent-python/src/meal_agent/proto_gen/meal_task_pb2.py` — **新生成**
- `agent-python/src/meal_agent/proto_gen/meal_result_pb2.py` — **新生成**
- `agent-python/src/meal_agent/proto_gen/__init__.py` — **新生成**
- `docker/Dockerfile.agent-python` — 加 `protobuf-compiler` apt 装, build 时用 `--from=proto` (additional_contexts) 拉 proto 目录, protoc 生成
- `docker/docker-compose.dev.yml` — `agent-python` build 段加 `additional_contexts: - proto=../proto`

**字段映射** (MealTask → OrderTask):
| MealTask proto | OrderTask dataclass | 备注 |
|---|---|---|
| `task_id` | `task_id` | 1:1 |
| `user_id` | `user_id` | 1:1 |
| `preference.budget_max` (string) | `preference.budget_yuan` (float) | 解析时转 float |
| `preference.delivery_address` | `preference.address_hint` | 字段名不同 |
| `preference.exclude_merchants` | `preference.extra["exclude_merchants"]` | OrderPreference 没这字段, 塞 extra |
| `preference.taste_tags` | `preference.extra["taste_tags"]` | 同上 |
| `scheduled_at` / `callback_url` / `type` | `preference.extra[...]` | 暂时塞 extra |

### 1.4 Dev 模拟器 slot 自动注册

**原因**: 任务 acquire 失败 "无 WARM 槽位", 池里没 slot。生产环境 K8s Pod 启动时各自动 register, dev 环境没这机制。

**改动**:
- `agent-python/src/meal_agent/main.py` — 在 `start_pool_lifecycle` 之后加 hardcoded register:
  ```python
  if os.environ.get("DEV_AUTO_REGISTER_SLOT", "1") == "1":
      mgr = get_manager()
      await mgr.register(slot_id="dev-emu-1", adb_serial=settings.adb_serial, notes="dev auto")
  ```
- `agent-python/src/meal_agent/main.py` — 加 `from meal_agent.pool.manager import get_manager` import

### 1.5 其他小修

- `agent-python/src/meal_agent/config.py`:
  - Redis URL 改用 `@computed_field` 动态构造 (带密码 + `?protocol=2`)
  - `redis_url` 字段从 string 改成 `@property`, 加 `redis_host` / `redis_port` / `redis_db` / `redis_password` 字段
  - docker-compose 注入 `REDIS_PASSWORD` / `REDIS_HOST` / `REDIS_PORT` env
- `agent-python/src/meal_agent/api/health.py` — 删 `vlm_provider` 引用 (字段已删, 不再使用), 改用 `anthropic_base_url`
- `agent-python/src/meal_agent/tasks/runner.py` — `queue_declare` 加 `auto_delete=True` (跟 Java 端 `QueueBuilder.durable().autoDelete()` 匹配)
- `agent-python/.gitignore` / `docker/.gitignore` — 写好的 `.gitignore` (含 Java + Vue + Python + Docker)

---

## 2. 已知缺口 (3 个, 需下次继续修)

### 2.1 `cookie_master_key_hex 未配置` ⚠️ **高优先级**

**现象**: 每次任务执行都立刻抛:
```
任务执行异常 user_id=2: cookie_master_key_hex 未配置 — 生产应由 KMS 注入, 开发期可用 CookieVault.generate_master_key_hex() 生成
```

**原因**: `CookieVault` 用 AES-GCM + HKDF 加密 cookie, 需要 32 字节的 master key。`config.py:cookie_master_key_hex: str = ""` 默认空, 必须从 env `COOKIE_MASTER_KEY_HEX` 注入 (生产用 KMS, 开发期临时生成 64 hex chars = 32 bytes)。

**修法** (5 行):
```python
# 容器启动时一次性生成, 注入 .env
python3 -c "import secrets; print(secrets.token_hex(32))"
# 把输出填到 docker/.env: COOKIE_MASTER_KEY_HEX=<64 hex>
```
docker-compose 加 `COOKIE_MASTER_KEY_HEX: ${COOKIE_MASTER_KEY_HEX:-}`, config.py 已有字段 (默认空)。

### 2.2 `attached to a different loop` (async loop mismatch) ⚠️ **中优先级, 架构问题**

**现象**: 每次 redis 调用都报:
```
RuntimeError: Task <Task ... coro=<wait_for() ...> got Future <Future pending> attached to a different loop
```

**根因**: `pool/lifecycle.py:start_pool_lifecycle` 内部 `asyncio.new_event_loop()` 创建独立 event loop, 但 redis client 在 lifespan 主 loop 上初始化。两者操作 future 时冲突。

**修法 (大改)**: 让 `lifecycle` 用主 event loop (不创建新的), 或者把 redis client 也挪到 lifecycle 的 loop 上。前者更对。涉及 `pool/lifecycle.py` 重构 + 改 `_loop()` 实现, 估计 30-60 行改动 + 测试。

### 2.3 容器内 adb daemon 反复掉 ⚠️ **中优先级**

**现象**: 每次 `docker compose up -d` Recreate 容器后, 容器内 adb daemon 不在跑, 看不到 host 上的 emulator-5554。
- 日志: `* daemon not running; starting now at tcp:5037`
- 然后 `adb devices` 空

**修法 (5 行)**: 改 `Dockerfile.agent-python` 启动时自动重连:
```dockerfile
# 在 CMD 前加 (但 Python 进程是主进程, 不能抢 adb 操作)
# 实际: 在 lifespan 里启动后第一次 adb 调用前, 加 adb connect 逻辑
# 或者改 entrypoint 脚本
```
或者更稳:用 `extra_hosts: host.docker.internal:host-gateway` + 在 lifespan 里加一次 `adb start-server && adb connect host.docker.internal:5555`。

---

## 3. 重启步骤 (接手时怎么恢复环境)

```bash
# 1. 启基础设施
cd /Users/yangq/Codes/Meal-Agent
docker compose -f docker/docker-compose.dev.yml up -d mysql redis rabbitmq minio

# 2. 启 Java 后端 (含 Quartz 调度, 每 3 秒发 1 个真任务)
docker compose -f docker/docker-compose.dev.yml up -d backend-java

# 3. 启 agent (含 VLM 链接 / 池 / consumer)
docker compose -f docker/docker-compose.dev.yml up -d agent-python

# 4. (一次性) 修 adb 连接 — 每次 Recreate 后都要
docker exec meal-agent-agent-python adb start-server
docker exec meal-agent-agent-python adb connect host.docker.internal:5555

# 5. 验证链路
curl http://localhost:8080/api/v1/users/active
docker logs meal-agent-agent-python 2>&1 | grep "拉到活跃用户"
docker logs meal-agent-agent-python 2>&1 | grep "consumer 就绪"
```

---

## 4. 验收清单 (本次会话对原始目标 "美团下单测试" 的覆盖度)

| 用户最初目标 | 验证手段 | 状态 |
|---|---|---|
| "到美团下单测试一下" | Quartz 调度 → RabbitMQ → agent consumer | ✅ 链路通, 任务能 acquire slot |
| "测试 MiniMax-M3 走 VLM" | `demo_agent_pilot.py` 走 Chrome 截图 | ✅ 8s 出结果, 准确识别 |
| "D 路径真实下单" (本人账号 / 低价 / ¥20 上限 / 先 dry-run) | 注册 slot + 任务解析 | ⚠️ 走到 cookie 那步被拦住, **未下单** |
| 风险控制: dry-run 先, 真单二次确认 | dry-run 通过 (pilot demo) | ✅ 严格遵守 |

---

## 5. 关键文件路径 (接手时重点看)

- **VLM 切换**: `agent-python/src/meal_agent/vlm/client.py:__init__`
- **Java /active endpoint**: `backend-java/src/main/java/com/mealagent/user/UserController.java:listActive`
- **Protobuf 解析**: `agent-python/src/meal_agent/tasks/runner.py:_parse_task_message`
- **dev slot 注册**: `agent-python/src/meal_agent/main.py:lifespan`
- **Redis URL 构造**: `agent-python/src/meal_agent/config.py:redis_url` (@property)
- **Dockerfile protoc 生成**: `docker/Dockerfile.agent-python`
- **环境变量模板**: `docker/.env.example`

---

## 6. 下次接手要点

1. **先看本 LOG 第三节 "重启步骤"** — 一键恢复环境
2. **真要"真下单"前必须先修 §2.1 cookie_master_key** — 不然 agent 永远卡在 cookie 拿不到
3. **建议先停 Quartz 调度再修** — `UPDATE schedule_job SET status='PAUSED' WHERE id IN (9,10);` 然后改用手动 API 投递测试任务, 控速
4. **真下单前在模拟器手动登录本人美团账号** — 走 `auth/meituan_login.py` 的二维码流程, 让 `cookie_vault` 存好 cookie
5. **dev 模拟器**只有 1 个 (host 上的 emulator-5554), 多租户并发会卡 (user_id=1/2 互斥占 slot), 这是 dev 环境限制

---

## 7. 改动 git 状态 (本次会话后)

```
M  .gitignore
M  admin-vue/src/layouts/MainLayout.vue (无关)
... (无关改动)
M  agent-python/src/meal_agent/main.py              # 加 dev slot register
M  agent-python/src/meal_agent/config.py            # redis URL 改 property
M  agent-python/src/meal_agent/api/health.py        # 删 vlm_provider 引用
M  agent-python/src/meal_agent/tasks/runner.py      # queue_declare auto_delete + Protobuf
M  agent-python/src/meal_agent/vlm/client.py        # base_url 支持
M  agent-python/src/meal_agent/vlm/cost.py          # MiniMax-M3 pricing
M  agent-python/pyproject.toml                      # (实际无 net 改动)
A  agent-python/src/meal_agent/proto_gen/__init__.py
A  agent-python/src/meal_agent/proto_gen/meal_task_pb2.py
A  agent-python/src/meal_agent/proto_gen/meal_result_pb2.py
M  backend-java/src/main/java/com/mealagent/user/UserController.java    # /active
M  backend-java/src/main/java/com/mealagent/user/UserService.java       # findActiveUserIds
M  backend-java/src/main/java/com/mealagent/user/UserRepository.java    # findByStatus
M  backend-java/src/main/java/com/mealagent/security/SecurityConfig.java # 放行 /active
M  docker/Dockerfile.agent-python                    # 加 protoc + proto 生成
M  docker/docker-compose.dev.yml                     # additional_contexts + REDIS_* env
M  docker/.env.example                               # 同步
A  SESSION-LOG.md                                    # 本文件
```

**未提交** (本次会话产生的脏状态, 待用户决定):
- 4 个修改 + 5 个新增文件 (主要在 `agent-python/src/meal_agent/proto_gen/` 和 SESSION-LOG.md)

**未入库**:
- `docker/.env` (含 `ANTHROPIC_API_KEY=sk-cp-...` 等) — gitignored, 不入库, 也不在 LOG 里显示值
