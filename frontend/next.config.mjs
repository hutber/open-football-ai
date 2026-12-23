const port = Number(process.env.TOUCHLINE_API_PORT || 8766);
const backend = "http://127.0.0.1:" + port;

export default {
  reactStrictMode: true,
  agentRules: false,
  devIndicators: false,
  poweredByHeader: false,
  distDir: process.env.TOUCHLINE_DIST_DIR || ".next",
  turbopack: { root: process.cwd() },
  experimental: { agentUpgrade: false, proxyTimeout: 30 * 60 * 1000 },
  async rewrites() {
    return ["/api/:path*", "/g/:path*", "/status", "/state", "/favicon.ico"].map((source) => ({
      source,
      destination: backend + source,
    }));
  },
  async headers() {
    return [
      {
        source: "/((?!_next/).*)",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "X-Content-Type-Options", value: "nosniff" },
        ],
      },
    ];
  },
};
