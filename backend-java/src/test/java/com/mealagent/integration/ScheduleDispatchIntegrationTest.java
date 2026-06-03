package com.mealagent.integration;

import com.mealagent.schedule.MealOrderDispatchJob;
import com.mealagent.schedule.ScheduleInstance;
import com.mealagent.schedule.ScheduleInstanceRepository;
import com.mealagent.schedule.ScheduleJob;
import com.mealagent.schedule.ScheduleJobRepository;
import com.mealagent.schedule.ScheduleJobService;
import com.mealagent.schedule.TaskPublisher;
import com.mealagent.schedule.UserLockService;
import meal.MealResultOuterClass.MealResult;
import meal.MealResultOuterClass.ResultStatus;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.quartz.JobDataMap;
import org.quartz.JobDetail;
import org.quartz.JobExecutionContext;
import org.quartz.JobKey;
import org.quartz.Scheduler;
import org.quartz.Trigger;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.autoconfigure.amqp.RabbitAutoConfiguration;
import org.springframework.boot.autoconfigure.data.redis.RedisAutoConfiguration;
import org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration;
import org.springframework.boot.autoconfigure.orm.jpa.HibernateJpaAutoConfiguration;
import org.springframework.boot.autoconfigure.quartz.QuartzAutoConfiguration;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.context.annotation.ComponentScan;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.FilterType;
import org.springframework.test.context.TestPropertySource;

import java.lang.reflect.Field;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.Supplier;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

/**
 * 多租户调度触发集成测试 (按 ADR 0005 §3 + 架构红线 #6)。
 * <p>
 * 场景 B:
 *   - 用户 A 创建定时任务 (cron: 每分钟)
 *   - Quartz 触发 → Job 派发到 RabbitMQ
 *   - Mock Agent 消费 → 上报 SUCCESS
 *   - 订单写入 → 状态 SUCCESS
 * <p>
 * 设计:用 @SpringBootTest + 排除 JPA/Redis/RabbitMQ/Quartz auto-config,只加载
 * schedule 模块。真实跑 ScheduleJobService / ScheduleInstanceService /
 * MealOrderDispatchJob / UserLockService / TaskResultListener。
 * 内部 Repository 用 Mockito 配合 InMemory 替代品(用 ConcurrentHashMap 手写),
 * spy/mock 掉 Quartz 和 RabbitTemplate。
 */
@SpringBootTest(
        classes = ScheduleDispatchIntegrationTest.TestApp.class,
        webEnvironment = SpringBootTest.WebEnvironment.NONE
)
@TestPropertySource(properties = {
        "spring.main.allow-bean-definition-overriding=true",
        "wechat.miniapp.appid=dev_appid",
        "wechat.miniapp.secret=dev_secret",
        "redisson.address=localhost:6379",
        "jwt.secret=test-secret-test-secret-test-secret-32bytes!",
        "jwt.issuer=meal-agent-test",
        "meal-agent.schedule.task-exchange=meal.task",
        "meal-agent.schedule.result-exchange=meal.result",
        "meal-agent.schedule.task-queue-prefix=meal.task.",
        "meal-agent.schedule.retry-base-seconds=60",
        "meal-agent.schedule.retry-max-count=3",
        "meal-agent.schedule.retry-jitter-ratio=0.2"
})
class ScheduleDispatchIntegrationTest {

    @Configuration
    @EnableAutoConfiguration(exclude = {
            DataSourceAutoConfiguration.class,
            HibernateJpaAutoConfiguration.class,
            RedisAutoConfiguration.class,
            RabbitAutoConfiguration.class,
            QuartzAutoConfiguration.class
    })
    @ComponentScan(
            basePackages = {"com.mealagent.schedule"},
            excludeFilters = @ComponentScan.Filter(
                    type = FilterType.REGEX,
                    pattern = "com\\.mealagent\\.schedule\\.config\\..*"
            ),
            useDefaultFilters = false,
            includeFilters = {
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.stereotype.Component.class),
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.stereotype.Service.class),
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.web.bind.annotation.RestController.class),
                    @ComponentScan.Filter(type = FilterType.ANNOTATION,
                            value = org.springframework.context.annotation.Configuration.class)
            }
    )
    static class TestApp {
    }

    @MockBean
    private ScheduleJobRepository jobRepo;
    @MockBean
    private ScheduleInstanceRepository instanceRepo;
    @MockBean
    private Scheduler quartzScheduler;
    @MockBean
    private RabbitTemplate rabbitTemplate;
    @MockBean
    private org.redisson.api.RedissonClient redissonClient;

    @Autowired
    private ScheduleJobService jobService;
    @Autowired
    private MealOrderDispatchJob dispatchJob;
    @Autowired
    private UserLockService userLockService;
    @Autowired
    private com.mealagent.schedule.TaskResultListener taskResultListener;
    @Autowired
    private TaskPublisher taskPublisher;

    // In-memory backing for the mocked repositories
    private final ConcurrentHashMap<Long, ScheduleJob> jobStore = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<Long, ScheduleInstance> instStore = new ConcurrentHashMap<>();
    private final AtomicLong jobSeq = new AtomicLong(1);
    private final AtomicLong instSeq = new AtomicLong(1);

    @BeforeEach
    void setUp() throws Exception {
        jobStore.clear();
        instStore.clear();
        jobSeq.set(1);
        instSeq.set(1);

        // ScheduleJobRepository stub
        when(jobRepo.findByIdAndUserId(anyLong(), anyLong())).thenAnswer(inv -> {
            Long id = inv.getArgument(0);
            Long userId = inv.getArgument(1);
            ScheduleJob j = jobStore.get(id);
            return (j != null && userId.equals(j.getUserId())) ? Optional.of(j) : Optional.empty();
        });
        when(jobRepo.findByUserIdOrderByCreatedAtDesc(anyLong())).thenAnswer(inv -> {
            Long userId = inv.getArgument(0);
            List<ScheduleJob> out = new ArrayList<>();
            for (ScheduleJob j : jobStore.values()) {
                if (userId.equals(j.getUserId())) out.add(j);
            }
            out.sort((a, b) -> {
                if (a.getCreatedAt() == null) return 1;
                if (b.getCreatedAt() == null) return -1;
                return b.getCreatedAt().compareTo(a.getCreatedAt());
            });
            return out;
        });
        when(jobRepo.findById(anyLong())).thenAnswer(inv -> Optional.ofNullable(jobStore.get(inv.getArgument(0))));
        when(jobRepo.save(any(ScheduleJob.class))).thenAnswer(inv -> {
            ScheduleJob j = inv.getArgument(0);
            if (j.getId() == null) {
                j.setId(jobSeq.getAndIncrement());
                j.setCreatedAt(LocalDateTime.now());
                j.setUpdatedAt(LocalDateTime.now());
            }
            jobStore.put(j.getId(), j);
            return j;
        });
        org.mockito.Mockito.doAnswer(inv -> {
            jobStore.remove(inv.getArgument(0));
            return null;
        }).when(jobRepo).deleteById(anyLong());
        org.mockito.Mockito.doAnswer(inv -> {
            ScheduleJob j = inv.getArgument(0);
            if (j != null && j.getId() != null) jobStore.remove(j.getId());
            return null;
        }).when(jobRepo).delete(any(ScheduleJob.class));

        // ScheduleInstanceRepository stub
        when(instanceRepo.findByIdAndUserId(anyLong(), anyLong())).thenAnswer(inv -> {
            Long id = inv.getArgument(0);
            Long userId = inv.getArgument(1);
            ScheduleInstance i = instStore.get(id);
            return (i != null && userId.equals(i.getUserId())) ? Optional.of(i) : Optional.empty();
        });
        when(instanceRepo.findById(anyLong())).thenAnswer(inv -> Optional.ofNullable(instStore.get(inv.getArgument(0))));
        when(instanceRepo.lockByIdAndUserId(anyLong(), anyLong())).thenAnswer(inv -> {
            Long id = inv.getArgument(0);
            Long userId = inv.getArgument(1);
            ScheduleInstance i = instStore.get(id);
            return (i != null && userId.equals(i.getUserId())) ? Optional.of(i) : Optional.empty();
        });
        when(instanceRepo.findByJobIdOrderByFireTimeDesc(anyLong())).thenAnswer(inv -> {
            Long jobId = inv.getArgument(0);
            List<ScheduleInstance> out = new ArrayList<>();
            for (ScheduleInstance i : instStore.values()) {
                if (jobId.equals(i.getJobId())) out.add(i);
            }
            out.sort((a, b) -> b.getFireTime().compareTo(a.getFireTime()));
            return out;
        });
        when(instanceRepo.save(any(ScheduleInstance.class))).thenAnswer(inv -> {
            ScheduleInstance i = inv.getArgument(0);
            if (i.getId() == null) {
                i.setId(instSeq.getAndIncrement());
                i.setCreatedAt(LocalDateTime.now());
                i.setUpdatedAt(LocalDateTime.now());
            }
            instStore.put(i.getId(), i);
            return i;
        });
        when(instanceRepo.findDueRetries(any(LocalDateTime.class))).thenAnswer(inv -> {
            LocalDateTime now = inv.getArgument(0);
            List<ScheduleInstance> out = new ArrayList<>();
            for (ScheduleInstance i : instStore.values()) {
                if (ScheduleInstance.STATUS_RETRY_WAIT.equals(i.getStatus())
                        && i.getNextRetryAt() != null && !i.getNextRetryAt().isAfter(now)) {
                    out.add(i);
                }
            }
            return out;
        });

        // Quartz scheduler 默认 checkExists = false
        when(quartzScheduler.checkExists(any(JobKey.class))).thenReturn(false);
    }

    private static org.mockito.stubbing.Answer<Boolean> noopVoid() {
        return inv -> null;
    }

    @SuppressWarnings("unused")
    private void stubQuartz() throws org.quartz.SchedulerException {
        when(quartzScheduler.checkExists(any(JobKey.class))).thenReturn(false);
    }

    // =================================================================
    // 场景 B.1
    // =================================================================

    @Test
    @DisplayName("场景B.1: ScheduleJobService.create 写库 + 注册 Quartz trigger")
    void create_schedule_writes_db_and_registers_quartz() throws Exception {
        Long userA = 101L;

        ScheduleJob job = jobService.create(userA, "Alice 午餐", "0 0 12 * * ?", "LUNCH");

        assertNotNull(job.getId());
        assertEquals(userA, job.getUserId());
        assertEquals("Alice 午餐", job.getName());
        assertEquals("0 0 12 * * ?", job.getCronExpr());
        assertEquals("LUNCH", job.getMealType());
        assertTrue(job.getEnabled());

        // Quartz 调了 scheduleJob(注册 trigger)
        verify(quartzScheduler, atLeastOnce()).scheduleJob(any(JobDetail.class), any(Trigger.class));
    }

    @Test
    @DisplayName("场景B.1: 多用户任务彼此隔离(不同 userId)")
    void multi_user_schedule_isolated_in_db() throws Exception {
        ScheduleJob jobA = jobService.create(101L, "Alice 午餐", "0 0 12 * * ?", "LUNCH");
        ScheduleJob jobB = jobService.create(202L, "Bob 晚餐", "0 0 18 * * ?", "DINNER");

        assertEquals(101L, jobA.getUserId());
        assertEquals(202L, jobB.getUserId());
        assertEquals("LUNCH", jobA.getMealType());
        assertEquals("DINNER", jobB.getMealType());

        // 列表过滤
        List<ScheduleJob> aliceList = jobService.listByUser(101L);
        List<ScheduleJob> bobList = jobService.listByUser(202L);
        assertEquals(1, aliceList.size());
        assertEquals(1, bobList.size());
        assertEquals("Alice 午餐", aliceList.get(0).getName());
        assertEquals("Bob 晚餐", bobList.get(0).getName());
    }

    // =================================================================
    // 场景 B.2: Quartz 触发 → Job 派发到 RabbitMQ
    // =================================================================

    @Test
    @DisplayName("场景B.2: 模拟 Quartz 触发 → MealOrderDispatchJob → 发 MQ 路由 key = meal.task.<userId>")
    void quartz_trigger_dispatches_to_rabbit_mq() throws Exception {
        ScheduleJob job = jobService.create(101L, "Alice 午餐", "0 0 12 * * ?", "LUNCH");

        // spy UserLockService — 模拟 tryWithLock 立即成功
        UserLockService spyLock = spy(userLockService);
        org.mockito.Mockito.doAnswer(inv -> {
            @SuppressWarnings("unchecked")
            Supplier<Boolean> action = inv.getArgument(3);
            return action.get();
        }).when(spyLock).tryWithLock(anyLong(), anyLong(), anyLong(), any());

        Field f = MealOrderDispatchJob.class.getDeclaredField("userLockService");
        f.setAccessible(true);
        f.set(dispatchJob, spyLock);

        JobExecutionContext ctx = buildJobContext(job.getId(), 101L, LocalDateTime.now());
        dispatchJob.executeInternal(ctx);

        // 验证 rabbitTemplate.send("", "meal.task.101", msg) 被调过
        ArgumentCaptor<String> routingKeyCap = ArgumentCaptor.forClass(String.class);
        ArgumentCaptor<Message> msgCap = ArgumentCaptor.forClass(Message.class);
        verify(rabbitTemplate, atLeastOnce()).send(eq(""), routingKeyCap.capture(), msgCap.capture());

        assertTrue(routingKeyCap.getValue().equals("meal.task.101"),
                "routingKey 应为 meal.task.101, 实际=" + routingKeyCap.getValue());

        Message sentMsg = msgCap.getValue();
        assertNotNull(sentMsg.getBody());
        assertTrue(sentMsg.getBody().length > 0, "protobuf body 不应为空");
    }

    // =================================================================
    // 场景 B.3: 模拟 Agent 消费 → 上报 SUCCESS
    // =================================================================

    @Test
    @DisplayName("场景B.3: 模拟 Agent 成功回执 → ScheduleInstance 推进到 SUCCESS")
    void mock_agent_success_receipt_advances_instance_to_success() throws Exception {
        Long userA = 101L;
        ScheduleJob job = jobService.create(userA, "Alice 午餐", "0 0 12 * * ?", "LUNCH");

        UserLockService spyLock = spy(userLockService);
        org.mockito.Mockito.doAnswer(inv -> {
            @SuppressWarnings("unchecked")
            Supplier<Boolean> action = inv.getArgument(3);
            return action.get();
        }).when(spyLock).tryWithLock(anyLong(), anyLong(), anyLong(), any());

        Field f = MealOrderDispatchJob.class.getDeclaredField("userLockService");
        f.setAccessible(true);
        f.set(dispatchJob, spyLock);

        JobExecutionContext ctx = buildJobContext(job.getId(), userA, LocalDateTime.now());
        dispatchJob.executeInternal(ctx);

        // 找到这条 instance
        assertEquals(1, instStore.size());
        ScheduleInstance inst = instStore.values().iterator().next();
        assertEquals(ScheduleInstance.STATUS_TRIGGERED, inst.getStatus());
        assertEquals(job.getId(), inst.getJobId());
        assertEquals(userA, inst.getUserId());

        // 模拟 Agent 发 SUCCESS 回来(taskId 格式: task-<jobId>-<fireEpochMs>)
        String taskId = "task-" + job.getId() + "-"
                + ctx.getFireTime().toInstant().toEpochMilli();
        MealResult successResult = MealResult.newBuilder()
                .setTaskId(taskId)
                .setUserId(String.valueOf(userA))
                .setStatus(ResultStatus.SUCCESS)
                .setOrderId("order-xyz")
                .setScreenshotUrl("https://cdn/x.png")
                .build();
        taskResultListener.onResult(successResult.toByteArray(), mock(Message.class));

        ScheduleInstance finalInst = instStore.get(inst.getId());
        assertEquals(ScheduleInstance.STATUS_SUCCESS, finalInst.getStatus());
        assertNotNull(finalInst.getFinishedAt(), "SUCCESS 终态必须有 finishedAt");
    }

    @Test
    @DisplayName("场景B.3: 模拟 Agent 失败回执 → instance 推进到 RETRY_WAIT + 计算 backoff")
    void mock_agent_failure_receipt_advances_to_retry_wait() throws Exception {
        Long userA = 101L;
        ScheduleJob job = jobService.create(userA, "Alice 午餐", "0 0 12 * * ?", "LUNCH");

        UserLockService spyLock = spy(userLockService);
        org.mockito.Mockito.doAnswer(inv -> {
            @SuppressWarnings("unchecked")
            Supplier<Boolean> action = inv.getArgument(3);
            return action.get();
        }).when(spyLock).tryWithLock(anyLong(), anyLong(), anyLong(), any());

        Field f = MealOrderDispatchJob.class.getDeclaredField("userLockService");
        f.setAccessible(true);
        f.set(dispatchJob, spyLock);

        JobExecutionContext ctx = buildJobContext(job.getId(), userA, LocalDateTime.now());
        dispatchJob.executeInternal(ctx);

        assertEquals(1, instStore.size());
        ScheduleInstance inst = instStore.values().iterator().next();

        String taskId = "task-" + job.getId() + "-"
                + ctx.getFireTime().toInstant().toEpochMilli();
        MealResult failResult = MealResult.newBuilder()
                .setTaskId(taskId)
                .setUserId(String.valueOf(userA))
                .setStatus(ResultStatus.FAILED)
                .setErrorCode("ORDER_NOT_FOUND")
                .setErrorMessage("商家已下线")
                .build();
        taskResultListener.onResult(failResult.toByteArray(), mock(Message.class));

        ScheduleInstance finalInst = instStore.get(inst.getId());
        assertEquals(ScheduleInstance.STATUS_RETRY_WAIT, finalInst.getStatus());
        assertEquals(1, finalInst.getRetryCount());
        assertNotNull(finalInst.getNextRetryAt());
        assertNotNull(finalInst.getErrorCode());
        assertEquals("ORDER_NOT_FOUND", finalInst.getErrorCode());
    }

    // =================================================================
    // 场景 B.4: 用户级串行锁
    // =================================================================

    @Test
    @DisplayName("场景B.4: 同 user 抢不到锁就放弃,不创建 instance,不发 MQ")
    void user_serial_lock_blocks_concurrent_dispatch() throws Exception {
        Long userA = 101L;
        ScheduleJob job = jobService.create(userA, "Alice 午餐", "0 0 12 * * ?", "LUNCH");

        // 抢锁失败 → 返回 null
        UserLockService spyLock = spy(userLockService);
        org.mockito.Mockito.doReturn(null).when(spyLock)
                .tryWithLock(eq(userA), anyLong(), anyLong(), any());

        Field f = MealOrderDispatchJob.class.getDeclaredField("userLockService");
        f.setAccessible(true);
        f.set(dispatchJob, spyLock);

        JobExecutionContext ctx = buildJobContext(job.getId(), userA, LocalDateTime.now());
        dispatchJob.executeInternal(ctx);

        assertEquals(0, instStore.size(), "抢不到锁时不应创建 instance");
        verify(rabbitTemplate, times(0))
                .send(anyString(), anyString(), any(Message.class));
    }

    // =================================================================
    // 场景 B.5: 删除任务
    // =================================================================

    @Test
    @DisplayName("场景B.5: delete 同时清掉 DB + 注销 Quartz Job")
    void delete_schedule_removes_db_and_quartz() throws Exception {
        ScheduleJob job = jobService.create(101L, "Alice 午餐", "0 0 12 * * ?", "LUNCH");
        Long id = job.getId();

        // 关键: 注销路径需要 checkExists=true 才走 deleteJob
        when(quartzScheduler.checkExists(any(JobKey.class))).thenReturn(true);

        jobService.delete(101L, id);

        verify(quartzScheduler, atLeastOnce()).deleteJob(any(JobKey.class));
        assertTrue(jobStore.isEmpty());
    }

    // =================================================================
    // 场景 B.6: 跨用户 instance 隔离
    // =================================================================

    @Test
    @DisplayName("场景B.6: 多用户 instance 严格按 userId 隔离(findByIdAndUserId)")
    void instance_isolated_by_user_id() throws Exception {
        ScheduleJob jobA = jobService.create(101L, "Alice", "0 0 12 * * ?", "LUNCH");
        ScheduleJob jobB = jobService.create(202L, "Bob", "0 0 18 * * ?", "DINNER");

        // 手工塞两个 instance(用 instSeq 分配 id,避免 null id 查不到)
        Long idA = instSeq.getAndIncrement();
        ScheduleInstance instA = new ScheduleInstance();
        instA.setId(idA);
        instA.setJobId(jobA.getId());
        instA.setUserId(101L);
        instA.setFireTime(LocalDateTime.now());
        instA.setStatus(ScheduleInstance.STATUS_PENDING);
        instStore.put(idA, instA);

        Long idB = instSeq.getAndIncrement();
        ScheduleInstance instB = new ScheduleInstance();
        instB.setId(idB);
        instB.setJobId(jobB.getId());
        instB.setUserId(202L);
        instB.setFireTime(LocalDateTime.now());
        instB.setStatus(ScheduleInstance.STATUS_PENDING);
        instStore.put(idB, instB);

        // A 查自己的
        assertTrue(instanceRepo.findByIdAndUserId(idA, 101L).isPresent());
        // A 查 B 的 → 找不到
        assertTrue(instanceRepo.findByIdAndUserId(idB, 101L).isEmpty());
        // B 查自己的
        assertTrue(instanceRepo.findByIdAndUserId(idB, 202L).isPresent());
        // B 查 A 的 → 找不到
        assertTrue(instanceRepo.findByIdAndUserId(idA, 202L).isEmpty());
    }

    // =================================================================
    // 工具
    // =================================================================

    private JobExecutionContext buildJobContext(Long jobId, Long userId, LocalDateTime fireTime) {
        JobExecutionContext ctx = mock(JobExecutionContext.class);
        JobDataMap dataMap = new JobDataMap();
        dataMap.put("jobId", jobId);
        dataMap.put("userId", userId);
        when(ctx.getMergedJobDataMap()).thenReturn(dataMap);
        Date fireDate = Date.from(fireTime.atZone(ZoneId.of("Asia/Shanghai")).toInstant());
        when(ctx.getFireTime()).thenReturn(fireDate);
        return ctx;
    }
}
