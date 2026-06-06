package com.mealagent.billing;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

public interface SubscriptionRepository extends JpaRepository<Subscription, Long> {

    /**
     * 找某用户当前生效的订阅 (expires_at > now)。
     * 用 MAX(expires_at) 取最新一条 (PRO 续费时可能有重叠窗口)。
     */
    @Query("SELECT s FROM Subscription s WHERE s.userId = :userId AND s.expiresAt > :now ORDER BY s.expiresAt DESC")
    List<Subscription> findActiveByUser(@Param("userId") Long userId, @Param("now") java.time.LocalDateTime now);

    default Optional<Subscription> findCurrentByUser(Long userId) {
        LocalDateTime now = LocalDateTime.now();
        return findActiveByUser(userId, now).stream().findFirst();
    }
}
