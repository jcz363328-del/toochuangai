export interface AccessProfile { can_submit: boolean; user_id: string; name: string; group: 'FULL' | 'SHARED' | 'CUSTOM' | 'NONE'; private_label?: string; label: string; reason: string; department_names: string[]; revision: number }
export interface AccessProfile { can_manage_studies?: boolean; can_import_sources?: boolean; primary_department?: string }
export interface Config { csrf: string; canManage: boolean; canAdminAccess: boolean; access: AccessProfile; backUrl: string; sparkConfigured: boolean }
export const config: Config = JSON.parse(document.getElementById('research-config')!.textContent!);
export interface ResearchDepartment { id: string; name: string; path: string; aliases: string[]; level: AccessProfile['group']; owners: string[]; can_submit: boolean }
export function ownerOptions(rows: ResearchDepartment[]) {
  return [{ value: '', label: '待确认（仅全部可见部门）', keywords: '待确认' },
    ...rows.map(r => ({value: r.name, label: r.path, keywords: [r.path, ...r.aliases].join(' ')}))];
}
export function ownerLabel(rows?: string[]) {
  return rows?.map(name => name || '待确认').join('、') || '待确认';
}
export interface Source {
  id: string; title: string; url: string; local_url?: string; kind: string; topic: string; subtopic?: string;
  stage: string; origin: string; status: string; detail: string; updated_at: string;
  departments?: string[]; sync_error?: string;
  summary_state?: 'pending' | 'running' | 'ready' | 'failed'; summary_at?: string;
  submissions?: { count: number | null; tables: { name: string; records: number }[];
    as_of: string | null; stale: boolean; live?: boolean; note: string } | null;
}
export interface Evidence {
  evidence_id: string; source_id: string; title: string; url: string; local_url?: string;
  summary_preview?: string; summary_url?: string;
  kind: string; stage: string; position: number; content: string; digest: string; context_only?: boolean;
}
export interface SurveyStatistic {
  statistic_id: string; evidence_id: string; source_id: string; title: string; table: string; question: string;
  answered: number; total_records: number; missing: number; multiple: boolean;
  options: { label: string; count: number; percent: number }[];
  url: string; local_url: string; saved_at: string; digest: string; stage?: string;
}
export interface Point { text: string; kind: string; evidence_ids: string[]; statistic_ids?: string[]; origin?: 'excerpt' | 'rule' }
export interface Decision {
  status: 'sufficient' | 'partial' | 'insufficient' | 'unavailable';
  conclusion: string; scope: string; audience: string; recommendation?: string;
  basis: { id: string; text: string; title?: string; url?: string }[];
  segments: {label: string; count: number}[];
  gaps: string[]; questions: string[];
}
export interface Answer { mode: string; elapsed_ms?: number; reused?: boolean; decision?: Decision; findings: Point[]; actions: Point[]; gaps: string[]; sources: Evidence[];
  phase?: 'titles' | 'overview' | 'detail' | 'done' | 'partial';
  revision?: number; processing?: boolean; total_titles?: number; scanned?: number; rechecking?: number;
  focus?: string; overview?: string; overview_count?: number; advice?: string; audience?: string; questions?: string[];
  duplicates?: number; saved_summaries?: number; first_summary_ms?: number;
  reading?: number[]; reviews?: { id: number; summary: string; fit: 'direct' | 'context' | 'skip'; note: string }[];
  expanding?: boolean; expanded?: Pick<Answer, 'mode' | 'findings' | 'actions' | 'gaps' | 'elapsed_ms' | 'generation_ms'>;
  retrieval_ms?: number; generation_ms?: number; first_finding_ms?: number; streaming?: boolean; excerpt?: string; preview_id?: string;
  statistics?: SurveyStatistic[]; statistics_note?: string; coverage?: { sources: number; passages: number } }
export interface Scope { kind: string; source_ids: string[] }
export type AnalysisModel = 'default' | 'spark';
export type AnswerMode = 'quick' | 'deep' | 'detailed';
export const modelLabels: Record<AnalysisModel, string> = { default: '系统默认模型', spark: 'DGX Spark · GPT-OSS 120B' };
export interface Turn {
  id: string; sequence: number; question: string; scope: Scope & {model?: AnalysisModel; quick?: boolean; detailed?: boolean}; created_at: string;
  status: string; answer: Answer | null; error: string;
}
export interface Conversation { id: string; title: string; updated_at: string; turn_count: number; running: boolean }
export interface Detail { conversation: Conversation; turns: Turn[]; has_more: boolean }
export interface HistoryPage { conversations: Conversation[]; has_more: boolean }
export interface Library {
  sources: Source[]; access?: AccessProfile; can_admin_access?: boolean;
  job?: {
    state: string; message: string; progress: number; total: number;
    stats?: { phase: 'counts' | 'content' | 'done'; closed: number; refreshed: number;
      content_done: number; content_total: number; images?: { done: number; total: number } } | null;
  } | null;
}
export class ApiError extends Error { constructor(message: string, public status: number, public matches?: string[]) { super(message); } }
function responseError(response: Response, path: string) {
  const status = response.status;
  if (status === 401 || (response.redirected && response.ok)) return '登录已过期，请重新登录后重试。';
  if (status === 403) return '当前账号没有访问权限，请联系管理员核对。';
  if (status === 404 && path.startsWith('/workbench/')) return '未找到工作台接口（404），请确认主站已加载最新版本后点击刷新。';
  if (status === 404) return '请求的用研资源不存在（404）。';
  if (status >= 500) return `用研服务暂时不可用（${status}），请稍后重试。`;
  return `用研接口返回异常（${status}），请刷新后重试。`;
}
export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set('X-Research-CSRF', config.csrf);
  headers.set('X-Research-Stages', '1');
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  const response = await fetch('/api/ai/user-research' + path, { ...options, headers, cache: 'no-store' });
  let data;
  try { data = await response.json(); }
  catch { throw new ApiError(responseError(response, path), response.status); }
  if (!response.ok) throw new ApiError(data?.message || responseError(response, path), response.status, data?.matches);
  return data;
}
export function safeHref(value?: string): string | undefined {
  if (!value) return;
  try {
    const url = new URL(value, location.origin);
    const local = url.origin === location.origin && (url.pathname.startsWith('/ai/user-research/sources/') ||
      url.pathname === '/ai/user-research' && url.searchParams.has('study'));
    if ((url.protocol === 'https:' || local) && !url.username && !url.password) return url.href;
  } catch { /* Untrusted source URLs remain plain text. */ }
}
export const timeLabel = (value: string) => new Date(value).toLocaleString('zh-CN', {
  timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
});
export const scopeLabel = (scope: Scope) => `${scope.kind || '全部类型'} · ${scope.source_ids.length ? scope.source_ids.length + ' 份指定资料' : '全部可用资料'}`;
export const errorText = (error: unknown) => error instanceof Error ? error.message : '操作失败，请稍后重试。';
