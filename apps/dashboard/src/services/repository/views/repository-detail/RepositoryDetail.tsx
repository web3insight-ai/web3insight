import ClientOnly from "$/ClientOnly";
import ReactECharts from "echarts-for-react";
import { UserCheck } from "lucide-react";
import RepositoryHeaderWidget from "~/repository/widgets/repository-header";

import { toChartMonths } from "./helper";
import type { RepositoryDetailProps } from "./typing";

function RepositoryDetail({
  repository,
  activeDevelopers,
}: RepositoryDetailProps) {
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
  const previousMonth = chartMonths.at(-2);
  const activeDeveloperChange =
    latestActiveDeveloper && previousMonth && previousMonth.developers !== null
      ? latestActiveDeveloper.developers - previousMonth.developers
      : null;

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
          <div className="flex items-start justify-between">
            <div className="flex items-center gap-2">
              <UserCheck size={14} className="text-fg-subtle" />
              <div>
                <h3 className="text-sm font-medium text-fg">
                  Active Developers
                </h3>
                <p className="text-xs text-fg-muted">
                  {latestActiveDeveloper ? (
                    <>
                      Data through{" "}
                      {formatMonthLabel(latestActiveDeveloper.month)}
                      <span className="ml-2">
                        Avg:{" "}
                        <span className="font-medium text-fg">
                          {averageActiveDevelopers}
                        </span>
                      </span>
                      <span className="ml-3">
                        Peak {formatMonthLabel(peakActiveDeveloper.month)}:{" "}
                        <span className="font-medium text-fg">
                          {peakActiveDeveloper.developers}
                        </span>
                      </span>
                      <span className="ml-3">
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
            {latestActiveDeveloper && (
              <div className="text-right">
                <p className="text-2xl font-semibold text-fg">
                  {latestActiveDeveloper.developers}
                </p>
                {previousMonth && activeDeveloperChange !== null && (
                  <p
                    className={`text-xs font-medium ${
                      activeDeveloperChange >= 0
                        ? "text-emerald-600 dark:text-emerald-400"
                        : "text-rose-600 dark:text-rose-400"
                    }`}
                  >
                    {activeDeveloperChange >= 0 ? "▲" : "▼"}{" "}
                    {Math.abs(activeDeveloperChange)} vs{" "}
                    {formatMonthLabel(previousMonth.month)}
                  </p>
                )}
              </div>
            )}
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
                        color: "#1F2937",
                        margin: 12,
                      },
                      axisTick: { show: false },
                    },
                    yAxis: {
                      type: "value",
                      name: "Developers",
                      nameTextStyle: {
                        fontSize: 9,
                        color: "#1F2937",
                      },
                      axisLabel: {
                        fontSize: 9,
                        color: "#1F2937",
                      },
                      axisTick: { show: false },
                      min: 0,
                      max: computedYAxisMax,
                      boundaryGap: [0, 0.1],
                      splitLine: {
                        lineStyle: {
                          color: "#E5E7EB",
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
                          color: "#0F172A",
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
