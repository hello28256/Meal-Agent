package com.mealagent.user;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Optional;

@Repository
public interface UserRepository extends JpaRepository<User, Long> {

    Optional<User> findByUnionid(String unionid);

    Optional<User> findByMiniappOpenid(String miniappOpenid);

    Optional<User> findByMpOpenid(String mpOpenid);

    Optional<User> findByAppOpenid(String appOpenid);

    boolean existsByUnionid(String unionid);

    boolean existsByMiniappOpenid(String miniappOpenid);

    /**
     * 取所有 status=ACTIVE 的用户（供 agent-python 启动时拉活跃租户列表）。
     * 仅返回 user_id 列表,不暴露昵称/unionid 等敏感字段 — 跟 agent 端契约一致。
     */
    List<User> findByStatus(User.Status status);
}
