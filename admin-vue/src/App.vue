<script setup lang="ts">
/**
 * 根组件 — 仅渲染路由出口
 * 登录页单独走 /login (无 layout)
 * 其余页面由 MainLayout 包裹
 */
</script>

<template>
  <RouterView />
</template>

<style>
/* 全局基础样式由 style.css 提供 */
</style>
