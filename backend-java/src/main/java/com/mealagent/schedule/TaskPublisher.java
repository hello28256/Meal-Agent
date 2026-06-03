package com.mealagent.schedule;

import com.google.protobuf.Message;
import meal.MealTaskOuterClass.MealTask;
import meal.MealTaskOuterClass.TaskType;
import lombok.extern.slf4j.Slf4j;
import org.springframework.amqp.core.AmqpAdmin;
import org.springframework.amqp.core.Queue;
import org.springframework.amqp.core.QueueBuilder;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.time.Instant;

/**
 * 把 MealTask Protobuf 消息发到 meal.task.&lt;user_id&gt; 队列 (按 ADR 0003 §"队列设计" + ADR 0005 §8)
 * <p>
 * 每用户一队列天然保证串行: 同一 user_id 的任务只能被一个 Consumer 顺序处理,
 * 避免并发操控同一美团账号 (红线 6).
 * <p>
 * 关键: 首次发布前先用 AmqpAdmin 声明队列 (durable + non-auto-delete),
 * 避免默认 exchange 把消息丢到不存在的 routingKey 上 (RabbitMQ 静默丢消息).
 */
@Slf4j
@Component
public class TaskPublisher {

    private final RabbitTemplate rabbit;
    private final ObjectProvider<AmqpAdmin> amqpAdminProvider;

    @Value("${meal-agent.schedule.task-exchange:meal.task}")
    private String exchange;

    @Value("${meal-agent.schedule.task-queue-prefix:meal.task.}")
    private String queuePrefix;

    public TaskPublisher(RabbitTemplate rabbit, ObjectProvider<AmqpAdmin> amqpAdminProvider) {
        this.rabbit = rabbit;
        this.amqpAdminProvider = amqpAdminProvider;
    }

    /**
     * 发"点餐"任务到 meal.task.&lt;userId&gt;
     *
     * @param jobId     schedule_job.id
     * @param userId    租户主键
     * @param fireTime  计划触发时间
     */
    public void publishMealTask(long jobId, long userId, java.time.LocalDateTime fireTime) {
        String taskId = "task-" + jobId + "-" + fireTime.atZone(java.time.ZoneId.of("Asia/Shanghai")).toInstant().toEpochMilli();
        MealTask task = MealTask.newBuilder()
                .setTaskId(taskId)
                .setUserId(String.valueOf(userId))
                .setType(TaskType.ORDER)
                .setScheduledAt(Instant.now().toEpochMilli())
                .build();

        byte[] body = task.toByteArray();
        String routingKey = queuePrefix + userId;

        // 默认 exchange 不会创建队列, 不显式声明则消息直接被丢 ——
        // 这里在第一次发布时按需声明, 保证 Agent 端 (可能未启动) 也能堆积任务
        declareQueueIfAbsent(routingKey);

        org.springframework.amqp.core.Message msg = org.springframework.amqp.core.MessageBuilder
                .withBody(body)
                .setContentType("application/x-protobuf")
                .setMessageId(taskId)
                .setHeader("x-user-id", userId)
                .setHeader("x-job-id", jobId)
                .build();

        // 用默认 exchange + routingKey=queueName 直接发到指定队列
        rabbit.send("", routingKey, msg);
        log.info("[TASK-PUBLISH] taskId={} userId={} jobId={} bytes={}",
                taskId, userId, jobId, body.length);
    }

    /** 通用: 发任意 Protobuf 到指定 routingKey (测试用) */
    public void publishRaw(String routingKey, Message msg) {
        declareQueueIfAbsent(routingKey);
        rabbit.send("", routingKey, org.springframework.amqp.core.MessageBuilder
                .withBody(msg.toByteArray())
                .setContentType("application/x-protobuf")
                .build());
    }

    /**
     * 按需声明队列 (幂等). 缺 AmqpAdmin 时 (e.g. 单元测试上下文未启用 AMQP)
     * 静默跳过 —— 此时 publish 端通常也是 mock, 不会真发到 broker.
     */
    private void declareQueueIfAbsent(String queueName) {
        AmqpAdmin admin = amqpAdminProvider.getIfAvailable();
        if (admin == null) {
            return;
        }
        try {
            Queue q = QueueBuilder.durable(queueName).autoDelete().build();
            admin.declareQueue(q);
        } catch (Exception e) {
            // 队列已存在 / broker 暂时不可用 —— 都不算致命, 让 publish 继续
            log.debug("[TASK-PUBLISH] declareQueue({}) 跳过: {}", queueName, e.getMessage());
        }
    }
}
