"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { EChartsOption } from "echarts";
import {
  CalendarBlankIcon, ClockIcon, FlagIcon, SortAscendingIcon, SortDescendingIcon, TrendDownIcon, TrendUpIcon, UsersIcon,
} from "@phosphor-icons/react";
import EChart from "./EChart";
import FiscalTrend from "./FiscalTrend";
import { compactMoney, percent } from "../lib/dashboard";
import {
  buildPeriodTimeline,
  fetchFiscalOverview,
  sortFiscalRates,
  type FiscalOverviewPayload,
  type FiscalRankingRow,
} from "../lib/fiscal-overview";

type Theme = "light" | "dark";
type PeriodType = FiscalOverviewPayload["filters"]["periodType"];
type AmountUnit = "美元" | "万美元";

const monthLabel = (period: string) => `${Number(period.slice(5, 7))}月`;
const tenThousandFormat = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
function amountLabel(value: number | null, unit: AmountUnit) {
  if (value === null || !Number.isFinite(value)) return "—";
  return unit === "美元" ? compactMoney(value) : tenThousandFormat.format(value / 10000);
}
function gapLabel(value: number | null, unit: AmountUnit, visible = true, gapRate: number | null = null) {
  const gap = visible ? value : gapRate;
  if (gap === null) return "—";
  if (gap === 0) return "已达标";
  const amount = visible ? amountLabel(Math.abs(gap), unit) : percent(Math.abs(gap));
  return `${gap < 0 ? "超额" : "缺口"} ${amount}`;
}

function DepartmentRates({ rows, title }: { rows: FiscalRankingRow[]; title: string }) {
  const [ascending, setAscending] = useState(true);
  const sorted = sortFiscalRates(rows, ascending);
  const rates = rows.flatMap(row => row.achievementRate === null ? [] : [row.achievementRate]);
  const achieved = rates.filter(rate => rate >= 1).length;
  const scale = Math.max(1.1, ...rates);
  const goal = `${100 / scale}%`;

  return (
    <article className="fiscal-panel fiscal-rates">
      <div className="fiscal-chart-head">
        <h2>{title}</h2>
        {rates.length > 1 && (
          <button type="button" className="fiscal-sort" onClick={() => setAscending(!ascending)}
            aria-label={`达成率${ascending ? "从低到高" : "从高到低"}，点击切换排序`}>
            {ascending ? <SortAscendingIcon /> : <SortDescendingIcon />}
            {ascending ? "从低到高" : "从高到低"}
          </button>
        )}
      </div>
      <div className="fiscal-key">
        <span><i className="key-good" />{achieved} 个达标</span>
        <span><i className="key-under" />{rates.length - achieved} 个未达标</span>
        {rates.length < rows.length && <span>{rows.length - rates.length} 个暂无指标</span>}
      </div>
      {rows.length ? (
        <div className="fiscal-rate-list" aria-live="polite">
          <div className="fiscal-rate-scale"><span style={{ left: goal }}>100%</span></div>
          {sorted.map(row => (
            <div key={row.key} className={`fiscal-rate${(row.achievementRate ?? 0) >= 1 ? " is-achieved" : ""}`}>
              <span title={row.name}>{row.name}</span>
              <div className="fiscal-rate-meter" aria-hidden="true">
                <i style={{ width: `${100 * Math.max(row.achievementRate ?? 0, 0) / scale}%` }} />
                <em style={{ left: goal }} />
              </div>
              <b>{percent(row.achievementRate)}</b>
            </div>
          ))}
        </div>
      ) : <div className="fiscal-empty">暂无达成数据</div>}
    </article>
  );
}

function FiscalSummary({ data, unit, periodName }: {
  data: FiscalOverviewPayload;
  unit: AmountUnit;
  periodName: string;
}) {
  const { overall, filters, scope } = data;
  const timeline = buildPeriodTimeline(data.period, overall.periodCompletionRate);
  const annual = filters.periodType === "annual";
  const month = filters.periodType === "month";
  const mainTargetLabel = annual ? "财年总目标" : month ? "整月指标" : "整季指标";
  const gap = scope.canViewAmounts ? overall.gap : overall.gapRate;
  const ahead = gap !== null && gap < 0;
  const gapStyle = gap === null ? "" : gap <= 0 ? "is-ahead" : "is-gap";
  const remaining = overall.remainingToAnnual;
  const remainingValue = scope.canViewAmounts ? remaining : overall.remainingRate;
  const surpassed = remainingValue !== null && remainingValue < 0;
  const remainingLabel = surpassed ? "全年已超额" : "全年还需完成";
  const rateLabel = month ? "整月完成率" : "计划达成率";
  const actualLabel = month ? "当月已完成" : "累计实绩";
  const days = annual ? timeline?.daysRemaining ?? 0 : 0;
  const amount = (value: number | null) => (
    <span title={value !== null && unit === "万美元" ? compactMoney(value) : undefined}>{amountLabel(value, unit)}</span>
  );
  const variance = timeline ? Number((timeline.variance * 100).toFixed(2)) : 0;

  return (
    <section className="fiscal-summary" aria-label={`${periodName}目标完成概览`}>
      <div className="fiscal-kpis">
        <article className="fiscal-kpi fiscal-kpi-main">
          <span><TrendUpIcon />{scope.canViewAmounts ? actualLabel : rateLabel}</span>
          <strong>{scope.canViewAmounts ? amount(overall.actual) : percent(overall.achievementRate)}</strong>
          <small>{scope.canViewAmounts
            ? <>{rateLabel} <b>{percent(overall.achievementRate)}</b></>
            : "金额按权限隐藏"}</small>
        </article>
        <article className={`fiscal-kpi ${gapStyle}`}>
          <span>{gapStyle === "is-ahead" ? <TrendUpIcon /> : <TrendDownIcon />}{month ? "整月目标" : "累计计划"}{ahead ? "超额" : "缺口"}{!scope.canViewAmounts && "占比"}</span>
          <strong>{gap === null ? "—" : scope.canViewAmounts ? amount(Math.abs(gap)) : percent(Math.abs(gap))}</strong>
          <small>{!scope.canViewAmounts ? "目标基准 100%" : month && overall.gapRate !== null
            ? <>{ahead ? "超出" : "还差"} <b>{percent(Math.abs(overall.gapRate))}</b></>
            : <>累计计划 <b>{amount(overall.ytdTarget)}</b></>}</small>
        </article>
        <article className="fiscal-kpi">
          <span><FlagIcon />{scope.canViewAmounts ? mainTargetLabel : "公司财年达成率"}</span>
          <strong>{scope.canViewAmounts ? amount(overall.periodTarget) : percent(data.overall.companyFiscalAchievementRate ?? data.overall.annualProgressRate)}</strong>
          <small>{scope.canViewAmounts ? timeline?.dateRange ?? filters.periodLabel : "财年累计实绩 ÷ 公司全年目标"}</small>
        </article>
        <article className="fiscal-kpi">
          <span><ClockIcon />{scope.canViewAmounts ? remainingLabel : surpassed ? "年度目标超额占比" : "年度目标剩余占比"}</span>
          <strong>{remainingValue === null ? "—" : scope.canViewAmounts ? amount(Math.abs(remainingValue)) : percent(Math.abs(remainingValue))}</strong>
          <small>{scope.canViewAmounts && days > 0 && remaining !== null && remaining > 0
            ? <>余 {days} 天 · 日均需 <b>{amount(remaining / days)}</b></>
            : <>财年已完成 <b>{percent(overall.annualProgressRate)}</b></>}</small>
        </article>
      </div>
      {timeline && (
        <div className="fiscal-time" aria-label={`${periodName}时间与目标完成对比`}>
          <div className="fiscal-time-head">
            <h2>{periodName}进度</h2>
            <span className="fiscal-done">已完成 <b>{percent(timeline.completion)}</b></span>
            <span className="fiscal-elapsed">时间已过 <b>{percent(timeline.timeProgress)}</b></span>
            <span className={`fiscal-delta ${variance >= 0 ? "is-ahead" : "is-gap"}`}>
              {variance === 0 ? "与时间进度持平" : <>
                {variance > 0 ? <TrendUpIcon /> : <TrendDownIcon />}
                {variance > 0 ? "领先" : "落后"}时间进度 <b>{Math.abs(variance).toFixed(2)}</b> 个百分点
              </>}
            </span>
          </div>
          <div className="fiscal-time-track" aria-hidden="true">
            <i style={{ width: `${timeline.fill * 100}%` }} />
            {timeline.timeProgress > timeline.fill && <span style={{
              left: `${timeline.fill * 100}%`, width: `${(timeline.timeProgress - timeline.fill) * 100}%`,
            }} />}
            <em style={{ left: `${timeline.timeProgress * 100}%` }} />
          </div>
        </div>
      )}
    </section>
  );
}

function LoadingState() {
  return (
    <div className="fiscal-state" role="status">
      <span className="fiscal-loader" aria-hidden="true" />
      <b>正在读取财年首页</b>
      <small>数据按月缓存，生成后将直接加载</small>
    </div>
  );
}

function DepartmentRankingList({ rows, canViewAmounts, unit, periodLabel, targetProrated }: {
  rows: FiscalRankingRow[];
  canViewAmounts: boolean;
  unit: AmountUnit;
  periodLabel: string;
  targetProrated?: boolean;
}) {
  return (
    <div className="fiscal-department-list" aria-label={`${periodLabel}部门达成率与缺口排名`}>
      <div className="fiscal-department-head"><span>排名</span><span>部门</span><span>达成额</span><span>{targetProrated ? "进度指标" : "指标"}</span><span>达成率</span><span>缺口</span></div>
      <ol>
        {rows.map((row) => (
          <li key={row.key}>
            <span className={`fiscal-rank fiscal-rank-${Math.min(row.rank, 4)}`}>{String(row.rank).padStart(2, "0")}</span>
            <span className="fiscal-department-name"><b>{row.name}</b><small>{row.stores} 家店</small></span>
            <span className="fiscal-department-amount">{canViewAmounts ? amountLabel(row.actual, unit) : "---"}</span>
            <span className="fiscal-department-amount">{canViewAmounts ? amountLabel(row.ytdTarget, unit) : "---"}</span>
            <strong className={(row.achievementRate ?? 0) >= 1 ? "is-achieved" : "is-unmet"}>{percent(row.achievementRate, 1)}</strong>
            <span className={(row.gapRate ?? row.gap ?? 0) <= 0 ? "is-ahead" : "is-gap"}>{gapLabel(row.gap, unit, canViewAmounts, row.gapRate)}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function StoreRankingGrid({ rows, canViewAmounts, unit }: {
  rows: FiscalRankingRow[];
  canViewAmounts: boolean;
  unit: AmountUnit;
}) {
  const progressScale = Math.max(1, ...rows.map((row) => row.achievementRate ?? 0));
  const goalPosition = Math.min(100 / progressScale, 100);

  return (
    <div className="fiscal-person-list" aria-label="店铺达成率完整排名">
      <div className="fiscal-person-head"><span>排名</span><span>店铺 / 负责人 / 所属部门</span><span>达成进度（标线 100%）</span><span>实际金额</span><span>目标金额</span><span>毛利率</span><span>达成率</span><span>缺口</span></div>
      <ol>
        {rows.map((row) => {
          const progressWidth = Math.min(Math.max(((row.achievementRate ?? 0) / progressScale) * 100, 0), 100);
          return (
            <li key={row.key}>
              <span className={`fiscal-rank fiscal-rank-${Math.min(row.rank, 4)}`}>{String(row.rank).padStart(2, "0")}</span>
              <span className="fiscal-person-name">
                <b>{row.name}</b>
                <small>{row.operator || "未分配负责人"}</small>
                <small>{row.department || "—"}</small>
              </span>
              <span className={`fiscal-person-progress ${(row.achievementRate ?? 0) >= 1 ? "is-achieved" : "is-unmet"}`} aria-label={`${row.name}达成进度 ${percent(row.achievementRate, 1)}，目标线 100%`}>
                <i style={{ width: `${progressWidth}%` }} />
                <em style={{ left: `${goalPosition}%` }} aria-hidden="true" />
              </span>
              <span className="fiscal-person-actual">{canViewAmounts ? amountLabel(row.actual, unit) : "---"}</span>
              <span className="fiscal-person-actual">{canViewAmounts ? amountLabel(row.ytdTarget, unit) : "---"}</span>
              <span className="fiscal-person-margin">{percent(row.grossMargin, 2)}</span>
              <strong className={(row.achievementRate ?? 0) >= 1 ? "is-achieved" : "is-unmet"}>{percent(row.achievementRate, 1)}</strong>
              <span className={(row.gapRate ?? row.gap ?? 0) <= 0 ? "is-ahead" : "is-gap"}>{gapLabel(row.gap, unit, canViewAmounts, row.gapRate)}</span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export default function FiscalOverview({ visible, theme }: { visible: boolean; theme: Theme }) {
  const [data, setData] = useState<FiscalOverviewPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [departmentFilter, setDepartmentFilter] = useState("");
  const [unit, setUnit] = useState<AmountUnit>("美元");
  const [periodType, setPeriodType] = useState<PeriodType>("annual");
  const [periodKey, setPeriodKey] = useState("");
  const requestIdRef = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++requestIdRef.current;
    setLoading(true);
    setError(null);
    try {
      const next = await fetchFiscalOverview({
        department: departmentFilter,
        periodType,
        period: periodKey,
      });
      if (requestId === requestIdRef.current) setData(next);
    } catch (reason) {
      if (requestId === requestIdRef.current) {
        setError(reason instanceof Error ? reason.message : "财年首页加载失败");
      }
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }, [departmentFilter, periodKey, periodType]);

  useEffect(() => {
    if (!visible) return;
    const frame = requestAnimationFrame(() => void load());
    return () => cancelAnimationFrame(frame);
  }, [load, visible]);

  const chartColors = theme === "dark"
    ? { text: "#aebbd0", line: "#34435c", target: "#92a8dd", actual: "#6da8ff", accent: "#80a2ff", achieved: "#44c5a0", unmet: "#efb35c" }
    : { text: "#65728a", line: "#e1e7f0", target: "#93a4c5", actual: "#315dc9", accent: "#496fdc", achieved: "#0ba480", unmet: "#e89a36" };
  const elapsedMonths = useMemo(() => data?.monthly.slice(0, data.period.elapsedMonths) ?? [], [data]);
  const departmentRows = useMemo(() => {
    const rows = data?.departments ?? [];
    if (data?.scope.role !== "member" || !data.scope.operator) return rows;
    return rows.map((row) => ({ ...row, name: data.scope.operator || row.name }));
  }, [data]);

  const monthlyRateOption = useMemo<EChartsOption>(() => ({
    backgroundColor: "transparent",
    animationDuration: 350,
    grid: { left: 4, right: 4, top: 24, bottom: 8, containLabel: true },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "shadow" },
      valueFormatter: (value) => {
        const rate = Number(value);
        return value != null && Number.isFinite(rate) ? percent(rate / 100) : "—";
      },
    },
    xAxis: {
      type: "category",
      data: elapsedMonths.map((row) => monthLabel(row.period)),
      axisLine: { lineStyle: { color: chartColors.line } },
      axisTick: { show: false },
      axisLabel: { color: chartColors.text, fontSize: 10 },
    },
    yAxis: {
      type: "value",
      min: 0,
      max: ({ max }) => Math.max(100, Math.ceil(max / 10) * 10),
      axisLabel: { color: chartColors.text, fontSize: 11, formatter: "{value}%" },
      splitLine: { lineStyle: { color: chartColors.line, type: "dashed" } },
    },
    series: [{
      type: "bar",
      barMaxWidth: 24,
      label: {
        show: true, position: "top", color: chartColors.text, fontSize: 11,
        backgroundColor: theme === "dark" ? "#151f2f" : "#fff",
        formatter: (params) => `${Number(params.value).toFixed(1)}%`,
      },
      markLine: {
        silent: true,
        symbol: "none",
        label: { show: false },
        lineStyle: { color: chartColors.target, type: "dashed", width: 1 },
        data: [{ yAxis: 100 }],
      },
      labelLayout: { hideOverlap: true },
      data: elapsedMonths.map((row) => row.achievementRate === null ? null : ({
        value: row.achievementRate * 100,
        itemStyle: {
          color: row.achievementRate >= 1 ? chartColors.achieved : chartColors.unmet,
          borderRadius: [4, 4, 0, 0],
        },
      })),
    }],
  }), [chartColors.achieved, chartColors.line, chartColors.target, chartColors.text, chartColors.unmet, elapsedMonths, theme]);

  const monthlyAmountOption = useMemo<EChartsOption>(() => {
    const month = data?.monthly[0];
    const comparison = month
      ? data?.filters.periodType === "month"
        ? [
            { label: "整月总指标", value: month.target, color: chartColors.target },
            { label: "当月已完成", value: month.actual, color: chartColors.actual },
          ]
        : [
            { label: "完整月指标", value: month.target, color: chartColors.target },
            ...(data?.period.targetProrated
              ? [{ label: "截至当日进度指标", value: month.targetToDate, color: chartColors.accent }]
              : []),
            { label: "实际完成", value: month.actual, color: chartColors.actual },
          ]
      : [];
    return {
      backgroundColor: "transparent",
      animationDuration: 350,
      grid: { left: 8, right: 10, top: 26, bottom: 8, containLabel: true },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        valueFormatter: (value) => {
          const amount = Number(value);
          return Number.isFinite(amount) ? compactMoney(amount) : "—";
        },
      },
      xAxis: {
        type: "category",
        data: comparison.map((item) => item.label),
        axisLine: { lineStyle: { color: chartColors.line } },
        axisTick: { show: false },
        axisLabel: { color: chartColors.text, fontSize: 12, interval: 0 },
      },
      yAxis: {
        type: "value",
        axisLabel: { color: chartColors.text, fontSize: 11, formatter: (value: number) => amountLabel(value, unit) },
        splitLine: { lineStyle: { color: chartColors.line, type: "dashed" } },
      },
      series: [{
        type: "bar",
        barMaxWidth: 44,
        label: {
          show: true,
          position: "top",
          color: chartColors.text,
          fontSize: 12,
          formatter: (params) => amountLabel(Number(params.value), unit),
        },
        data: comparison.map((item) => ({
          value: item.value,
          itemStyle: { color: item.color, borderRadius: [5, 5, 0, 0] },
        })),
      }],
    };
  }, [chartColors.accent, chartColors.line, chartColors.target, chartColors.text, chartColors.actual, data, unit]);

  const departmentGapOption = useMemo<EChartsOption>(() => {
    const rows = [...departmentRows]
      .sort((left, right) => (right.gap ?? 0) - (left.gap ?? 0))
      .reverse();
    return {
      backgroundColor: "transparent",
      animationDuration: 350,
      grid: { left: 8, right: 115, top: 8, bottom: 15, containLabel: true },
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        valueFormatter: (value) => gapLabel(Number(value), unit),
      },
      xAxis: {
        type: "value",
        axisLine: { show: true, lineStyle: { color: chartColors.line } },
        axisTick: { show: false },
        axisLabel: { color: chartColors.text, hideOverlap: true, fontSize: 11, formatter: (value: number) => amountLabel(value, unit) },
        splitLine: { lineStyle: { color: chartColors.line, type: "dashed" } },
      },
      yAxis: {
        type: "category",
        data: rows.map((row) => row.name),
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: chartColors.text, fontSize: 10 },
      },
      series: [{
        type: "bar",
        barWidth: 12,
        label: {
          show: true,
          position: "right",
          color: chartColors.text,
          fontSize: 11,
          formatter: (params) => gapLabel(Number(params.value), unit),
        },
        markLine: {
          silent: true,
          symbol: "none",
          label: { show: false },
          lineStyle: { color: chartColors.text, width: 1 },
          data: [{ xAxis: 0 }],
        },
        data: rows.map((row) => ({
          value: row.gap ?? 0,
          itemStyle: {
            color: (row.gap ?? 0) <= 0 ? chartColors.achieved : chartColors.unmet,
            borderRadius: (row.gap ?? 0) <= 0 ? [4, 0, 0, 4] : [0, 4, 4, 0],
          },
        })),
      }],
    };
  }, [chartColors.achieved, chartColors.line, chartColors.text, chartColors.unmet, departmentRows, unit]);

  if (!data && loading) return <LoadingState />;
  if (!data && error) {
    return (
      <div className="fiscal-state fiscal-state-error" role="alert">
        <b>财年首页暂时无法读取</b>
        <small>{error}</small>
        <button type="button" onClick={() => void load()}>重新加载</button>
      </div>
    );
  }
  if (!data) return null;

  const canViewAmounts = data.scope.canViewAmounts;
  const storeRows = data.stores ?? [];
  const isMonthView = data.filters.periodType === "month";
  const usesProratedTarget = data.period.targetProrated && !isMonthView;
  const rankingRateLabel = isMonthView ? "完成率" : `${usesProratedTarget ? "进度" : ""}达成率`;
  const latest = data.period.latestActualDate ?? "暂无实绩";
  const targetProgressNote = isMonthView
    ? "完成占比 = 当月实绩 ÷ 整月指标，不按数据日折算"
    : usesProratedTarget
      ? `当月指标按 ${data.period.targetElapsedDays}/${data.period.targetMonthDays} 天折算`
      : "当前筛选周期使用完整指标";
  const cumulativePeriodLabel = data.filters.periodType === "annual"
    ? data.period.latestActualDate ? `截至 ${latest} 累计` : latest
    : data.filters.periodLabel;
  const selectedDepartmentLabel = data.filters.department || (data.filters.departments.length > 1 ? "全部部门" : data.filters.departments[0] || "权限范围");
  const scopeDisplayLabel = data.scope.role === "member" && data.scope.operator
    ? data.scope.operator
    : selectedDepartmentLabel;
  const isMemberScope = data.scope.role === "member";
  const scopeMetricLabel = isMemberScope ? scopeDisplayLabel : "部门";
  const canFilterDepartments = data.filters.departments.length > 1;
  const selectedPeriodValue = periodKey || (data.filters.periodType === periodType ? data.filters.period : "");
  const periodName = data.filters.periodType === "annual"
    ? "财年"
    : data.filters.periodType === "quarter" ? "季度" : "月度";
  const unitNote = canViewAmounts ? ` · ${unit}` : "";
  const singleMonth = data.monthly.length === 1;
  const comparisonTitle = singleMonth ? `${data.filters.periodLabel}完成进度` : `${periodName}各月${rankingRateLabel}`;

  return (
    <div className="fiscal-overview" aria-busy={loading}>
      <div className="fiscal-heading">
        <div>
          <h1>{data.fiscalYear.replace("-", "–")} 财年目标总览</h1>
          <div className="fiscal-meta">
            <span><UsersIcon />{scopeDisplayLabel}</span>
            <span><CalendarBlankIcon />{data.period.latestActualDate ? `截至 ${latest}` : latest}</span>
            {usesProratedTarget && <span>{Number(latest.slice(5, 7))} 月目标按 {data.period.targetElapsedDays}/{data.period.targetMonthDays} 天折算</span>}
            {isMonthView && <span>按整月指标计算，不按日折算</span>}
            {loading && <span role="status">筛选计算中…</span>}
          </div>
        </div>

        <div className="fiscal-filters" aria-label="首页数据筛选">
          {canFilterDepartments && (
            <select aria-label="部门" value={departmentFilter} disabled={loading} onChange={event => setDepartmentFilter(event.target.value)}>
              <option value="">全部部门</option>
              {data.filters.departments.map(department => <option key={department}>{department}</option>)}
            </select>
          )}
          <div className="fiscal-switch" role="group" aria-label="统计周期">
            {([["annual", "年度"], ["quarter", "季度"], ["month", "月度"]] as const).map(([value, label]) => (
              <button type="button" key={value} disabled={loading} aria-pressed={periodType === value}
                onClick={() => {
                  if (periodType !== value) {
                    setPeriodType(value);
                    setPeriodKey("");
                  }
                }}>
                {label}
              </button>
            ))}
          </div>
          {periodType !== "annual" && data.filters.periodType === periodType && (
            <select className="fiscal-period-choice" aria-label={periodType === "quarter" ? "财年季度" : "月份"} value={selectedPeriodValue}
              disabled={loading} onChange={event => setPeriodKey(event.target.value)}>
              {data.filters.periodOptions.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
            </select>
          )}
          {canViewAmounts && (
            <div className="fiscal-switch" role="group" aria-label="金额单位">
              {(["美元", "万美元"] as const).map(value => (
                <button key={value} type="button" aria-pressed={unit === value} onClick={() => setUnit(value)}>{value}</button>
              ))}
            </div>
          )}
        </div>
      </div>
      {error && (
        <div className="fiscal-filter-error" role="alert">
          筛选失败，仍显示上次结果。{error}
          <button type="button" onClick={() => void load()}>重试</button>
        </div>
      )}

      <FiscalSummary data={data} unit={unit} periodName={periodName} />

      <div className="fiscal-chart-grid">
        {canViewAmounts && data.monthly.length > 1 ? (
          <FiscalTrend key={data.filters.period} data={data} theme={theme} />
        ) : (
          <article className="fiscal-panel">
            <div className="fiscal-chart-head">
              <h2>{comparisonTitle}</h2>
            </div>
            <div className="fiscal-key">{canViewAmounts ? `单位 · ${unit}` : "金额按权限隐藏"}</div>
            {!elapsedMonths.length ? <div className="fiscal-empty">暂无趋势数据</div> : (
              <EChart option={canViewAmounts ? monthlyAmountOption : monthlyRateOption} theme={theme}
                height="var(--fiscal-plot)" ariaLabel={`${data.filters.periodLabel}${canViewAmounts ? "目标与实绩" : rankingRateLabel}柱状图`} />
            )}
          </article>
        )}
        <DepartmentRates rows={departmentRows} title={`${scopeMetricLabel}${isMonthView ? "完成率" : "计划达成率"}`} />
      </div>

      <div className="fiscal-ranking-grid">
        <article className="fiscal-panel fiscal-department-panel">
          <div className="fiscal-panel-title"><div><h2>{scopeMetricLabel}{rankingRateLabel}与缺口</h2><p>{cumulativePeriodLabel} · {targetProgressNote}</p></div><span>{isMemberScope ? scopeDisplayLabel : `${departmentRows.length} 个部门`}</span></div>
          <div className={`fiscal-department-content${canViewAmounts ? "" : " is-restricted"}`}>
            <div className="fiscal-ranking-table">
              <div className="fiscal-detail-label"><b>{isMemberScope ? "个人指标明细" : "部门明细表"}</b><span>达成率与缺口{unitNote}</span></div>
              <DepartmentRankingList rows={departmentRows} canViewAmounts={canViewAmounts} unit={unit} periodLabel={cumulativePeriodLabel} targetProrated={usesProratedTarget} />
            </div>
            {canViewAmounts && (
              <div className="fiscal-ranking-chart">
                <div className="fiscal-detail-label">
                  <b>{scopeMetricLabel}{isMonthView ? "月度" : usesProratedTarget ? "进度" : "累计"}缺口</b>
                  <span>正值为缺口，负值为超额{unitNote}</span>
                </div>
                <EChart option={departmentGapOption} theme={theme} height={246} ariaLabel={`${scopeMetricLabel}累计缺口横向条形图`} />
              </div>
            )}
          </div>
        </article>
        <article className="fiscal-panel">
          <div className="fiscal-panel-title"><div><h2>店铺{rankingRateLabel}与缺口</h2><p>{cumulativePeriodLabel} · {targetProgressNote}</p></div><span>{storeRows.length} 家店铺</span></div>
          <div className="fiscal-detail-label fiscal-person-table-label"><b>店铺完整明细表</b><span>{storeRows.length} 家店铺全部展开{unitNote}</span></div>
          <StoreRankingGrid rows={storeRows} canViewAmounts={canViewAmounts} unit={unit} />
        </article>
      </div>
    </div>
  );
}
