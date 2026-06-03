import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import AutoImport from 'unplugin-auto-import/vite'
import Components from 'unplugin-vue-components/vite'
import { ElementPlusResolver } from 'unplugin-vue-components/resolvers'
import { fileURLToPath, URL } from 'node:url'

// Vite 配置：开发期代理 Java 后端（按 ADR 0002）
// /api  -> Java 后端 (用户/订单/调度)
// /agent -> Python Agent (模拟器池 — 独立 baseURL, 避开 Java 转发)
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const javaUrl = env.VITE_BACKEND_JAVA_URL || 'http://localhost:8080'
  const agentUrl = env.VITE_BACKEND_AGENT_URL || 'http://localhost:8000'

  return {
    plugins: [
      vue(),
      AutoImport({ resolvers: [ElementPlusResolver()] }),
      Components({ resolvers: [ElementPlusResolver()] }),
    ],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      host: '0.0.0.0',
      port: 5173,
      proxy: {
        '/api': {
          target: javaUrl,
          changeOrigin: true,
        },
        '/agent': {
          target: agentUrl,
          changeOrigin: true,
          // /agent/api/v1/pool/x -> http://agent:8000/api/v1/pool/x
          rewrite: (path) => path.replace(/^\/agent/, ''),
        },
      },
    },
  }
})
