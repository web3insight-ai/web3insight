type MonthlyDevelopers = { month: string; developers: number };

// The chart is drawn on a canvas, where the page's CSS colours don't reach.
export const chartColors = {
  light: { axis: "#1F2937", value: "#0F172A", grid: "#E5E7EB" },
  dark: { axis: "#818886", value: "#DBDFDE", grid: "#2F3433" },
};

// The months to chart: at most 12, from the first to the last one with data.
// Counting back from today instead would draw months nobody has counted as 0.
// A month missing in between keeps its place on the axis but has no value.
export function toChartMonths(entries: MonthlyDevelopers[]) {
  const developersByMonth = new Map(
    entries.map(({ month, developers }) => [month, developers]),
  );
  const lastMonth = [...developersByMonth.keys()].sort().at(-1);
  if (!lastMonth) {
    return [];
  }

  const [year, month] = lastMonth.split("-").map(Number);
  const months = Array.from({ length: 12 }, (_, index) =>
    new Date(Date.UTC(year, month - 12 + index, 1)).toISOString().slice(0, 7),
  );

  return months
    .slice(months.findIndex((key) => developersByMonth.has(key)))
    .map((key) => ({
      month: key,
      developers: developersByMonth.get(key) ?? null,
    }));
}
