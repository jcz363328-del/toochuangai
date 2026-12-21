"use client";

import { useMemo, useState } from "react";
import type { EChartsOption } from "echarts";
import { compactMoney, percent } from "../lib/dashboard";
import { buildFiscalTrend, type FiscalOverviewPayload } from "../lib/fiscal-overview";
import EChart from "./EChart";

export default function FiscalTrend({ data, theme }: {
  data: FiscalOverviewPayload;
  theme: "dark" | "light";
}) {
  const [fullPeriod, setFullPeriod] = useState(data.period.elapsedMonths < 2);
  const fullLabel = data.filters.periodType === "annual" ? "全年" : "全季";
  const hasFuture = data.period.targetProrated || data.period.elapsedMonths < data.monthly.length;
  const showFull = !data.period.elapsedMonths || (hasFuture && fullPeriod);
  const option = useMemo<EChartsOption>(() => {
    const rows = buildFiscalTrend(data, showFull);
    const dark = theme === "dark";
    const ink = dark ? "#afbed5" : "#586b85";
    const line = dark ? "#2c3b50" : "#e0e6ef";
    const actual = dark ? "#80acff" : "#326bed";
    const plan = dark ? "#91a4c5" : "#7a8eae";
    const axisFormat = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
    const inTenThousands = (value: number) => axisFormat.format(value / 10000);
    const endLabel = (color: string) => ({
      show: true, color, fontSize: 12, fontWeight: 600, distance: 7,
      formatter: ({ value }: { value: unknown }) => inTenThousands(Number(value)),
    });

    return {
      backgroundColor: "transparent",
      animationDuration: 350,
      grid: { left: 0, top: 15, right: 68, bottom: 4, containLabel: true },
      tooltip: {
        trigger: "axis",
        confine: true,
        formatter: (params: unknown) => {
          const index = (Array.isArray(params) ? params[0] : params)?.dataIndex;
          const row = rows[index];
          if (!row) return "";
          const cumulativeActual = row.actual;
          const cumulativeTarget = row.monthEndTarget;
          const completionRate = cumulativeActual !== null && cumulativeTarget !== null && cumulativeTarget > 0
            ? cumulativeActual / cumulativeTarget : null;
          const lineItem = (label: string, text: string) =>
            `${label}<span style="float:right;margin-left:20px;font-weight:600">${text}</span>`;
          return [
            `<b>${row.label}</b>`,
            row.actual !== null && lineItem("累计实绩", compactMoney(row.actual)),
            row.plan !== null && lineItem("累计计划", compactMoney(row.plan)),
            row.plan !== cumulativeTarget && cumulativeTarget !== null && lineItem("月末累计目标", compactMoney(cumulativeTarget)),
            completionRate !== null && lineItem("月末目标完成占比", percent(completionRate)),
          ].filter(Boolean).join("<br/>");
        },
      },
      xAxis: {
        type: "category", boundaryGap: rows.length === 1, data: rows.map(row => row.label),
        axisLabel: { color: ink, fontSize: 12, margin: 12, showMaxLabel: true, hideOverlap: true },
        axisTick: { show: false }, axisLine: { lineStyle: { color: line } },
      },
      yAxis: {
        type: "value", splitNumber: 4,
        axisLabel: { color: ink, fontSize: 11, formatter: inTenThousands },
        splitLine: { lineStyle: { color: line, type: "dashed" } },
      },
      series: [
        {
          name: "累计计划", type: "line", symbol: "circle", symbolSize: 5,
          itemStyle: { color: plan }, lineStyle: { type: "dashed", width: 2 },
          endLabel: endLabel(ink), labelLayout: { moveOverlap: "shiftY" },
          data: rows.map(row => row.plan),
        },
        {
          name: "累计实绩", type: "line", symbol: "circle", symbolSize: 7,
          itemStyle: { color: actual }, lineStyle: { width: 3 },
          areaStyle: {
            color: {
              type: "linear", x: 0, y: 0, x2: 0, y2: 1,
              colorStops: [{ offset: 0, color: actual + "55" }, { offset: 1, color: actual + "04" }],
            },
          },
          endLabel: endLabel(actual), labelLayout: { moveOverlap: "shiftY" },
          data: rows.map(row => row.actual),
        },
      ],
    };
  }, [data, showFull, theme]);

  return (
    <article className="fiscal-panel fiscal-trend">
      <div className="fiscal-chart-head">
        <h2>累计趋势 <small>万美元</small></h2>
        {hasFuture && data.period.elapsedMonths > 0 && (
          <div className="fiscal-switch" role="group" aria-label="趋势显示区间">
            <button type="button" aria-pressed={!showFull} onClick={() => setFullPeriod(false)}>至今</button>
            <button type="button" aria-pressed={showFull} onClick={() => setFullPeriod(true)}>{fullLabel}</button>
          </div>
        )}
      </div>
      <div className="fiscal-key">
        <span><i className="key-actual" />累计实绩</span>
        <span><i className="key-plan" />累计计划</span>
      </div>
      <EChart option={option} theme={theme} height="var(--fiscal-plot)" ariaLabel={`${data.filters.periodLabel}累计目标与累计实绩折线图，${showFull ? fullLabel : "至今"}，单位万美元`} />
    </article>
  );
}
