"""Agent 服务配置（按 ADR 0003：RabbitMQ + HTTP）。"""

from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """环境变量驱动的配置。所有项都可通过 .env 或环境变量覆盖。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # HTTP 服务
    http_host: str = "0.0.0.0"
    http_port: int = 8000

    # 监控（按 ADR 0006 §5 监控告警）
    # 独立端口,跟主业务解耦,避免 /metrics 拖慢主链路
    prometheus_port: int = 9090

    # RabbitMQ（按 ADR 0003）
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_user: str = "meal_agent"
    rabbitmq_password: str = "meal_agent_dev"
    rabbitmq_vhost: str = "/"

    # Java 业务服务（HTTP 控制通道）
    backend_java_base_url: str = "http://localhost:8080"

    # 拟人化策略（按 architecture.md §5 红线 #4）
    min_action_delay_ms: int = 800
    max_action_delay_ms: int = 2500
    action_jitter_ratio: float = 0.3  # ±30% 抖动

    # VLM 兜底（按 ADR 0001 / ADR 0004 §1）
    vlm_model: str = "claude-sonnet-4-6"
    anthropic_api_key: str = ""
    # Anthropic 兼容服务用 — 留空走 Anthropic 官方,非空指向兼容 endpoint(URL 含 /v1)
    # 例: https://api.minimaxi.com/anthropic (用作 base_url,SDK 自动加 /v1/messages)
    anthropic_base_url: str = ""

    # VLM 成本控制（按 architecture.md §5 红线 #2）
    vlm_max_calls_per_order: int = 3
    vlm_cost_budget_yuan: float = 0.1

    # VLM 图像预处理（按 ADR 0004 §1）
    vlm_image_max_short_edge: int = 1092
    vlm_jpeg_quality: int = 80

    # ADB 设备（按 ADR 0004 §2）
    adb_serial: str = "127.0.0.1:5555"  # 显式 IP:PORT（雷电/MuMu 默认端口）
    adb_wait_timeout: float = 10.0  # 元素等待超时（秒）
    screenshot_jpeg_quality: int = 75  # 截图 JPEG 压缩质量（VLM 上传前再压）

    # 任务下发（按 ADR 0003 / ADR 0004 §6）
    rabbitmq_exchange_meal_task: str = "meal.task"
    rabbitmq_exchange_meal_result: str = "meal.result"
    task_default_timeout_s: int = 300  # 单订单整体超时
    task_max_vlm_calls: int = 3  # 单订单 VLM 调用上限（与 vlm_max_calls_per_order 对齐）

    # 通知/接管（按 ADR 0004 §6 notify 模块）
    minio_endpoint: str = "http://localhost:9000"
    minio_bucket_screenshots: str = "meal-agent-screenshots"
    minio_access_key: str = ""
    minio_secret_key: str = ""
    handoff_cooldown_seconds: int = 1800
    handoff_java_endpoint: str = "/api/v1/notify/handoff"

    # 模拟器池(按 ADR 0005 §2)
    pool_max_idle_pods: int = 10                  # WARM 状态空闲 Pod 上限,超出走 DRAINING
    pool_idle_ttl_seconds: int = 1800             # 30 分钟无任务 -> DRAINING
    pool_heartbeat_interval_seconds: int = 5      # Pod 每 5s 一次心跳
    pool_heartbeat_dead_after_seconds: int = 30   # 30s 无心跳判 DEAD
    pool_slot_state_redis_prefix: str = "pool:slot:"   # Redis 槽位 hash key 前缀
    pool_user_index_redis_prefix: str = "pool:user:"   # user_id -> slot_id 反向索引

    # Redis 密码(由 docker-compose 注入 REDIS_PASSWORD 环境变量;开发环境默认 dev)。
    # redis_url 在下面用 property 动态拼,带上密码。生产环境务必用 secrets 注入。
    redis_host: str = "redis"                     # docker-compose service 名
    redis_port: int = 6379
    redis_db: int = 0
    redis_password: str = ""                      # 空 = 无密码,非空 = 走 AUTH

    @computed_field  # type: ignore[prop-decorator]
    @property
    def redis_url(self) -> str:
        """动态构造的 Redis URL,带密码(如设了) + 强制 RESP2 协议。

        强制 RESP2 的原因: redis-py 5+ 默认走 RESP3 + HELLO 握手,某些 Redis 7 配置
        会拒 HELLO,报 AuthenticationError。强制 RESP2 跳过 HELLO,稳。
        """
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return (
            f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_db}?protocol=2"
        )

    # Cookie 加密(按 ADR 0005 §2 + 红线 #5)
    # MASTER KEY 由 KMS 注入(K8s Secret -> env),64 hex chars = 32 bytes
    cookie_master_key_hex: str = ""
    cookie_redis_prefix: str = "meituan:cookie:"  # 加密 blob 存放,key = prefix + user_id
    cookie_hkdf_salt: str = "meal-cookie-v1"      # HKDF salt(固定版本号,便于轮换)

    # 美团扫码登录(按 ADR 0005 §2,阶段 3 接口先行)
    meituan_login_qr_timeout_seconds: int = 60    # 二维码扫描超时
    meituan_cookie_ttl_seconds: int = 86400 * 7   # Cookie 默认 7 天后过期检测

    # 商用代理 IP 服务（按 ADR 0006 §4 IP 池）
    # 留空即 mock 模式:IP 池空时直接抛 IpPoolError,方便开发
    ip_pool_endpoint: str = ""      # 芝麻/蘑菇/青果的取 IP 接口 URL
    ip_pool_api_key: str = ""       # 商用代理服务的鉴权 key


settings = Settings()
