import type { NextConfig } from "next";

// 에이전트 서버 주소. 로컬 서버를 쓰려면 web/.env.local 에 AGENT_API_URL=http://localhost:8000
const AGENT_API_URL = (process.env.AGENT_API_URL || "https://agent-api.sunghoyaaa.com").replace(/\/$/, "");

// 장애 스위치 서버 주소 (이슈 #24). 로컬 서버를 쓰려면 web/.env.local 에 FAULT_API_URL=http://localhost:8001
const FAULT_API_URL = (process.env.FAULT_API_URL || "https://otel.sunghoyaaa.com").replace(/\/$/, "");

// 조사 보고서·RunBook 서버 주소 (이슈 #49). 승인 화면의 "참고한 RunBook / 저장됨 / 점수" 에 쓴다.
const REPORTS_API_URL = (process.env.REPORTS_API_URL || "https://otel.sunghoyaaa.com/reports/api").replace(/\/$/, "");

const nextConfig: NextConfig = {
  // 브라우저는 같은 주소의 /agent-api/* 로 부르고, Next.js 가 에이전트 서버로 넘겨준다.
  // 그래서 화면이 어느 주소(포트)에서 떠 있어도 에이전트 서버의 CORS 설정과 상관없이 붙는다.
  async rewrites() {
    return [
      { source: "/agent-api/:path*", destination: `${AGENT_API_URL}/:path*` },
      { source: "/fault-api/:path*", destination: `${FAULT_API_URL}/:path*` },
      { source: "/reports-api/:path*", destination: `${REPORTS_API_URL}/:path*` },
    ];
  },
  // 압축을 켜 두면 Next.js 가 /agent-api/status 의 실시간 이벤트(SSE)를 gzip 으로 모았다가 보내서
  // 브라우저에 이벤트가 바로 오지 않는다. (Vercel 에 올리면 압축은 Vercel 이 따로 한다)
  compress: false,
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
