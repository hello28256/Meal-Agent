package com.mealagent.order;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

@Repository
public interface MeituanAccountRepository extends JpaRepository<MeituanAccount, Long> {
}
