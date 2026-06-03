"""阶段 2 端到端冒烟测试:Python 端 RabbitMQ Consumer

目标:消费 meal.task.demo_user 队列,打印收到消息。
用来验证 Java publisher -> meal.task.demo_user -> Python consumer 链路。

用法:
    python scripts/e2e_consumer.py
    # 或
    python scripts/e2e_consumer.py --timeout 10  # 10 秒后自动退出
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime

import pika

DEFAULT_QUEUE = "meal.task.demo_user"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def main() -> int:
    parser = argparse.ArgumentParser(description="Meal-Agent E2E consumer")
    parser.add_argument("--host", default=os.getenv("RABBITMQ_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.getenv("RABBITMQ_PORT", "5672")))
    parser.add_argument("--user", default=os.getenv("RABBITMQ_USER", "meal_agent"))
    parser.add_argument("--password", default=os.getenv("RABBITMQ_PASSWORD", "meal_agent_dev"))
    parser.add_argument("--queue", default=DEFAULT_QUEUE)
    parser.add_argument(
        "--timeout",
        type=int,
        default=15,
        help="超时(秒),到点没收到就退出。0 = 永久监听",
    )
    args = parser.parse_args()

    credentials = pika.PlainCredentials(args.user, args.password)
    params = pika.ConnectionParameters(
        host=args.host,
        port=args.port,
        virtual_host="/",
        credentials=credentials,
        heartbeat=30,
        blocked_connection_timeout=10,
    )

    print(f"[CONSUMER-START] {_now_iso()} host={args.host}:{args.port} queue={args.queue}")
    sys.stdout.flush()

    try:
        conn = pika.BlockingConnection(params)
    except pika.exceptions.AMQPConnectionError as e:
        print(f"[CONSUMER-FAIL] connect error: {e}")
        return 2

    received: list[dict] = []
    deadline = time.time() + args.timeout if args.timeout > 0 else None

    try:
        ch = conn.channel()
        ch.queue_declare(queue=args.queue, durable=True)

        def on_message(channel, method, properties, body):  # noqa: ARG001
            payload = body.decode("utf-8", errors="replace")
            ts = _now_iso()
            print(f"[CONSUMER-RECV] {ts} routing_key={method.routing_key}"
                  f" delivery_tag={method.delivery_tag} bytes={len(body)}")
            try:
                obj = json.loads(payload)
                print(f"[CONSUMER-PARSE] order_id={obj.get('order_id')}"
                      f" user_id={obj.get('user_id')}"
                      f" action={obj.get('action')}")
            except json.JSONDecodeError:
                print(f"[CONSUMER-PARSE-RAW] {payload}")
            received.append({"ts": ts, "payload": payload})
            sys.stdout.flush()
            channel.basic_ack(delivery_tag=method.delivery_tag)

        ch.basic_consume(queue=args.queue, on_message_callback=on_message)

        # 用 connection.process_data_events 配合超时
        if deadline is None:
            ch.start_consuming()
        else:
            while time.time() < deadline:
                conn.process_data_events(time_limit=0.5)
            try:
                ch.stop_consuming()
            except Exception:  # noqa: BLE001
                pass
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    if not received:
        print(f"[CONSUMER-EMPTY] timeout={args.timeout}s no message")
        return 1

    print(f"[CONSUMER-DONE] received={len(received)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
