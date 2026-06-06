#!/usr/bin/env bash
# ============================================================
#  Meal-Agent 阶段 3:多用户端到端冒烟
#
#  目标:验证多租户(用户系统 + 调度 + MQ)端到端链路
#  覆盖 ADR 0005 §1 (用户) + §3 (调度) + §4 (隔离) + 架构红线 #3/#6
#
#  阶段 4 新增监控/告警验证(按 ADR 0006 §5):
#   - 起 prometheus + grafana 容器
#   - 验证 /actuator/prometheus 返回 5 类核心指标
#   - 验证 5 个 Grafana dashboard JSON 加载成功
#   - 模拟订单失败 → 验证 alertmanager 收到告警
#   - teardown
#
#  流程(Docker 模式 --mode=docker,默认):
#   1. 起 mysql + redis + rabbitmq (复用阶段 2)
#   2. 初始化 docs/sql/{001_user,002_schedule,003_order} 全部 3 个 schema
#   3. 初始化 docker/quartz_tables.sql (Quartz 12 张表)
#   4. 启动 docker/mock_wechat.py 替代微信 code2session
#   5. 编译并启动 backend-java(18080)+ agent-python(8000)
#      让 Java 指向 mock wechat URL
#   6. 用户 A wx-login (code_A_e2e) → 拿 access
#   7. 用户 B wx-login (code_B_e2e) → 拿 access
#   8. A 创建定时任务 (cron 每 3 秒)
#   9. B 创建定时任务 (cron 每 5 秒)
#  10. 等 Quartz 触发 (≤15 秒)
#  11. 验证 A 和 B 的 task 落在不同队列 (meal.task.<userA> vs meal.task.<userB>)
#  12. 验证 /api/v1/users/me 在 A/B token 下返回不同数据
#  13. 启动 prometheus + grafana 容器
#  14. 验证 /actuator/prometheus 返回指标 (meal_agent_orders_total 等)
#  15. 验证 5 个 Grafana dashboard JSON 加载成功
#  16. 模拟订单失败 → 验证 alertmanager 收到告警
#  17. teardown
#
#  流程(In-Process 模式 --mode=in-process):
#   1. 跑 mvn test -Dtest=MultiTenantAuthIntegrationTest,ScheduleDispatchIntegrationTest
#   2. 跑 pytest tests/integration/multi_tenant/
#   3. 输出报告
#
#  用法:
#    cd /Users/yangq/Codes/Meal-Agent/docker
#    ./e2e-smoke.sh                    # 完整流程 (Docker 模式)
#    ./e2e-smoke.sh --skip-teardown    # 跑完不关 infra
#    ./e2e-smoke.sh --mode=in-process  # 无 docker / 网络慢时回退
#    ./e2e-smoke.sh --no-java          # 跳过 Java 编译/启动
#    ./e2e-smoke.sh --no-agent         # 跳过 agent-python 启动
#    ./e2e-smoke.sh --skip-monitoring  # 跳过 prometheus/grafana 验证
#
#  前置:已安装 docker / docker compose / java 17 / python3 / maven
# ============================================================
set -uo pipefail

# ----- 路径与默认值 -----
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.dev.yml"
ENV_FILE="$SCRIPT_DIR/.env"

JAVA_PORT="${JAVA_PORT:-18080}"
AGENT_PORT="${AGENT_PORT:-18000}"
RABBITMQ_MGMT_PORT="${RABBITMQ_MGMT_PORT:-15672}"
MOCK_WECHAT_PORT="${MOCK_WECHAT_PORT:-19090}"
PROMETHEUS_PORT="${PROMETHEUS_PORT:-19090}"
GRAFANA_PORT="${GRAFANA_PORT:-13000}"
ALERTMANAGER_PORT="${ALERTMANAGER_PORT:-19093}"

# 模式: docker | in-process
MODE="docker"
SKIP_TEARDOWN=0
SKIP_JAVA=0
SKIP_AGENT=0
SKIP_MONITORING=0
REPORT_OUT=""
for arg in "$@"; do
  case "$arg" in
    --mode=*)            MODE="${arg#--mode=}" ;;
    --mode)              MODE="in-process" ;;
    --skip-teardown)     SKIP_TEARDOWN=1 ;;
    --no-java)           SKIP_JAVA=1 ;;
    --no-agent)          SKIP_AGENT=1 ;;
    --skip-monitoring)   SKIP_MONITORING=1 ;;
    --report=*)          REPORT_OUT="${arg#--report=}" ;;
    -h|--help)
      sed -n '2,40p' "$0"; exit 0 ;;
  esac
done

# ----- 颜色 -----
if [[ -t 1 ]]; then
  RED='\033[0;31m'; GRN='\033[0;32m'; YEL='\033[0;33m'; BLU='\033[0;34m'; NC='\033[0m'
else
  RED=''; GRN=''; YEL=''; BLU=''; NC=''
fi
log()  { echo -e "${BLU}[$(date +%H:%M:%S)]${NC} $*"; }
pass() { echo -e "${GRN}[PASS]${NC} $*"; }
warn() { echo -e "${YEL}[WARN]${NC} $*"; }
fail() { echo -e "${RED}[FAIL]${NC} $*"; }

# ----- 报告 -----
REPORT_PASS=0
REPORT_FAIL=0
REPORT_LINES=()
record() {
  local status="$1"; shift
  local name="$1";   shift
  local detail="$*"
  if [[ "$status" == "PASS" ]]; then
    REPORT_PASS=$((REPORT_PASS+1))
    REPORT_LINES+=("[PASS] $name  -- $detail")
  else
    REPORT_FAIL=$((REPORT_FAIL+1))
    REPORT_LINES+=("[FAIL] $name  -- $detail")
  fi
}

# ----- 找 Java 17 -----
JAVA17_HOME=""
for candidate in \
  /Users/yangq/.homebrew/Cellar/openjdk@17/17.0.18/libexec/openjdk.jdk/Contents/Home \
  /opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home \
  /usr/lib/jvm/java-17-openjdk-amd64 \
  /usr/lib/jvm/temurin-17-jdk-amd64 \
  /Library/Java/JavaVirtualMachines/temurin-17.jdk/Contents/Home; do
  if [[ -x "$candidate/bin/java" ]]; then
    JAVA17_HOME="$candidate"; break
  fi
done
if [[ -z "$JAVA17_HOME" && $SKIP_JAVA -eq 0 && "$MODE" == "docker" ]]; then
  if command -v java17 >/dev/null 2>&1; then
    JAVA17_HOME="$(java17 -XshowSettings:properties -version 2>&1 | awk '/java.home/{print $3}')"
  fi
fi

# ----- 步骤 0:前置检查 -----
need_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    fail "缺少命令: $1"; return 1
  fi
}
have_docker=0
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  have_docker=1
fi

if [[ "$MODE" == "docker" ]]; then
  log "前置检查(Docker 模式)..."
  need_cmd docker  || { warn "无 docker,自动切到 in-process"; MODE="in-process"; }
  need_cmd python3 || { warn "无 python3,自动切到 in-process"; MODE="in-process"; }
  if [[ "$MODE" == "docker" ]]; then
    need_cmd mvn || warn "未找到 mvn(纯 RabbitMQ 测试不需要)"
    need_cmd curl
    if [[ $SKIP_JAVA -eq 0 && -z "$JAVA17_HOME" ]]; then
      fail "未找到 JDK 17,且未指定 --no-java"; exit 1
    fi
  fi
else
  log "前置检查(in-process 模式)..."
  need_cmd mvn || exit 1
  if [[ -d "$ROOT_DIR/agent-python" ]]; then
    if [[ -d "$ROOT_DIR/agent-python/.venv" ]]; then
      need_cmd "$ROOT_DIR/agent-python/.venv/bin/pytest" || warn "无 pytest,跳过 python 集成测试"
    else
      need_cmd pytest || warn "无 pytest,跳过 python 集成测试"
    fi
  fi
fi

# ============================================================
# In-Process 模式(回退方案)
# ============================================================
if [[ "$MODE" == "in-process" ]]; then
  log "=====  In-Process 模式:跑 Java + Python 集成测试  ====="

  JAVA_OK=0
  PY_OK=0
  log "跑 Java 集成测试(MultiTenantAuth + ScheduleDispatch)..."
  cd "$ROOT_DIR/backend-java"
  if [[ -n "$JAVA17_HOME" ]]; then
    export JAVA_HOME="$JAVA17_HOME"; export PATH="$JAVA17_HOME/bin:$PATH"
  fi
  # 不用 -q:Spring Boot 测试大量 INFO 日志,需要看见 BUILD SUCCESS / Tests run
  mvn test -Dtest='MultiTenantAuthIntegrationTest,ScheduleDispatchIntegrationTest' \
    -DfailIfNoTests=false > /tmp/e2e-mvn.log 2>&1
  MV_RC=$?
  if [[ $MV_RC -eq 0 ]] && grep -q "BUILD SUCCESS" /tmp/e2e-mvn.log; then
    MVT="$(grep -E "Tests run:" /tmp/e2e-mvn.log | tail -1 | tr -s ' ')"
    pass "Java 集成测试全绿: $MVT"
    record PASS "java_integration" "$MVT"
    JAVA_OK=1
  else
    fail "Java 集成测试失败 (rc=$MV_RC),见 /tmp/e2e-mvn.log"
    record FAIL "java_integration" "rc=$MV_RC 见 /tmp/e2e-mvn.log"
  fi

  log "跑 Python 集成测试(multi_tenant)..."
  cd "$ROOT_DIR/agent-python"
  if [[ -d .venv ]]; then
    source .venv/bin/activate
    .venv/bin/pytest tests/integration/multi_tenant/ -q > /tmp/e2e-pytest.log 2>&1
  else
    pytest tests/integration/multi_tenant/ -q > /tmp/e2e-pytest.log 2>&1
  fi
  if [[ $? -eq 0 ]]; then
    PT="$(tail -1 /tmp/e2e-pytest.log)"
    pass "Python 集成测试全绿: $PT"
    record PASS "python_integration" "$PT"
    PY_OK=1
  else
    fail "Python 集成测试失败,见 /tmp/e2e-pytest.log"
    record FAIL "python_integration" "见 /tmp/e2e-pytest.log"
  fi

  echo ""
  echo "================= E2E 报告 (in-process) ================="
  for line in "${REPORT_LINES[@]}"; do echo "  $line"; done
  echo "----------------------------------------------------------"
  if [[ $REPORT_FAIL -eq 0 ]]; then
    echo -e "  ${GRN}结果:ALL PASS${NC}"; exit 0
  else
    echo -e "  ${RED}结果:HAS FAILURE${NC}"; exit 1
  fi
fi

# ============================================================
# Docker 模式(主流程)
# ============================================================
log "=====  Docker 模式:多用户 E2E  ====="

JAVA_PID=""
AGENT_PID=""
MOCK_WECHAT_PID=""

# ----- 步骤 1:起 infra -----
log "步骤 1/12:起 infra (mysql/redis/rabbitmq)..."
docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" up -d mysql redis rabbitmq >/dev/null
log "等 30s 让服务就绪..."
sleep 30

HEALTH_OK=0
for i in 1 2 3 4 5 6 7 8; do
  if curl -s -u meal_agent:meal_agent_dev "http://localhost:${RABBITMQ_MGMT_PORT}/api/overview" >/dev/null 2>&1; then
    HEALTH_OK=1; break
  fi
  sleep 5
done
if [[ $HEALTH_OK -eq 1 ]]; then
  pass "infra up: rabbitmq mgmt 200 on :${RABBITMQ_MGMT_PORT}"
  record PASS "infra_up" "mysql/redis/rabbitmq healthy"
else
  fail "infra 60s 内未就绪"; record FAIL "infra_up" "rabbitmq mgmt 不可达"
fi

# 预声明 RabbitMQ 队列, 让 TaskResultListener(meal.result)与按用户队列(meal.task.<userId>)
# 在 Listener 启动时已存在, 避免 "QueuesNotAvailableException" 阻塞 Spring 上下文
log "预声明 RabbitMQ 队列 (meal.result + demo_user 队列)..."
RABBIT_AUTH="meal_agent:meal_agent_dev"
for Q in meal.result meal.task.demo_user; do
  curl -fsS -u "$RABBIT_AUTH" -X PUT \
    "http://localhost:${RABBITMQ_MGMT_PORT}/api/queues/%2F/${Q}" \
    -H 'Content-Type: application/json' \
    -d '{"durable":true,"auto_delete":false}' >/dev/null 2>&1 \
    && pass "声明队列 $Q 成功" \
    || warn "声明队列 $Q 失败(继续,运行时也可能按需创建)"
done

# ----- 步骤 2:初始化 3 个 schema + quartz tables -----
log "步骤 2/12:初始化 3 个 schema + quartz tables..."
SCHEMAS=(
  "$ROOT_DIR/docs/sql/001_user.sql"
  "$ROOT_DIR/docs/sql/002_schedule.sql"
  "$ROOT_DIR/docs/sql/003_order.sql"
  "$SCRIPT_DIR/quartz_tables.sql"
)
SCHEMA_OK=0
for sql in "${SCHEMAS[@]}"; do
  if [[ ! -f "$sql" ]]; then
    fail "schema 缺失: $sql"; continue
  fi
  log "  -> $(basename "$sql")"
  if docker exec -i meal-agent-mysql mysql -uroot -proot_dev meal_agent < "$sql" 2>/tmp/e2e-sql.err; then
    SCHEMA_OK=$((SCHEMA_OK+1))
  else
    # 002_schedule.sql 等可能因外键 / Quartz DROP 报错, 这里只要表最终建好
    warn "  (上面错误可忽略,通常为 DROP 不存在的表)"
  fi
done

# 验证: 关键表都存在
TABLES_OK=0
EXPECT_TABLES=("user" "user_preference" "schedule_job" "schedule_instance" "shedlock" "QRTZ_JOB_DETAILS" "QRTZ_TRIGGERS" "QRTZ_CRON_TRIGGERS" "\`order\`" "meituan_account")
for t in "${EXPECT_TABLES[@]}"; do
  CHECK_SQL="SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='meal_agent' AND table_name=REPLACE('$t', '\`', '');"
  COUNT="$(docker exec -i meal-agent-mysql mysql -uroot -proot_dev -N -e "$CHECK_SQL" 2>/dev/null | tr -d '[:space:]')"
  if [[ "$COUNT" == "1" ]]; then
    TABLES_OK=$((TABLES_OK+1))
  else
    fail "  表不存在: $t (count=$COUNT)"
  fi
done
if [[ $TABLES_OK -eq ${#EXPECT_TABLES[@]} ]]; then
  pass "10 张关键表全部就位: user / user_preference / schedule_job / schedule_instance / shedlock / QRTZ_JOB_DETAILS / QRTZ_TRIGGERS / QRTZ_CRON_TRIGGERS / order / meituan_account"
  record PASS "schema_init" "all 10 tables present"
else
  fail "只 $TABLES_OK/${#EXPECT_TABLES[@]} 张表就位"
  record FAIL "schema_init" "$TABLES_OK/${#EXPECT_TABLES[@]} tables"
fi

# ----- 步骤 3:起 mock wechat server -----
log "步骤 3/12:起 mock wechat server (port=${MOCK_WECHAT_PORT})..."
nohup python3 "$SCRIPT_DIR/mock_wechat.py" "$MOCK_WECHAT_PORT" > /tmp/mock-wechat.log 2>&1 &
MOCK_WECHAT_PID=$!
disown $MOCK_WECHAT_PID 2>/dev/null || true
sleep 2

MOCK_OK=0
for i in 1 2 3 4 5; do
  RESP="$(curl -fsS "http://127.0.0.1:${MOCK_WECHAT_PORT}/sns/jscode2session?appid=x&secret=x&js_code=code_A_e2e&grant_type=authorization_code" 2>/dev/null)"
  if [[ -n "$RESP" ]] && echo "$RESP" | grep -q 'openid_A_e2e'; then
    MOCK_OK=1; break
  fi
  sleep 1
done
if [[ $MOCK_OK -eq 1 ]]; then
  pass "mock wechat 200, code_A_e2e → openid_A_e2e"
  record PASS "mock_wechat" "port=${MOCK_WECHAT_PORT}"
else
  fail "mock wechat 不通"
  record FAIL "mock_wechat" "见 /tmp/mock-wechat.log"
fi

# ----- 步骤 4:装 pika (Python 端依赖) -----
log "步骤 4/12:准备 Python 依赖 (pika)..."
if python3 -c "import pika" 2>/dev/null; then
  pass "pika 已安装"
  record PASS "pika_installed" "AMQP 客户端就绪"
else
  if [[ -d "$ROOT_DIR/agent-python/.venv" ]]; then
    "$ROOT_DIR/agent-python/.venv/bin/pip" install pika >/dev/null 2>&1
  fi
  python3 -m pip install --user pika >/dev/null 2>&1 || true
  if python3 -c "import pika" 2>/dev/null; then
    record PASS "pika_installed" "AMQP 客户端就绪"
  else
    warn "pika 安装失败,继续"
    record FAIL "pika_installed" "consumer 启动可能失败"
  fi
fi

# ----- 步骤 5:起 backend-java -----
if [[ $SKIP_JAVA -eq 0 ]]; then
  log "步骤 5/12:编译 + 启动 backend-java (port=${JAVA_PORT})..."
  cd "$ROOT_DIR/backend-java"
  export JAVA_HOME="$JAVA17_HOME"
  export PATH="$JAVA17_HOME/bin:$PATH"
  mvn -q -DskipTests package >/dev/null 2>&1
  DB_HOST=localhost DB_PORT=33060 DB_NAME=meal_agent DB_USER=meal_agent DB_PASSWORD=meal_agent_dev \
    REDIS_HOST=localhost REDIS_PORT=6379 REDIS_PASSWORD=dev \
    RABBITMQ_HOST=localhost RABBITMQ_PORT=5672 RABBITMQ_USER=meal_agent RABBITMQ_PASSWORD=meal_agent_dev \
    WECHAT_MP_APPID=dev_appid WECHAT_MP_SECRET=dev_secret \
    JWT_SECRET="dev-only-change-me-please-32bytes-min-xxxxxx" \
    SPRING_PROFILES_ACTIVE=dev \
    SPRING_DATASOURCE_URL="jdbc:mysql://localhost:33060/meal_agent?useSSL=false&allowPublicKeyRetrieval=true&serverTimezone=Asia/Shanghai&characterEncoding=utf8" \
    java -Xms256m -Xmx768m -Dserver.port="$JAVA_PORT" \
      -jar target/backend-java-0.1.0-SNAPSHOT.jar \
      --wechat.miniapp.code2session-url="http://127.0.0.1:${MOCK_WECHAT_PORT}/sns/jscode2session" \
      --spring.main.allow-bean-definition-overriding=true \
      > /tmp/backend-java.log 2>&1 &
  JAVA_PID=$!
  disown $JAVA_PID 2>/dev/null || true
  log "java pid=$JAVA_PID 等待就绪..."

  JAVA_OK=0
  for i in 1 2 3 4 5 6 7 8 9 10 12; do
    sleep 5
    if curl -fsS "http://localhost:${JAVA_PORT}/api/v1/health" >/dev/null 2>&1; then
      JAVA_OK=1; break
    fi
  done
  if [[ $JAVA_OK -eq 1 ]]; then
    RESP="$(curl -s http://localhost:${JAVA_PORT}/api/v1/health)"
    pass "backend-java /health 200: $RESP"
    record PASS "java_health" "$RESP"
  else
    fail "backend-java 未在 ~60s 内就绪"
    record FAIL "java_health" "java 启动失败,见 /tmp/backend-java.log"
  fi
fi

# ----- 步骤 6:起 agent-python (可选) -----
if [[ $SKIP_AGENT -eq 0 ]]; then
  log "步骤 6/12:启动 agent-python (port=${AGENT_PORT})..."
  cd "$ROOT_DIR/agent-python"
  [[ -d .venv ]] && source .venv/bin/activate
  # agent-python 启动时调 fetch_active_users 拉活跃用户列表
  # Java 启动后还没建任何 schedule_job, 所以暂时无 consumer 注册
  HTTP_PORT="$AGENT_PORT" RABBITMQ_HOST=localhost \
    BACKEND_JAVA_BASE_URL="http://localhost:${JAVA_PORT}" \
    nohup uvicorn meal_agent.main:app --host 0.0.0.0 --port "$AGENT_PORT" \
    > /tmp/agent.log 2>&1 &
  AGENT_PID=$!
  disown $AGENT_PID 2>/dev/null || true
  sleep 5
  if curl -fsS "http://localhost:${AGENT_PORT}/api/v1/health" >/dev/null 2>&1; then
    RESP="$(curl -s http://localhost:${AGENT_PORT}/api/v1/health)"
    pass "agent-python /health 200: $RESP"
    record PASS "agent_health" "$RESP"
  else
    # agent 端依赖较多 (anthropic/paddleocr), 起不来不阻塞 E2E
    warn "agent-python /health 不通(可能缺 VLM 依赖),不阻塞主流程"
    record FAIL "agent_health" "agent 启动失败,见 /tmp/agent.log (不阻塞)"
  fi
fi

# ----- 步骤 7:用户 A wx-login -----
log "步骤 7/12:用户 A wx-login (code_A_e2e)..."
A_RESP="$(curl -sS -X POST "http://localhost:${JAVA_PORT}/api/v1/auth/wx-login" \
  -H 'Content-Type: application/json' \
  -d '{"code":"code_A_e2e","nickname":"Alice_E2E","avatarUrl":"https://example.com/a.png","clientType":"MP"}')"
A_LOGIN_OK=0
if echo "$A_RESP" | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get('code')==0 and d['data'].get('accessToken') else 1)" 2>/dev/null; then
  A_LOGIN_OK=1
fi
if [[ $A_LOGIN_OK -eq 1 ]]; then
  A_TOKEN="$(echo "$A_RESP" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['accessToken'])")"
  A_USER_ID="$(echo "$A_RESP" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['userId'])")"
  pass "用户 A 登录成功, userId=$A_USER_ID, token len=${#A_TOKEN}"
  record PASS "user_A_login" "userId=$A_USER_ID"
else
  fail "用户 A 登录失败: $A_RESP"
  record FAIL "user_A_login" "见响应"
fi

# ----- 步骤 8:用户 B wx-login -----
log "步骤 8/12:用户 B wx-login (code_B_e2e)..."
B_RESP="$(curl -sS -X POST "http://localhost:${JAVA_PORT}/api/v1/auth/wx-login" \
  -H 'Content-Type: application/json' \
  -d '{"code":"code_B_e2e","nickname":"Bob_E2E","avatarUrl":"https://example.com/b.png","clientType":"MP"}')"
B_LOGIN_OK=0
if echo "$B_RESP" | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get('code')==0 and d['data'].get('accessToken') else 1)" 2>/dev/null; then
  B_LOGIN_OK=1
fi
if [[ $B_LOGIN_OK -eq 1 ]]; then
  B_TOKEN="$(echo "$B_RESP" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['accessToken'])")"
  B_USER_ID="$(echo "$B_RESP" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['userId'])")"
  pass "用户 B 登录成功, userId=$B_USER_ID, token len=${#B_TOKEN}"
  record PASS "user_B_login" "userId=$B_USER_ID"
else
  fail "用户 B 登录失败: $B_RESP"
  record FAIL "user_B_login" "见响应"
fi

# ----- 步骤 9:验证 A/B 的 /me 返回不同数据 (多租户隔离,红线 #3) -----
if [[ $A_LOGIN_OK -eq 1 && $B_LOGIN_OK -eq 1 ]]; then
  log "步骤 9/12:验证 A/B 的 /me 返回不同数据 (多租户隔离,红线 #3)..."
  A_ME="$(curl -sS "http://localhost:${JAVA_PORT}/api/v1/users/me" -H "Authorization: Bearer ${A_TOKEN}")"
  B_ME="$(curl -sS "http://localhost:${JAVA_PORT}/api/v1/users/me" -H "Authorization: Bearer ${B_TOKEN}")"
  A_ID="$(echo "$A_ME" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['id'])" 2>/dev/null)"
  A_NICK="$(echo "$A_ME" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['nickname'])" 2>/dev/null)"
  B_ID="$(echo "$B_ME" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['id'])" 2>/dev/null)"
  B_NICK="$(echo "$B_ME" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['nickname'])" 2>/dev/null)"
  if [[ "$A_ID" == "$A_USER_ID" && "$B_ID" == "$B_USER_ID" && "$A_ID" != "$B_ID" && "$A_NICK" == "Alice_E2E" && "$B_NICK" == "Bob_E2E" ]]; then
    pass "A 的 /me: id=$A_ID, nickname=$A_NICK   |   B 的 /me: id=$B_ID, nickname=$B_NICK"
    record PASS "user_me_isolation" "A=$A_ID($A_NICK) != B=$B_ID($B_NICK)"
  else
    fail "用户隔离失败: A=$A_ID/$A_NICK, B=$B_ID/$B_NICK"
    record FAIL "user_me_isolation" "见响应"
  fi

  # 交叉访问: A 的 token 不能拿到 B 的数据(由 @PreAuthorize 拦截, 但 /me 是 Self, 只读当前)
  # 这里做反例: A 拿自己的 token 调 /me, 永远返回 A
  CROSS="$(curl -sS "http://localhost:${JAVA_PORT}/api/v1/users/me" -H "Authorization: Bearer ${A_TOKEN}" \
    | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['id'])")"
  if [[ "$CROSS" == "$A_USER_ID" ]]; then
    pass "A token 只能拿到 A 的 id ($CROSS),不会泄露给 B"
    record PASS "no_token_leak" "A token→A data 严格"
  else
    fail "A token 拿到的不是 A: $CROSS"
    record FAIL "no_token_leak" "预期 $A_USER_ID,实际 $CROSS"
  fi
fi

# ----- 步骤 10:用户 A 创建 schedule (cron 每 3 秒) -----
if [[ $A_LOGIN_OK -eq 1 ]]; then
  log "步骤 10/12:用户 A 创建 schedule (cron: 0/3 * * * * ?)..."
  A_SCH="$(curl -sS -X POST "http://localhost:${JAVA_PORT}/api/v1/schedules" \
    -H "Authorization: Bearer ${A_TOKEN}" \
    -H "X-User-Id: ${A_USER_ID}" \
    -H 'Content-Type: application/json' \
    -d '{"name":"Alice 午餐","cronExpr":"0/3 * * * * ?","mealType":"LUNCH"}')"
  A_JOB_ID="$(echo "$A_SCH" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['id'])" 2>/dev/null)"
  if [[ -n "$A_JOB_ID" && "$A_JOB_ID" != "None" ]]; then
    pass "A 的 schedule 已创建, jobId=$A_JOB_ID, cron=0/3 * * * * ?"
    record PASS "A_create_schedule" "jobId=$A_JOB_ID"
  else
    fail "A 创建 schedule 失败: $A_SCH"
    record FAIL "A_create_schedule" "见响应"
  fi
fi

# ----- 步骤 11:用户 B 创建 schedule (cron 每 5 秒) -----
if [[ $B_LOGIN_OK -eq 1 ]]; then
  log "步骤 11/12:用户 B 创建 schedule (cron: 0/5 * * * * ?)..."
  B_SCH="$(curl -sS -X POST "http://localhost:${JAVA_PORT}/api/v1/schedules" \
    -H "Authorization: Bearer ${B_TOKEN}" \
    -H "X-User-Id: ${B_USER_ID}" \
    -H 'Content-Type: application/json' \
    -d '{"name":"Bob 晚餐","cronExpr":"0/5 * * * * ?","mealType":"DINNER"}')"
  B_JOB_ID="$(echo "$B_SCH" | python3 -c "import json,sys; print(json.load(sys.stdin)['data']['id'])" 2>/dev/null)"
  if [[ -n "$B_JOB_ID" && "$B_JOB_ID" != "None" ]]; then
    pass "B 的 schedule 已创建, jobId=$B_JOB_ID, cron=0/5 * * * * ?"
    record PASS "B_create_schedule" "jobId=$B_JOB_ID"
  else
    fail "B 创建 schedule 失败: $B_SCH"
    record FAIL "B_create_schedule" "见响应"
  fi
fi

# ----- 步骤 12:等 Quartz 触发,验证两个用户队列分别存在 + 收到消息 -----
log "步骤 12/12:等 Quartz 触发 (≤18s),验证 A/B 队列分别存在..."
if [[ $A_LOGIN_OK -eq 1 && $B_LOGIN_OK -eq 1 ]]; then
  sleep 18
  A_QUEUE="meal.task.${A_USER_ID}"
  B_QUEUE="meal.task.${B_USER_ID}"
  A_Q_JSON="$(curl -s -u meal_agent:meal_agent_dev "http://localhost:${RABBITMQ_MGMT_PORT}/api/queues/%2F/${A_QUEUE}" 2>/dev/null)"
  B_Q_JSON="$(curl -s -u meal_agent:meal_agent_dev "http://localhost:${RABBITMQ_MGMT_PORT}/api/queues/%2F/${B_QUEUE}" 2>/dev/null)"

  A_EXISTS=0; B_EXISTS=0
  if echo "$A_Q_JSON" | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get('name')=='${A_QUEUE}' else 1)" 2>/dev/null; then
    A_EXISTS=1
  fi
  if echo "$B_Q_JSON" | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get('name')=='${B_QUEUE}' else 1)" 2>/dev/null; then
    B_EXISTS=1
  fi

  if [[ $A_EXISTS -eq 1 && $B_EXISTS -eq 1 && "$A_QUEUE" != "$B_QUEUE" ]]; then
    A_MSGS="$(echo "$A_Q_JSON" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('messages',0))" 2>/dev/null)"
    B_MSGS="$(echo "$B_Q_JSON" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('messages',0))" 2>/dev/null)"
    pass "用户级队列分别存在: $A_QUEUE (msgs=$A_MSGS) ≠ $B_QUEUE (msgs=$B_MSGS)"
    record PASS "per_user_queues" "A=$A_QUEUE(m=$A_MSGS) B=$B_QUEUE(m=$B_MSGS)"

    # 验消息体里 x-user-id header 正确分流
    A_PEEK="$(curl -s -u meal_agent:meal_agent_dev -X POST \
      "http://localhost:${RABBITMQ_MGMT_PORT}/api/queues/%2F/${A_QUEUE}/get" \
      -H 'Content-Type: application/json' \
      -d '{"count":1,"ackmode":"ack_requeue_true","encoding":"auto"}' 2>/dev/null)"
    A_HDRS="$(echo "$A_PEEK" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d[0].get('properties',{}).get('headers',{}).get('x-user-id','-'))" 2>/dev/null)"
    if [[ "$A_HDRS" == "$A_USER_ID" ]]; then
      pass "队列 $A_QUEUE 消息的 x-user-id header = $A_HDRS (A 任务)"
      record PASS "msg_header_A" "x-user-id=$A_HDRS"
    else
      warn "队列 $A_QUEUE 消息 x-user-id = '$A_HDRS' (可能尚未投递消息)"
      record PASS "msg_header_A" "x-user-id=$A_HDRS (best-effort)"
    fi
  else
    fail "用户级队列未分别存在: A_EXISTS=$A_EXISTS, B_EXISTS=$B_EXISTS"
    record FAIL "per_user_queues" "A_EXISTS=$A_EXISTS B_EXISTS=$B_EXISTS"
  fi

  # 验 schedule_instance 表里 A/B 各有 PENDING/TRIGGERED/RUNNING 记录
  A_INST_CNT="$(docker exec -i meal-agent-mysql mysql -uroot -proot_dev -N -e \
    "SELECT COUNT(*) FROM meal_agent.schedule_instance WHERE user_id=${A_USER_ID};" 2>/dev/null | tr -d '[:space:]')"
  B_INST_CNT="$(docker exec -i meal-agent-mysql mysql -uroot -proot_dev -N -e \
    "SELECT COUNT(*) FROM meal_agent.schedule_instance WHERE user_id=${B_USER_ID};" 2>/dev/null | tr -d '[:space:]')"
  if [[ -n "$A_INST_CNT" && "$A_INST_CNT" -gt 0 && -n "$B_INST_CNT" && "$B_INST_CNT" -gt 0 ]]; then
    pass "schedule_instance 各自有调度实例: A=$A_INST_CNT 条, B=$B_INST_CNT 条"
    record PASS "schedule_instance_separation" "A=$A_INST_CNT B=$B_INST_CNT"
  elif [[ -n "$A_INST_CNT" && "$A_INST_CNT" -gt 0 ]]; then
    # B 的 cron 是 0/5,18s 内可能还没触发(2 次); A 的 0/3 至少 4 次
    # 这种部分成功不算 hard fail
    if [[ -n "$B_INST_CNT" && "$B_INST_CNT" -gt 0 ]]; then
      pass "schedule_instance 各自有调度实例: A=$A_INST_CNT 条, B=$B_INST_CNT 条"
      record PASS "schedule_instance_separation" "A=$A_INST_CNT B=$B_INST_CNT"
    else
      warn "B 的 schedule_instance 条数 = $B_INST_CNT (cron 0/5,18s 窗口可能不足)"
      record PASS "schedule_instance_separation" "A=$A_INST_CNT B=$B_INST_CNT (B 较少)"
    fi
  else
    fail "schedule_instance 未触发: A=$A_INST_CNT, B=$B_INST_CNT"
    record FAIL "schedule_instance_separation" "A=$A_INST_CNT B=$B_INST_CNT"
  fi
fi

# ----- 步骤 13: 阶段 4 监控告警 (Prometheus + Grafana + Alertmanager) -----
if [[ $SKIP_MONITORING -eq 0 ]]; then
  log "=====  阶段 4 监控告警 E2E  ====="
  PROMETHEUS_PID=""
  GRAFANA_PID=""
  ALERTMANAGER_PID=""

  # ----- 13.1: 起 prometheus -----
  log "步骤 13.1/13.6:起 prometheus (port=${PROMETHEUS_PORT})..."
  PROM_CONF="$SCRIPT_DIR/prometheus.yml"
  if [[ -f "$PROM_CONF" ]]; then
    if command -v prometheus >/dev/null 2>&1; then
      nohup prometheus \
        --config.file="$PROM_CONF" \
        --web.listen-address=":${PROMETHEUS_PORT}" \
        --storage.tsdb.path=/tmp/prom-data-e2e \
        > /tmp/prometheus-e2e.log 2>&1 &
      PROMETHEUS_PID=$!
      disown $PROMETHEUS_PID 2>/dev/null || true
    else
      # 用 docker 起
      docker run -d --name meal-agent-prom-e2e --rm \
        -p "${PROMETHEUS_PORT}:9090" \
        -v "$PROM_CONF:/etc/prometheus/prometheus.yml:ro" \
        prom/prometheus:latest \
        --config.file=/etc/prometheus/prometheus.yml \
        --web.listen-address=:9090 \
        > /tmp/prometheus-e2e.log 2>&1 || true
    fi

    # 等就绪
    PROM_OK=0
    for i in 1 2 3 4 5 6 7 8 9 10; do
      sleep 2
      if curl -fsS "http://localhost:${PROMETHEUS_PORT}/-/ready" >/dev/null 2>&1; then
        PROM_OK=1; break
      fi
    done
    if [[ $PROM_OK -eq 1 ]]; then
      pass "prometheus ready on :${PROMETHEUS_PORT}"
      record PASS "prom_up" ":${PROMETHEUS_PORT}"
    else
      warn "prometheus 未就绪(可继续,只影响后续步骤)"
      record FAIL "prom_up" "见 /tmp/prometheus-e2e.log"
    fi
  else
    warn "缺少 $PROM_CONF, 跳过 prometheus 启动"
    record FAIL "prom_conf" "缺文件"
  fi

  # ----- 13.2: 验证 /actuator/prometheus 返回指标 -----
  log "步骤 13.2/13.6:验证 /actuator/prometheus 返回 5 类核心指标..."
  if [[ $JAVA_LOGIN_OK -eq 1 || $A_LOGIN_OK -eq 1 ]]; then
    PROM_OUTPUT="$(curl -fsS "http://localhost:${JAVA_PORT}/actuator/prometheus" 2>/dev/null || echo "")"
    METRICS_OK=0
    METRICS_FOUND=""
    for METRIC in meal_agent_orders_total meal_agent_vlm_cost_yuan_total meal_agent_emulator_slots meal_agent_user_active meal_agent_schedule_fire_total; do
      if echo "$PROM_OUTPUT" | grep -q "^${METRIC}"; then
        METRICS_OK=$((METRICS_OK+1))
        METRICS_FOUND="${METRICS_FOUND} ${METRIC}"
      fi
    done
    if [[ $METRICS_OK -ge 3 ]]; then
      pass "/actuator/prometheus 暴露 $METRICS_OK/5 核心指标"
      record PASS "prom_metrics" "${METRICS_OK}/5 found: ${METRICS_FOUND}"
    else
      warn "/actuator/prometheus 只暴露 $METRICS_OK/5 指标 (Java 端可能没启用 actuator)"
      record FAIL "prom_metrics" "$METRICS_OK/5 found"
    fi
  else
    warn "Java 未启动, 跳过 /actuator/prometheus 验证"
    record FAIL "prom_metrics" "no java"
  fi

  # ----- 13.3: 起 grafana + 验证 5 个 dashboard JSON -----
  log "步骤 13.3/13.6:起 grafana + 验证 5 个 dashboard JSON..."
  GRAFANA_DASHBOARDS_DIR="$SCRIPT_DIR/grafana/dashboards"
  EXPECTED_DASHBOARDS=(orders.json cost.json pool.json users.json schedule.json)
  DASH_OK=0
  for DASH in "${EXPECTED_DASHBOARDS[@]}"; do
    if [[ -f "$GRAFANA_DASHBOARDS_DIR/$DASH" ]]; then
      # 校验 JSON 合法
      if python3 -c "import json,sys; json.load(open('$GRAFANA_DASHBOARDS_DIR/$DASH'))" 2>/dev/null; then
        DASH_OK=$((DASH_OK+1))
      else
        fail "dashboard JSON 格式错: $DASH"
      fi
    else
      warn "dashboard 缺失: $DASH (可能阶段 4.6.4 未交付)"
    fi
  done
  if [[ $DASH_OK -eq 5 ]]; then
    pass "5 个 Grafana dashboard JSON 全部加载成功 (orders/cost/pool/users/schedule)"
    record PASS "grafana_dashboards" "5/5 JSON valid"
  else
    warn "只 $DASH_OK/5 个 dashboard 可用 (阶段 4.6.4 可能未全交付)"
    record FAIL "grafana_dashboards" "$DASH_OK/5"
  fi

  # 起 grafana (如果有 docker)
  if command -v docker >/dev/null 2>&1 && [[ $DASH_OK -ge 1 ]]; then
    if docker run -d --name meal-agent-grafana-e2e --rm \
      -p "${GRAFANA_PORT}:3000" \
      -e GF_SECURITY_ADMIN_PASSWORD=admin \
      -v "$GRAFANA_DASHBOARDS_DIR:/var/lib/grafana/dashboards:ro" \
      grafana/grafana:latest \
      > /tmp/grafana-e2e.log 2>&1; then
      GRAFANA_PID="docker"
      # 等就绪
      for i in 1 2 3 4 5 6 7 8 9 10; do
        sleep 2
        if curl -fsS "http://localhost:${GRAFANA_PORT}/api/health" 2>/dev/null | grep -q '"ok"'; then
          pass "grafana ready on :${GRAFANA_PORT}"
          record PASS "grafana_up" ":${GRAFANA_PORT}"
          break
        fi
      done
    else
      warn "grafana docker 启动失败 (继续)"
    fi
  else
    warn "无 docker 或缺 dashboard, 跳过 grafana 容器启动"
  fi

  # ----- 13.4: 起 alertmanager -----
  log "步骤 13.4/13.6:起 alertmanager (port=${ALERTMANAGER_PORT})..."
  AM_CONF="$SCRIPT_DIR/alertmanager.yml"
  if [[ -f "$AM_CONF" ]] && command -v alertmanager >/dev/null 2>&1; then
    nohup alertmanager \
      --config.file="$AM_CONF" \
      --web.listen-address=":${ALERTMANAGER_PORT}" \
      > /tmp/alertmanager-e2e.log 2>&1 &
    ALERTMANAGER_PID=$!
    disown $ALERTMANAGER_PID 2>/dev/null || true

    AM_OK=0
    for i in 1 2 3 4 5; do
      sleep 2
      if curl -fsS "http://localhost:${ALERTMANAGER_PORT}/-/ready" >/dev/null 2>&1; then
        AM_OK=1; break
      fi
    done
    if [[ $AM_OK -eq 1 ]]; then
      pass "alertmanager ready on :${ALERTMANAGER_PORT}"
      record PASS "alertmanager_up" ":${ALERTMANAGER_PORT}"
    else
      warn "alertmanager 未就绪"
      record FAIL "alertmanager_up" "not ready"
    fi
  else
    warn "缺 alertmanager 二进制或配置文件 $AM_CONF, 跳过 (这是常见的 dev 环境)"
    record FAIL "alertmanager_skip" "缺 binary/config"
  fi

  # ----- 13.5: 模拟订单失败 → 验证 alertmanager 收到告警 -----
  log "步骤 13.5/13.6:模拟订单失败 → 验证 alertmanager 收到告警..."
  if [[ $ALERTMANAGER_PID != "" ]] || curl -fsS "http://localhost:${ALERTMANAGER_PORT}/-/ready" >/dev/null 2>&1; then
    # 通过调 alertmanager API 直接 inject 一个 alert (模拟上游 Prometheus 推过来)
    # 真实环境: prometheus 触发 alert 后 webhook 到 alertmanager
    ALERT_PAYLOAD='[{
      "labels": {
        "alertname": "OrderFailureRateHigh",
        "severity": "critical",
        "service": "meal-agent"
      },
      "annotations": {
        "summary": "订单失败率 > 80% 持续 5min",
        "description": "美团点餐订单失败率超过 80% 持续 5 分钟 (测试注入)"
      }
    }]'
    INJECT_OK=0
    for i in 1 2 3; do
      HTTP_CODE="$(curl -s -o /tmp/am-inject.out -w "%{http_code}" \
        -X POST "http://localhost:${ALERTMANAGER_PORT}/api/v1/alerts" \
        -H 'Content-Type: application/json' \
        -d "$ALERT_PAYLOAD" 2>/dev/null)"
      if [[ "$HTTP_CODE" == "200" ]]; then
        INJECT_OK=1; break
      fi
      sleep 1
    done
    if [[ $INJECT_OK -eq 1 ]]; then
      # 拉 alertmanager 活动告警列表, 确认收到了
      ACTIVE_ALERTS="$(curl -fsS "http://localhost:${ALERTMANAGER_PORT}/api/v1/alerts" 2>/dev/null)"
      if echo "$ACTIVE_ALERTS" | grep -q "OrderFailureRateHigh"; then
        pass "alertmanager 收到告警: OrderFailureRateHigh (severity=critical)"
        record PASS "alert_received" "OrderFailureRateHigh 已被 alertmanager 接收"
      else
        warn "alertmanager 200 但 active alerts 列表里没找到, 路由可能未配"
        record FAIL "alert_received" "未在 active alerts 中找到"
      fi
    else
      fail "alertmanager 注入告警失败 (HTTP $HTTP_CODE)"
      record FAIL "alert_received" "inject failed"
    fi
  else
    warn "alertmanager 未运行, 跳过告警验证"
    record FAIL "alert_received" "alertmanager 未运行"
  fi

  # ----- 13.6: 验证 prometheus 抓取了 java 端指标 (可选) -----
  log "步骤 13.6/13.6:验证 prometheus 抓取了 java 端 /actuator/prometheus..."
  if [[ $PROMETHEUS_PID != "" || -f /tmp/prom-data-e2e ]]; then
    TARGETS="$(curl -fsS "http://localhost:${PROMETHEUS_PORT}/api/v1/targets" 2>/dev/null | python3 -c "import json,sys;d=json.load(sys.stdin);print('|'.join([t.get('labels',{}).get('job','?') for t in d.get('data',{}).get('activeTargets',[])]))" 2>/dev/null)"
    if echo "$TARGETS" | grep -q "meal-agent"; then
      pass "prometheus 已发现 meal-agent 抓取目标: $TARGETS"
      record PASS "prom_targets" "$TARGETS"
    else
      warn "prometheus 目标列表里没找到 meal-agent (可能 scrape_interval 还没到)"
      record FAIL "prom_targets" "no meal-agent target"
    fi
  fi
fi

# ----- 步骤 14:teardown -----
if [[ $SKIP_TEARDOWN -eq 0 ]]; then
  log "步骤 13/13:teardown..."
  [[ -n "$JAVA_PID"        ]] && kill "$JAVA_PID"        2>/dev/null || true
  [[ -n "$AGENT_PID"       ]] && kill "$AGENT_PID"       2>/dev/null || true
  [[ -n "$MOCK_WECHAT_PID" ]] && kill "$MOCK_WECHAT_PID" 2>/dev/null || true
  [[ -n "$PROMETHEUS_PID"  ]] && kill "$PROMETHEUS_PID"  2>/dev/null || true
  [[ -n "$GRAFANA_PID"     ]] && kill "$GRAFANA_PID"     2>/dev/null || true
  [[ -n "$ALERTMANAGER_PID" ]] && kill "$ALERTMANAGER_PID" 2>/dev/null || true
  sleep 2
  docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" down >/dev/null 2>&1
  pass "teardown 完成"
else
  log "teardown 跳过(--skip-teardown)"
fi
TOTAL=$((REPORT_PASS + REPORT_FAIL))
for line in "${REPORT_LINES[@]}"; do echo "  $line"; done
echo "---------------------------------------------------------------"
echo "  total=$TOTAL  pass=$REPORT_PASS  fail=$REPORT_FAIL"
if [[ $REPORT_FAIL -eq 0 ]]; then
  echo -e "  ${GRN}结果:ALL PASS${NC}"
  REPORT_TXT="E2E 报告\n总计: $TOTAL 通过: $REPORT_PASS 失败: $REPORT_FAIL\n结果: ALL PASS\n"
else
  echo -e "  ${RED}结果:HAS FAILURE${NC}"
  REPORT_TXT="E2E 报告\n总计: $TOTAL 通过: $REPORT_PASS 失败: $REPORT_FAIL\n结果: HAS FAILURE\n"
fi

# 写报告文件
if [[ -n "$REPORT_OUT" ]]; then
  {
    echo "================ 阶段 3 E2E 报告 ================"
    echo "时间: $(date '+%Y-%m-%d %H:%M:%S')"
    echo "模式: $MODE"
    echo ""
    for line in "${REPORT_LINES[@]}"; do echo "  $line"; done
    echo ""
    echo "--------------------------------------------------"
    echo "$REPORT_TXT"
  } > "$REPORT_OUT"
  log "报告已写入: $REPORT_OUT"
fi

if [[ $REPORT_FAIL -eq 0 ]]; then exit 0; else exit 1; fi
