package com.mealagent.pool;

import org.springframework.boot.web.client.RestTemplateBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.client.RestTemplate;

import java.time.Duration;

/**
 * Pool 客户端配置。
 * <p>
 * 阶段 3.5.1 用 RestTemplate (同步), WebClient 在阶段 3.6 异步上报结果时再加。
 */
@Configuration
public class PoolConfig {

    /**
     * 模拟器池管理端的 HTTP 客户端。
     * 连接超时 2s, 读超时 10s (slot_dead 之类回调用短超时, 心跳类用稍长)。
     */
    @Bean
    public RestTemplate poolRestTemplate(RestTemplateBuilder builder) {
        return builder
                .setConnectTimeout(Duration.ofSeconds(2))
                .setReadTimeout(Duration.ofSeconds(10))
                .build();
    }
}
