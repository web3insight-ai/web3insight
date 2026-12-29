import ClientOnly from "$/ClientOnly";
import ReactECharts from "echarts-for-react";
import { UserCheck } from "lucide-react";
import { useTheme } from "next-themes";
import RepositoryHeaderWidget from "~/repository/widgets/repository-header";

import { chartColors, toChartMonths } from "./helper";
import type { RepositoryDetailProps } from "./typing";

function RepositoryDetail({
  repository,
  activeDevelopers,
}: RepositoryDetailProps) {
  const { resolvedTheme } = useTheme();
  const colors = chartColors[resolvedTheme === "dark" ? "dark" : "light"];

  const formatMonthLabel = (value: string) => {
    const [year, month] = value.split("-");
    if (!year || !month) {
      return value;
    }

    const monthIndex = Number.parseInt(month, 10) - 1;
    if (Number.isNaN(monthIndex)) {
      return value;
    }

    try {
      return new Intl.DateTimeFormat("en-US", {
        year: "numeric",
        month: "short",
        timeZone: "UTC",
      }).format(new Date(Date.UTC(Number.parseInt(year, 10), monthIndex, 1)));
    } catch {
      return value;
    }
  };

  const chartMonths = toChartMonths(activeDevelopers ?? []);
  const activeDeveloperChartValues = chartMonths.map(
    ({ developers }) => developers,
  );
  const monthsWithData = chartMonths.flatMap(({ month, developers }) =>
    developers === null ? [] : [{ month, developers }],
  );

  const latestActiveDeveloper = monthsWithData.at(-1);

  const averageActiveDevelopers = Math.round(
    monthsWithData.reduce((sum, { developers }) => sum + developers, 0) /
      monthsWithData.length,
  );

  const peakActiveDeveloper = monthsWithData.reduce(
    (peak, entry) => (entry.developers > peak.developers ? entry : peak),
    monthsWithData[0],
  );

  const activeDeveloperAxisLabels = chartMonths.map(({ month }) =>
    formatMonthLabel(month),
  );

  const maxActiveDeveloperValue = peakActiveDeveloper?.developers ?? 0;
  const computedYAxisMax =
    maxActiveDeveloperValue > 0
      ? Math.max(10, Math.ceil(maxActiveDeveloperValue / 10) * 10)
      : 10;

  return (
    <div className="w-full max-w-content mx-auto px-6 py-8">
      <div className="animate-fade-in">
        <RepositoryHeaderWidget className="mb-4" repository={repository} />
      </div>
      <div className="animate-slide-up mb-4" style={{ animationDelay: "40ms" }}>
        <div className="rounded-[2px] border border-rule bg-bg-raised p-4">
          <div className="flex items-center gap-2">
            <UserCheck size={14} className="shrink-0 text-fg-subtle" />
            <div>
              <h3 className="text-sm font-medium text-fg">
                Active Developers
              </h3>
              <p className="flex flex-wrap gap-x-3 text-xs text-fg-muted">
                {latestActiveDeveloper ? (
                  <>
                    <span>
                      Last month with activity:{" "}
                      {formatMonthLabel(latestActiveDeveloper.month)}
                    </span>
                    <span>
                      Avg:{" "}
                      <span className="font-medium text-fg">
                        {averageActiveDevelopers}
                      </span>
                    </span>
                    <span>
                      Peak {formatMonthLabel(peakActiveDeveloper.month)}:{" "}
                      <span className="font-medium text-fg">
                        {peakActiveDeveloper.developers}
                      </span>
                    </span>
                    <span>
                      Months:{" "}
                      <span className="font-medium text-fg">
                        {monthsWithData.length}
                      </span>
                    </span>
                  </>
                ) : (
                  "No analytics data."
                )}
              </p>
            </div>
          </div>
          <div className="mt-3 flex flex-wrap gap-3 text-xs text-fg-muted" />
          {latestActiveDeveloper && (
            <ClientOnly>
              <div className="mt-4 h-[280px]">
                <ReactECharts
                  option={{
                    grid: {
                      left: "6%",
                      right: "3%",
                      top: "10%",
                      bottom: "2%",
                      containLabel: true,
                    },
                    tooltip: {
                      trigger: "axis",
                      fontSize: 10,
                    },
                    xAxis: {
                      type: "category",
                      data: activeDeveloperAxisLabels,
                      axisLabel: {
                        interval: 0,
                        rotate: 45,
                        fontSize: 9,
                        color: colors.axis,
                        margin: 12,
                      },
                      axisTick: { show: false },
                    },
                    yAxis: {
                      type: "value",
                      name: "Developers",
                      nameTextStyle: {
                        fontSize: 9,
                        color: colors.axis,
                      },
                      axisLabel: {
                        fontSize: 9,
                        color: colors.axis,
                      },
                      axisTick: { show: false },
                      min: 0,
                      max: computedYAxisMax,
                      boundaryGap: [0, 0.1],
                      splitLine: {
                        lineStyle: {
                          color: colors.grid,
                          opacity: 0.5,
                        },
                      },
                    },
                    series: [
                      {
                        data: activeDeveloperChartValues,
                        type: "bar",
                        itemStyle: {
                          color: "#0D9488",
                        },
                        barWidth: "45%",
                        emphasis: {
                          focus: "series",
                          itemStyle: {
                            color: "#0F766E",
                          },
                        },
                        label: {
                          show: true,
                          position: "top",
                          formatter: ({ value }: { value: number }) =>
                            (value ?? 0).toString(),
                          fontSize: 10,
                          color: colors.value,
                        },
                      },
                    ],
                  }}
                  style={{ height: "100%", width: "100%" }}
                />
              </div>
            </ClientOnly>
          )}
        </div>
      </div>
    </div>
  );
}

export default RepositoryDetail;
