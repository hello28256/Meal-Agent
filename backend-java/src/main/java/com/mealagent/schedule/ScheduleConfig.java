package com.mealagent.schedule.config;

import com.mealagent.schedule.ScheduleJobService;
import net.javacrumbs.shedlock.provider.redis.spring.RedisLockProvider;
import net.javacrumbs.shedlock.spring.annotation.EnableSchedulerLock;
import org.quartz.Scheduler;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.data.redis.connection.RedisConnectionFactory;
import org.springframework.scheduling.annotation.EnableScheduling;

import javax.sql.DataSource;

/**
 * 调度系统总配置 (按 ADR 0005 §3)
 * <pre>
 *   - @EnableSchedulerLock + RedisLockProvider: 用户级串行锁
 *   - spring.quartz.* 集群配置在 application.yml (jobStoreTX, isClustered, Asia/Shanghai, DoNothing)
 *   - Quartz DataSource 复用 Spring 的 DataSource
 * </pre>
 */
@Configuration
@EnableScheduling
@EnableSchedulerLock(defaultLockAtMostFor = "PT30S")
public class ScheduleConfig {

    /**
     * 告诉 Quartz 用 Spring 的 DataSource (复用连接池).
     * 避免 Quartz 内部另起一份数据源.
     */
    @Bean
    public org.springframework.boot.autoconfigure.quartz.SchedulerFactoryBeanCustomizer quartzDataSourceCustomizer(
            DataSource dataSource) {
        return factory -> factory.setDataSource(dataSource);
    }

    /**
     * ShedLock Redis LockProvider (按 ADR 0005 §3)
     * 锁键统一存到 Redis DB 0, key 形如 "shedlock:&lt;name&gt;"
     */
    @Bean
    public RedisLockProvider redisLockProvider(RedisConnectionFactory factory) {
        return new RedisLockProvider(factory);
    }

    /**
     * next_fire_time 冗余列每 30s 写回 (按 ADR 0005 §3)
     * <p>
     * 列表查询 / 看板用 schedule_job.next_fire_time 排, 不必实时算 Cron.
     */
    @Bean
    public NextFireTimeRefresher nextFireTimeRefresher(Scheduler quartzScheduler,
                                                       ScheduleJobService scheduleJobService,
                                                       com.mealagent.schedule.ScheduleJobRepository jobRepository) {
        return new NextFireTimeRefresher(quartzScheduler, scheduleJobService, jobRepository);
    }
}
