package com.mealagent.billing;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface RedeemCodeRepository extends JpaRepository<RedeemCode, Long> {
    Optional<RedeemCode> findByCode(String code);
}
