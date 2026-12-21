export interface FiscalRankingRow {
  rank: number;
  key: string;
  name: string;
  department?: string;
  operator?: string;
  stores: number;
  storeNames: string[];
  fullYearTarget: number | null;
  ytdTarget: number | null;
  actual: number | null;
  grossMargin: number | null;
  achievementRate: number | null;
  gap: number | null;
  gapRate: number | null;
}

export interface FiscalOverviewPayload {
  fiscalYear: string;
  scope: {
    role: "business_owner" | "department_leader" | "member" | "ratio_viewer";
    department: string | null;
    operator: string | null;
    canViewAmounts: boolean;
  };
  filters: {
    department: string | null;
    departments: string[];
    periodType: "annual" | "quarter" | "month";
    period: string;
    periodLabel: string;
    periodOptions: Array<{ value: string; label: string }>;
  };
  period: {
    start: string | null;
    end: string | null;
    latestActualDate: string | null;
    sourceLatestActualDate: string | null;
    elapsedMonths: number;
    totalMonths: number;
    targetProrated: boolean;
    targetElapsedDays: number | null;
    targetMonthDays: number | null;
  };
  overall: {
    fullYearTarget: number | null;
    periodTarget: number | null;
    ytdTarget: number | null;
    actual: number | null;
    achievementRate: number | null;
    periodCompletionRate: number | null;
    annualProgressRate: number | null;
    companyFiscalAchievementRate?: number | null;
    gap: number | null;
    gapRate: number | null;
    periodRemaining: number | null;
    periodRemainingRate: number | null;
    remainingToAnnual: number | null;
    remainingRate: number | null;
  };
  monthly: Array<{
    period: string;
    target: number | null;
    targetToDate: number | null;
    actual: number | null;
    cumulativeTarget: number | null;
    cumulativeTargetToDate: number | null;
    cumulativeActual: number | null;
    achievementRate: number | null;
  }>;
  departments: FiscalRankingRow[];
  stores?: FiscalRankingRow[];
  people: FiscalRankingRow[];
  quality: {
    targetRows: number;
    targetStores: number;
    storesWithActual: number;
    storesWithoutActual: number;
    matchedStoreCount: number;
    excludedActualStoreCount: number;
  };
  source: {
    target: string;
    actual: string;
    grossMargin: string;
    join: string;
    fetchedAt: string;
  };
}

const DAY_MS = 86_400_000;

export function buildPeriodTimeline({ start, end, latestActualDate }: FiscalOverviewPayload["period"], completion: number | null) {
  if (!start || !end || !latestActualDate || completion === null || !Number.isFinite(completion)) return null;

  // The API identifies the last month by its first day. Include the entire data date.
  const startMs = Date.parse(start);
  const endExclusive = new Date(end);
  endExclusive.setUTCMonth(endExclusive.getUTCMonth() + 1);
  const endMs = endExclusive.getTime();
  const latestMs = Date.parse(latestActualDate) + DAY_MS;
  if (![startMs, endMs, latestMs].every(Number.isFinite) || endMs <= startMs) return null;

  const timeProgress = Math.min(1, Math.max(0, (latestMs - startMs) / (endMs - startMs)));
  return {
    timeProgress,
    completion,
    fill: Math.max(0, Math.min(completion, 1)),
    variance: completion - timeProgress,
    daysRemaining: Math.max(0, (endMs - Math.max(startMs, latestMs)) / DAY_MS),
    dateRange: `${start.replaceAll("-", ".")} – ${new Date(endMs - DAY_MS).toISOString().slice(0, 10).replaceAll("-", ".")}`,
  };
}

export function buildFiscalTrend(data: FiscalOverviewPayload, fullPeriod: boolean) {
  if (!data.scope.canViewAmounts) return [];
  const { period, monthly } = data;
  return monthly.flatMap((row, index) => {
    const future = index >= period.elapsedMonths;
    if (future && !fullPeriod) return [];
    const partial = period.targetProrated && index === period.elapsedMonths - 1;
    const month = Number(row.period.slice(5, 7));
    const monthEnd = {
      label: `${month}月`,
      actual: future || partial ? null : row.cumulativeActual,
      plan: row.cumulativeTarget,
      monthEndTarget: row.cumulativeTarget,
    };
    if (!partial) return [monthEnd];

    // Keep the prorated target paired with actuals. Month-end is still a future point.
    const asOf = {
      label: `${month}/${period.latestActualDate?.slice(8, 10)}`,
      actual: row.cumulativeActual,
      plan: row.cumulativeTargetToDate,
      monthEndTarget: row.cumulativeTarget,
    };
    return fullPeriod ? [asOf, monthEnd] : [asOf];
  });
}

export function sortFiscalRates(rows: FiscalRankingRow[], ascending: boolean) {
  return [...rows].sort((a, b) => {
    if (a.achievementRate === null) return b.achievementRate === null ? 0 : 1;
    if (b.achievementRate === null) return -1;
    return (a.achievementRate - b.achievementRate) * (ascending ? 1 : -1);
  });
}

interface FiscalOverviewError {
  error?: { message?: string };
}

export interface FiscalOverviewFilters {
  department?: string;
  periodType?: "annual" | "quarter" | "month";
  period?: string;
}

export async function fetchFiscalOverview(filters: FiscalOverviewFilters = {}): Promise<FiscalOverviewPayload> {
  const query = new URLSearchParams({
    fiscal_year: "2026-2027",
    period_type: filters.periodType || "annual",
  });
  if (filters.department) query.set("department", filters.department);
  if (filters.period) query.set("period", filters.period);
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 45_000);
  let response: Response;
  try {
    response = await fetch(`/api/ai/business-analysis/fiscal-overview?${query}`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
  } catch (reason) {
    if (reason instanceof DOMException && reason.name === "AbortError") {
      throw new Error("财年缓存读取超时，请稍后重试");
    }
    throw reason;
  } finally {
    window.clearTimeout(timeout);
  }
  const payload = await response.json().catch(() => null) as FiscalOverviewPayload | FiscalOverviewError | null;
  if (!response.ok) {
    const message = payload && "error" in payload ? payload.error?.message : null;
    throw new Error(message || `财年首页加载失败（HTTP ${response.status}）`);
  }
  if (!payload || !("overall" in payload)) throw new Error("财年首页返回了无效数据");
  return payload as FiscalOverviewPayload;
}
