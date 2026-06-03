package com.mealagent.metrics;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.prometheus.PrometheusConfig;
import io.micrometer.prometheus.PrometheusMeterRegistry;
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
 */
@Configuration
public class PrometheusConfig {

    @Bean
    public MeterRegistryCustomizer<MeterRegistry> commonTags() {
        return registry -> registry.config().commonTags("application", "meal-agent-backend");
    }

    /** 显式声明 PrometheusMeterRegistry，避免 Spring 6 自动配置缺失。 */
    @Bean
    public PrometheusMeterRegistry prometheusMeterRegistry() {
        return new PrometheusMeterRegistry(PrometheusConfig.DEFAULT);
    }
}
