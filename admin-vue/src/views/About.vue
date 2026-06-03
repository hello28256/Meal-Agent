<script setup lang="ts">
const docs = [
  { title: '整体架构', href: '/docs/architecture.md' },
  { title: 'ADR 0001: 语言栈选型', href: '/docs/adr/0001-语言栈选型.md' },
  { title: 'ADR 0002: 前后端通信协议', href: '/docs/adr/0002-前后端通信协议.md' },
  { title: 'ADR 0003: Java 与 Python 通信方式', href: '/docs/adr/0003-Java与Python通信方式.md' },
]
</script>

<template>
  <el-card>
    <template #header>关于 Meal-Agent</template>
    <p>一个"用 AI Agent 帮你随机点外卖 + 定时下单"的微信小程序 + 后台服务。</p>
    <h3>架构文档</h3>
    <ul>
      <li v-for="d in docs" :key="d.href">
        <a :href="d.href" target="_blank">{{ d.title }}</a>
      </li>
    </ul>
  </el-card>
</template>
