package com.mealagent.user;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

import java.util.Optional;

@Repository
public interface UserRepository extends JpaRepository<User, Long> {

    Optional<User> findByUnionid(String unionid);

    Optional<User> findByMiniappOpenid(String miniappOpenid);

    Optional<User> findByMpOpenid(String mpOpenid);

    Optional<User> findByAppOpenid(String appOpenid);

    boolean existsByUnionid(String unionid);

    boolean existsByMiniappOpenid(String miniappOpenid);
}
