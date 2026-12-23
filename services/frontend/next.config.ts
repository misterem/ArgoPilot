import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  /* config options here */
  // Set only by the Dockerfile: `next start` (production's systemd unit, Playwright) does not support standalone.
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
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
