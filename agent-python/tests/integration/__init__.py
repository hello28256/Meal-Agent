"""Integration tests for the meal-agent agent service.

全链路 mock,不连真机/真 VLM/真 Redis,验证点餐主流程的 5 个关键场景:

- A: 正常流程 — mock VLM 给出 tap → 状态机推进到 NOTIFY_USER
- B: 拟人化动作 — click 前后延迟在 800-2500ms 范围
- C: 异常自愈 — phash 不变 → retry_slow → 第二次成功
- D: 风控弹窗 — 风险关键词 → handoff_to_user(PAUSED)
- E: 验证码 — 滑块关键词 → handoff_to_user(PAUSED) + 30 min Redis 冷却

Mock 策略:
- VLM: monkeypatch 替换 VLMEngine.decide 为受控 AsyncMock
- ADB: monkeypatch 替换 DeviceSession + 内部 device 句柄
- Redis: fakeredis.aioredis.FakeRedis 替换真实连接
- 时间: freezegun 冻结时间,验证 TTL 精确
- Java HTTP: 自定义 _FakeAsyncClient 模拟 /api/v1/notify/handoff
"""
