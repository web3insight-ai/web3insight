import { defineConfig } from 'vitest/config';

export default defineConfig({
  // Reason: source files import each other through the `@/*` tsconfig alias.
  resolve: { tsconfigPaths: true },
});
