import assert from "node:assert/strict";
import test from "node:test";

import { toChartMonths } from "./helper.ts";

const months = (...entries) =>
  entries.map(([month, developers]) => ({ month, developers }));

test("ends at the last month with data, not today", () => {
  const chart = toChartMonths(months(["2026-01", 26], ["2026-02", 6]));

  assert.deepEqual(chart, months(["2026-01", 26], ["2026-02", 6]));
});

test("a month missing in between has no value instead of 0", () => {
  const chart = toChartMonths(months(["2025-11", 3], ["2026-01", 4]));

  assert.deepEqual(chart, months(["2025-11", 3], ["2025-12", null], ["2026-01", 4]));
});

test("keeps the 12 months up to the last one, in order", () => {
  const chart = toChartMonths(
    months(["2026-02", 6], ["2025-02", 9], ["2025-03", 62]),
  );

  assert.equal(chart.length, 12);
  assert.deepEqual(chart[0], { month: "2025-03", developers: 62 });
  assert.deepEqual(chart[11], { month: "2026-02", developers: 6 });
});

test("no data gives no months", () => {
  assert.deepEqual(toChartMonths([]), []);
});
