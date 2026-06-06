package com.mealagent.metrics;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.boot.actuate.autoconfigure.metrics.MeterRegistryCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Prometheus 抓取配置（按 ADR 0006 §5）。
 * <p>
 * 暴露 /actuator/prometheus 端点。
 * Spring Boot Actuator + micrometer-registry-prometheus 自动配置。
 * <p>
 * 这里加一个 commonTags: application=meal-agent（区分多服务实例）。
 * <p>
 * 命名冲突: micrometer 的 PrometheusConfig 跟本类同名，
 * 内部用全限定名 io.micrometer.prometheus.PrometheusConfig 引用。
 */
@Configuration
public class CommonTagsConfig {

    @Bean
    public MeterRegistryCustomizer<MeterRegistry> commonTags() {
        return registry -> registry.config().commonTags("application", "meal-agent-backend");
    }

    // 移除显式 PrometheusMeterRegistry bean — 与 Spring Boot Actuator 的
    // PrometheusMetricsExportAutoConfiguration#prometheusConfig bean 名字冲突。
    // 让 Spring Boot 自动配置接管即可。
}
