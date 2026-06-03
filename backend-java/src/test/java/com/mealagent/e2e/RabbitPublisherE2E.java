package com.mealagent.e2e;

import com.rabbitmq.client.Channel;
import com.rabbitmq.client.Connection;
import com.rabbitmq.client.ConnectionFactory;
import com.rabbitmq.client.MessageProperties;

/**
 * 阶段 2 端到端冒烟测试:Java 端 RabbitMQ Publisher
 * <p>
 * 目标:验证 Java publisher -> meal.task.demo_user 队列 -> Python consumer 链路。
 * <p>
 * 运行方式:
 * mvn test-compile
 * mvn dependency:build-classpath -DincludeScope=test -Dmdep.outputFile=/tmp/cp.txt
 * java -cp "target/test-classes:$(cat /tmp/cp.txt)" \
 *   -DRABBITMQ_HOST=localhost -DRABBITMQ_PORT=5672 \
 *   com.mealagent.e2e.RabbitPublisherE2E
 */
public final class RabbitPublisherE2E {

    private static final String QUEUE = "meal.task.demo_user";

    private RabbitPublisherE2E() {
    }

    public static void main(String[] args) throws Exception {
        String host = System.getProperty("RABBITMQ_HOST", "localhost");
        int port = Integer.parseInt(System.getProperty("RABBITMQ_PORT", "5672"));
        String user = System.getProperty("RABBITMQ_USER", "meal_agent");
        String pass = System.getProperty("RABBITMQ_PASSWORD", "meal_agent_dev");

        ConnectionFactory factory = new ConnectionFactory();
        factory.setHost(host);
        factory.setPort(port);
        factory.setUsername(user);
        factory.setPassword(pass);
        factory.setVirtualHost("/");

        // 简单 JSON payload,模拟 Java 业务服务调度的"点餐任务"
        String orderId = "order-" + System.currentTimeMillis();
        String payload = "{\"order_id\":\"" + orderId
                + "\",\"user_id\":\"demo_user\",\"action\":\"place_order\""
                + ",\"items\":[{\"name\":\"宫保鸡丁\",\"qty\":1}]}";

        try (Connection conn = factory.newConnection("meal-agent-publisher");
             Channel ch = conn.createChannel()) {
            // 声明队列(幂等),消息持久化
            ch.queueDeclare(QUEUE, true, false, false, null);

            ch.basicPublish(
                    "",
                    QUEUE,
                    MessageProperties.PERSISTENT_TEXT_PLAIN,
                    payload.getBytes("UTF-8")
            );

            System.out.println("[PUBLISHER-OK] host=" + host + ":" + port
                    + " queue=" + QUEUE
                    + " orderId=" + orderId
                    + " bytes=" + payload.getBytes("UTF-8").length);
        }
    }
}
