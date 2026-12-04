import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    // 与后端 CORS 白名单对齐（backend/config.py 里列了 5173）。
    // strictPort: 端口被占时直接报错，而不是悄悄换到 5273——换了端口浏览器
    // 的 Origin 就变了，会被 CORS 挡住，表现成「后端明明在跑却连不上」。
    port: 5173,
    strictPort: true,
  },
});
