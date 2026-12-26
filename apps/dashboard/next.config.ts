import type { NextConfig } from "next";
import { env } from "./src/env";

void env;

const nextConfig: NextConfig = {
  // Next 16.3 drops a file the standalone step reads when a build adapter is set, and Vercel sets one
  // (vercel/next.js#96646). Vercel does not use the standalone output; the Dockerfile does.
  output: process.env.VERCEL ? undefined : "standalone",
  typescript: {
    ignoreBuildErrors: true, // Temporarily ignore for migration validation
  },
  async redirects() {
    return [
      {
        source: "/:path*",
        has: [{ type: "host", value: "dash.dev.web3insight.ai" }],
        destination: "https://dash.web3insight.ai/:path*",
        statusCode: 301,
      },
    ];
  },
  // Note: eslint config is no longer supported in next.config.ts in Next.js 16
  // Use eslint command directly or configure in .eslintrc.cjs

  // Optimize barrel file imports for better tree-shaking
  // Automatically transforms imports to direct imports at build time
  experimental: {
    optimizePackageImports: [
      "lucide-react",
      "@nextui-org/react",
      "recharts",
      "framer-motion",
      "date-fns",
      "@json-render/react",
    ],
  },

  // External packages that should not be bundled by server components.
  // Reason: pg powers the copilot DB; pino + its transports are pulled in
  // transitively by @privy-io/react-auth → @walletconnect/logger and only
  // need to be marked external so webpack skips bundling their dependency
  // trees (saves peak memory); @json-render/core is used by pipeJsonRender
  // in the chat route. kysely was removed with the Drizzle migration.
  serverExternalPackages: [
    "pino",
    "pino-pretty",
    "thread-stream",
    "sonic-boom",
    "fastbench",
    "encoding",
    "pg",
    "@json-render/core",
  ],

  // Turbopack configuration
  turbopack: {
    // Turbopack handles most optimizations automatically
    // Note: Some dependencies (e.g., WalletConnect with pino) may have compatibility issues
    // Use --webpack flag for production builds if needed
  },

  // Reason: Webpack config kept for backward compatibility when using --webpack flag.
  // Default production build uses Turbopack (next build without --webpack).
  webpack: (config, { isServer, webpack }) => {
    config.resolve.fallback = {
      ...config.resolve.fallback,
      fs: false,
      net: false,
      tls: false,
      crypto: false,
    };

    // Externalize server-only packages that shouldn't be bundled for client
    if (!isServer) {
      config.externals.push({
        "pino-pretty": "pino-pretty",
        encoding: "encoding",
      });
    }

    // Note: WalletConnect modules should be bundled for production build

    // Ignore optional dependencies that cause build issues
    config.plugins = config.plugins || [];
    config.plugins.push(
      new webpack.IgnorePlugin({
        resourceRegExp: /^(pino-pretty|encoding)$/,
      }),
    );

    return config;
  },

  // Images domain configuration
  images: {
    remotePatterns: [
      {
        protocol: "https",
        hostname: "avatars.githubusercontent.com",
      },
      {
        protocol: "https",
        hostname: "github.com",
      },
    ],
  },
};

export default nextConfig;
