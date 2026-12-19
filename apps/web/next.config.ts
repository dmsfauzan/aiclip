import type { NextConfig } from "next";

// dev memakai `.next`, test build memakai `.next-build` (lihat scripts/test.ps1)
// agar `next build` tidak merusak cache `next dev` yang sedang berjalan.
const nextConfig: NextConfig = {
  reactStrictMode: true,
  distDir: process.env.NEXT_DIST_DIR || ".next",
};

export default nextConfig;
