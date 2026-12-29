import assert from "node:assert/strict";
import { globSync, readFileSync } from "node:fs";
import test from "node:test";

test("no build step fetches Google Fonts", () => {
  const src = `${import.meta.dirname}/../../`;
  const files = globSync("**/*.{ts,tsx}", { cwd: src });
  const offenders = files.filter((file) =>
    readFileSync(src + file, "utf8").includes("next/font/google"),
  );

  assert.ok(files.length > 0);
  assert.deepEqual(offenders, []);
});
