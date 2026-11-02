import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 화면은 같은 주소의 /api, /health 로 요청하고 여기서 백엔드(8000)로 넘긴다.
// 실시간 이벤트(SSE)도 그대로 흘려보낸다. 백엔드 주소는 환경변수로 바꿀 수 있다.
const backend = process.env.SHRIMP_BACKEND_URL || "http://localhost:8000";
const proxy = { "/api": { target: backend, changeOrigin: true }, "/health": { target: backend, changeOrigin: true } };
// 조원 공유용 Cloudflare 임시 터널 주소(*.trycloudflare.com)에서 접속을 허용한다
const allowedHosts = [".trycloudflare.com"];

// 포트는 5500 고정(백엔드 CORS 가 5500 을 허용)
export default defineConfig({
  plugins: [react()],
  server: { port: 5500, strictPort: true, proxy, allowedHosts },
  preview: { port: 5500, strictPort: true, proxy, allowedHosts },
  test: { environment: "jsdom", include: ["src/**/*.test.{js,jsx}"] },
});
