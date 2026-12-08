import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: process.env.CLOUDFLARE_STATIC_EXPORT === "1" ? "export" : "standalone",
  outputFileTracingRoot: process.cwd(),
};

export default nextConfig;
