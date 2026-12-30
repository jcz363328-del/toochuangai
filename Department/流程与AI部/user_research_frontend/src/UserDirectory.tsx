import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Alert, Button, Empty, Image, Input, Select, Spin, Tooltip } from 'antd';
import {
  ControlOutlined,
  DownOutlined,
  FilterOutlined,
  GlobalOutlined,
  LockOutlined,
  PlusOutlined,
  ReloadOutlined,
  RightOutlined,
  SearchOutlined,
  ShopOutlined,
  HeartOutlined,
  TeamOutlined,
  TagOutlined,
  UpOutlined,
  UploadOutlined,
  UserOutlined,
} from '@ant-design/icons';
import { api, errorText } from './api';
import { ColumnSettings, useColumns, type Column, type DirectoryField } from './DirectorySettings';
import { TagManager } from './TagManager';
import { UserConstellation, cloudDimensions } from './UserConstellation';
import { dimensionLabels, numberLabel, stageTone, UserCharts, type DirectoryFilters, type UserDashboard } from './UserCharts';
import './directory.css';

type Profile = { id: string; fields: Record<string, string>; portrait_id?: string };
type Scope = keyof UserDashboard['summary'];
type Directory = {
  directory_scope?: string;
  rows: Profile[];
  total: number;
  summary: Record<Scope, number>;
  dashboard: UserDashboard;
  facets: Record<string, [string, number][]>;
};
type Query = {
  q: string;
  code: string;
  value: string;
  filters: DirectoryFilters;
  coverage: '' | Exclude<Scope, 'all'>;
};
const initialQuery: Query = { q: '', code: 'BQ', value: '', filters: {}, coverage: '' };

function directoryParams({filters, ...params}: Query) {
  const missing = Object.keys(filters).filter((k) => filters[k] === null);
  const selected = Object.fromEntries(Object.entries(filters).filter(([, v]) => v));
  return { ...params, filters: selected, missing };
}

// Tab memory only. Scope comes from the authenticated overview, never from browser storage.
const pages = new Map<string, { until: number; result: Directory }>();
export function clearDirectoryPages() {
  pages.clear();
}

export function useDirectory(active: boolean, revision: number, scope?: string, tags: DirectoryField[] = []) {
  const layout = useColumns(tags);
  // The mini cards only need non-private, filterable fields, regardless of the table layout.
  const cloudCodes = cloudDimensions.filter(code => tags.some(t => t.code === code && !t.is_private));
  const projection = [...new Set([...layout.columns.map(c => c.code), ...cloudCodes])].join(',');
  const [query, setQuery] = useState(initialQuery);
  const [result, setResult] = useState<Directory>();
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [appending, setAppending] = useState(false);
  const nextBatch = useRef<() => void>(undefined);
  const loadMore = useCallback(() => {
    const load = nextBatch.current;
    nextBatch.current = undefined;
    load?.();
  }, []);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const update = (changes: Partial<Query>) => setQuery((old) => ({ ...old, ...changes }));
  const filter = (code: string, value?: string | null) => update({ filters: { ...query.filters, [code]: value } });
  const lastRevision = useRef<number>(undefined);
  useLayoutEffect(() => {
    // A manual refresh or a completed write invalidates all pages, including other filters.
    const changed = lastRevision.current !== undefined && lastRevision.current !== revision;
    if (changed) clearDirectoryPages();
    if (revision) lastRevision.current = revision;
    if (!active) {
      setResult(undefined);
      return;
    }
    const controller = new AbortController();
    const columns = projection ? projection.split(',') : [];
    const body = { ...directoryParams(query), size: 30, columns };
    const hasAccounts = columns.some(code => ['A', 'C', 'D', 'E', 'F'].includes(code));
    const key = scope && !hasAccounts && !query.q && !query.value ? scope + ':' + JSON.stringify(body) : '';
    const now = performance.now();
    for (const [id, item] of pages) {
      if (item.until <= now || item.result.directory_scope !== scope) pages.delete(id);
    }
    const cached = pages.get(key)?.result;
    // Facets and overview counts are independent of the active filter. Keep the
    // controls stable on a miss, without showing rows for the previous query.
    setResult(old => {
      if (cached || changed || !old || old.directory_scope !== scope) return cached;
      return { ...old, rows: [] };
    });
    setLoading(!cached);
    setRefreshing(!!cached);
    setAppending(false);
    setError('');
    const request = async (previous?: Directory) => {
      if (previous) setAppending(true);
      try {
        const next = await api<Directory>('/workbench/people', {
          method: 'POST',
          signal: controller.signal,
          body: JSON.stringify({ ...body, offset: previous?.rows.length || 0 }),
        });
        if (controller.signal.aborted) return;
        if (scope && next.directory_scope !== scope) {
          clearDirectoryPages();
          setResult(undefined);
          location.reload();
          return;
        }
        if (!next.summary || !next.facets || !next.dashboard) throw new Error('用户查询接口版本过旧，请更新主服务后重试。');
        if (previous) {
          // Edits or an import may have shifted the ordering since the last batch.
          const ids = new Set(previous.rows.map((row) => row.id));
          if (next.total !== previous.total || !next.rows.length || next.rows.some((row) => ids.has(row.id))) {
            clearDirectoryPages();
            setRetry((n) => n + 1);
            return;
          }
          next.rows = previous.rows.concat(next.rows);
        } else if (key) {
          // Only the first batch may be reused for a filter, never the accumulated list.
          pages.delete(key);
          if (pages.size >= 8) pages.delete(pages.keys().next().value!);
          pages.set(key, { until: performance.now() + 30000, result: next });
        }
        if (next.rows.length < next.total) nextBatch.current = () => void request(next);
        setResult(next);
      } catch (e) {
        if (!controller.signal.aborted) {
          clearDirectoryPages();
          setResult(undefined);
          setError(errorText(e));
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          setRefreshing(false);
          setAppending(false);
        }
      }
    };
    const timer = window.setTimeout(() => void request(), query.q || query.value ? 280 : 0);
    return () => {
      nextBatch.current = undefined;
      controller.abort();
      clearTimeout(timer);
    };
  }, [active, query, revision, retry, scope, projection]);
  // Use the same ordering and visibility rules as the table. A cloud card's
  // offset is local to its label, not the entire result set.
  const resolveCard = async (offset: number, signal: AbortSignal, group?: { code: string; name: string; count: number }) => {
    if (!result || loading) return;
    if (!group && result.rows[offset]) return result.rows[offset].id;
    const filters = group ? { ...query.filters, [group.code]: group.name } : query.filters;
    const page = await api<Directory>('/workbench/people', {
      method: 'POST',
      signal,
      body: JSON.stringify({ ...directoryParams({ ...query, filters }), columns: [], offset, size: 1 }),
    });
    if (signal.aborted) return;
    if (scope && page.directory_scope !== scope) {
      clearDirectoryPages();
      setResult(undefined);
      location.reload();
      return;
    }
    if (page.total !== (group?.count ?? result.total) || !page.rows[0]?.id) {
      clearDirectoryPages();
      setRetry((x) => x + 1);
      throw new Error('名单已更新，请重新选择用户卡片。');
    }
    return page.rows[0].id;
  };
  return { layout, query, result, loading, refreshing, appending, loadMore, error, filter, update, resolveCard, reload: () => setRetry((x) => x + 1) };
}

const metrics: { key: Scope; title: string; icon: ReactNode; hint: string }[] = [
  { key: 'all', title: '全部用户', icon: <TeamOutlined />, hint: '当前权限下可见的用户档案' },
  { key: 'brand', title: '已记录品牌', icon: <ShopOutlined />, hint: '已填写来源品牌的用户' },
  { key: 'region', title: '已记录地区', icon: <GlobalOutlined />, hint: '已填写国家或地区的用户' },
  {
    key: 'preference',
    title: '已记录睫毛偏好',
    icon: <HeartOutlined />,
    hint: '类型、风格、颜色中至少有一项记录的用户',
  },
];
export function AvatarMark({ id }: { id: string }) {
  return (
    <span className={'ud-avatar tone-' + (parseInt(id.slice(0, 2), 16) % 5)} aria-hidden="true">
      <UserOutlined />
    </span>
  );
}
export function StageLabel({ stage }: { stage: string }) {
  return (
    <span className={'ud-stage tone-' + stageTone(stage)}>
      <i className="wb-dot" />
      {stage}
    </span>
  );
}
function UserRow({
  user,
  columns,
  open,
  preview,
  ethnicityRestricted,
}: {
  user: Profile;
  columns: Column[];
  open: (id: string) => void;
  preview: (url: string) => void;
  ethnicityRestricted: boolean;
}) {
  const { id, fields: f } = user;
  const shortId = id.slice(0, 8).toUpperCase();
  const [failedPortrait, setFailedPortrait] = useState<string>();
  const portrait = user.portrait_id && user.portrait_id !== failedPortrait
    ? '/api/ai/user-research/workbench/image?id=' + encodeURIComponent(user.portrait_id)
    : '';
  const photoButton = useRef<HTMLButtonElement>(null);
  const [nearby, setNearby] = useState(false);
  useEffect(() => {
    if (!photoButton.current || nearby) return;
    if (!window.IntersectionObserver) {
      setNearby(true);
      return;
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) setNearby(true);
    }, { root: photoButton.current.closest('.wb-scroll'), rootMargin: '160px 0px' });
    observer.observe(photoButton.current);
    return () => observer.disconnect();
  }, [nearby, portrait]);
  return (
    <tr onClick={() => open(id)}>
      <td>
        <div className="ud-identity">
          {portrait ? (
            <button
              type="button"
              className="ud-portrait"
              ref={photoButton}
              title="放大客户照片"
              aria-label={'放大客户照片 ' + shortId}
              onClick={(event) => {
                event.stopPropagation();
                preview(portrait);
              }}
            >
              {nearby && <img
                key={portrait}
                alt="客户照片"
                loading="lazy"
                decoding="async"
                src={portrait + '&size=thumb'}
                onError={() => setFailedPortrait(user.portrait_id)}
              />}
            </button>
          ) : (
            <AvatarMark id={id} />
          )}
          <button type="button" className="ud-person" aria-label={'查看档案 ' + shortId}>
            <span>
              <strong title={f.B || shortId}>{f.B || shortId}</strong>
              {f.B && <small>{shortId}</small>}
            </span>
          </button>
        </div>
      </td>
      {columns.map(({ code, label }) => (
        <td key={code} data-label={label} className={'ud-field ud-field-' + code}>
          {code === 'N' && ethnicityRestricted ? (
            <Tooltip title="族裔为保密字段，当前账号无权查看">
              <span className="ud-restricted"><LockOutlined />受限</span>
            </Tooltip>
          ) : f[code] ? (
            code === 'BT' ? <StageLabel stage={f[code]} /> :
              <span className={'ud-value' + (code.startsWith('tag_') ? ' ud-tag-value' : '')} title={f[code]}>{f[code]}</span>
          ) : (
            <span className="ud-missing">—</span>
          )}
        </td>
      ))}
      <td>
        <span className="ud-go">
          查看
          <RightOutlined />
        </span>
      </td>
    </tr>
  );
}
export function UserDirectory({
  directory,
  operator,
  canReadPrivate,
  canReadPrivateColumns,
  canImport,
  canAddTags,
  refresh,
  tags,
  open,
  upload,
}: {
  directory: ReturnType<typeof useDirectory>;
  operator: boolean;
  canReadPrivate: boolean;
  canReadPrivateColumns: boolean;
  canImport: boolean;
  canAddTags: boolean;
  refresh: () => Promise<void>;
  tags: DirectoryField[];
  open: (id: string) => void;
  upload: () => void;
}) {
  const { layout, query, result, loading, refreshing, appending, loadMore, error, update, filter, reload } = directory;
  const [settings, setSettings] = useState(false);
  const [managingTags, setManagingTags] = useState(false);
  const { filters, coverage } = query;
  const [more, setMore] = useState(false);
  const [portrait, setPortrait] = useState('');
  const ethnicityRestricted = !tags.some((tag) => tag.code === 'N');
  const panel = useRef<HTMLDivElement>(null);
  const tail = useRef<HTMLDivElement>(null);
  const hasMore = !!result && result.rows.length < result.total;
  useEffect(() => {
    const target = tail.current;
    if (!target || !hasMore || loading || refreshing || appending || !window.IntersectionObserver) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) loadMore();
    }, { root: target.closest('.wb-scroll'), rootMargin: '0px 0px 360px' });
    observer.observe(target);
    return () => observer.disconnect();
  }, [hasMore, loading, refreshing, appending, loadMore, result?.rows.length]);
  useLayoutEffect(() => {
    const element = panel.current;
    const root = element?.closest('.wb-scroll');
    if (element && root && element.getBoundingClientRect().top < root.getBoundingClientRect().top) {
      element.scrollIntoView({ block: 'start' });
    }
  }, [query]);
  const available = (k: string) => tags.some((tag) => tag.code === k);
  const advanced = ['BT', 'M', 'G', 'O', 'N', 'U', 'Y'].filter(available);
  const advancedCount = advanced.filter((k) => k !== 'BT' && filters[k] !== undefined).length + Number(!!query.value);
  const applied = Object.entries(filters).filter(([, v]) => v !== undefined);
  const hasFilters = !!(coverage || query.q || query.value || applied.length);
  const counts = result?.dashboard.summary;
  const reset = () => update(initialQuery);
  const quick = (k: string) => (
    <Select
      key={k}
      allowClear
      showSearch
      aria-label={dimensionLabels[k]}
      placeholder={filters[k] === null ? '未记录' + dimensionLabels[k] : dimensionLabels[k]}
      value={filters[k]}
      onChange={(v) => filter(k, v)}
      options={(result?.facets?.[k] || []).map(([value, count]) => ({ value, label: value, count }))}
      optionRender={(item) => (
        <div className="ud-option">
          <span title={String(item.label)}>{item.label}</span>
          <small>{numberLabel(item.data.count)}</small>
        </div>
      )}
      popupMatchSelectWidth={220}
    />
  );
  return (
    <section className="ud">
      <div className="wb-title wb-row">
        <h2>用户看板</h2>
        {(canImport || operator || canReadPrivate) && (
          <div className="wb-row">
            {canReadPrivate && (
              <Button aria-label="标签管理" icon={<TagOutlined />} onClick={() => setManagingTags(true)}>标签管理</Button>
            )}
            {canImport && (
              <Button type={operator ? 'default' : 'primary'} icon={<UploadOutlined />} onClick={upload}>
                上传用户信息
              </Button>
            )}
            {operator && (
              <Button type="primary" icon={<PlusOutlined />} onClick={() => open('new')}>
                登记用户
              </Button>
            )}
          </div>
        )}
      </div>
      <div className="ud-dashboard" aria-busy={loading}>
        {!error && (
          <UserConstellation
            directory={result}
            loading={loading}
            filters={filters}
            filter={filter}
            open={open}
            resolveCard={directory.resolveCard}
            fields={tags}
            filtered={hasFilters}
            showList={() => panel.current?.scrollIntoView({ block: 'start' })}
          />
        )}
        <div className="ud-metrics" aria-label="用户资料概览">
          {metrics.map(({ key, title, icon, hint }) => {
            const count = counts?.[key];
            const percent = counts?.all ? Math.round((100 * (count || 0)) / counts.all) : 0;
            const selected = key === 'all' ? !hasFilters : coverage === key;
            return (
              <button
                key={key}
                className={'ud-metric metric-' + key}
                aria-pressed={selected}
                title={key === 'all' && hasFilters ? '清空条件，查看全部用户' : hint}
                onClick={() => (key === 'all' ? reset() : update({ coverage: selected ? '' : key }))}
              >
                <span className="ud-metric-icon">{icon}</span>
                <span className="ud-metric-copy">
                  <span>{key === 'all' && hasFilters ? '匹配用户' : title}</span>
                  <span>
                    <strong>{count === undefined ? '—' : numberLabel(count)}</strong>
                    {key === 'all' && hasFilters && result && <small>/ {numberLabel(result.summary.all)}</small>}
                    {key !== 'all' && count !== undefined && <small>{percent}%</small>}
                  </span>
                </span>
              </button>
            );
          })}
        </div>
        {result && <UserCharts dashboard={result.dashboard} filters={filters} filter={filter} />}
      </div>
      <div className="ud-panel" ref={panel}>
        <div className="ud-tools">
          <div className="ud-search">
            <Input
              prefix={<SearchOutlined />}
              placeholder={tags.some(t => ['A', 'C', 'D', 'E', 'F'].includes(t.code)) ? '搜索编号、资料或完整账号' : '搜索编号或资料关键词'}
              allowClear
              maxLength={100}
              value={query.q}
              onChange={(e) => update({ q: e.target.value })}
            />
            {['BQ', 'H', 'V'].filter(available).map(quick)}
            <Button
              icon={<FilterOutlined />}
              aria-expanded={more}
              onClick={() => setMore(!more)}
              type={advancedCount ? 'primary' : 'default'}
            >
              更多筛选{advancedCount ? ' (' + advancedCount + ')' : ''}
              {more ? <UpOutlined /> : <DownOutlined />}
            </Button>
          </div>
          {more && (
            <div className="ud-more">
              {advanced.map(quick)}
              <Select
                aria-label="筛选画像字段"
                showSearch={{ optionFilterProp: 'label' }}
                value={query.code}
                onChange={(code) => update({ code })}
                options={tags
                  .filter((t) => !['A', 'C', 'D', 'E', 'F'].includes(t.code) && (!t.is_private || canReadPrivateColumns))
                  .map((t) => ({ value: t.code, label: t.label }))}
              />
              <Input
                value={query.value}
                maxLength={100}
                allowClear
                placeholder="输入字段关键词"
                onChange={(e) => update({ value: e.target.value })}
              />
            </div>
          )}
          <div className="ud-count">
            <h3>用户明细</h3>
            <span role="status">
              {loading ? '正在查询…' : result ? '共 ' + numberLabel(result.total) + ' 份档案' : '查询失败'}
              {refreshing && ' · 正在更新'}
            </span>
            {coverage && (
              <button className="ud-clear-filter" onClick={() => update({ coverage: '' })} aria-label="清除资料范围">
                <span>{metrics.find((m) => m.key === coverage)?.title}</span> ×
              </button>
            )}
            {applied.map(([k, value]) => (
              <button key={k} className="ud-clear-filter" onClick={() => filter(k)} aria-label={'清除' + dimensionLabels[k]}>
                <span>{dimensionLabels[k]} · {value ?? '未记录'}</span> ×
              </button>
            ))}
            {query.value && (
              <button className="ud-clear-filter" onClick={() => update({ value: '' })} aria-label="清除字段关键词">
                <span>{tags.find((tag) => tag.code === query.code)?.label} · 关键词</span> ×
              </button>
            )}
            {hasFilters && (
              <Button type="link" size="small" icon={<ReloadOutlined />} onClick={reset}>
                重置筛选
              </Button>
            )}
            <Button aria-label="列设置" type="text" size="small" icon={<ControlOutlined />} onClick={() => setSettings(true)}>
              列设置
            </Button>
          </div>
        </div>
        {error ? (
          <Alert
            type="error"
            title={error}
            showIcon
            action={
              <Button size="small" onClick={reload}>
                重试
              </Button>
            }
          />
        ) : (
          <Spin spinning={loading} delay={100}>
            <div className="ud-results" aria-busy={loading}>
              {result?.rows.length ? (
                <table className="ud-table" aria-label="用户档案列表"
                  style={{ '--ud-table-width': 258 + layout.columns.length * 118 + 'px' } as React.CSSProperties}>
                  <thead>
                    <tr>
                      <th scope="col">用户档案</th>
                      {layout.columns.map(({ code, label }) => (
                        <th scope="col" key={code} title={label} className={'ud-field-' + code}>{label}</th>
                      ))}
                      <th scope="col">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.rows.map((user) => (
                      <UserRow
                        key={user.id}
                        user={user}
                        columns={layout.columns}
                        open={open}
                        preview={setPortrait}
                        ethnicityRestricted={ethnicityRestricted}
                      />
                    ))}
                  </tbody>
                </table>
              ) : (
                !loading && (
                  <Empty
                    image={Empty.PRESENTED_IMAGE_SIMPLE}
                    description={hasFilters ? '没有符合条件的用户' : '暂无可见档案'}
                  >
                    {hasFilters && <Button onClick={reset}>清空全部条件</Button>}
                  </Empty>
                )
              )}
            </div>
          </Spin>
        )}
        <Image.PreviewGroup
          items={portrait ? [portrait] : []}
          preview={{ open: !!portrait, onOpenChange: (show) => !show && setPortrait('') }}
        />
        {result && !loading && result.rows.length > 0 && (
          <div className="ud-tail" ref={tail}>
            <small>已显示 {numberLabel(result.rows.length)} / {numberLabel(result.total)} 人</small>
            {hasMore && <Button type="link" loading={appending} disabled={refreshing} onClick={loadMore}>加载更多</Button>}
            <Button type="text" aria-label="回到看板" icon={<UpOutlined />}
              onClick={() => panel.current?.closest('.wb-scroll')?.scrollTo(0, 0)}>
              回到看板
            </Button>
          </div>
        )}
      </div>
      {settings && <ColumnSettings layout={layout} close={() => setSettings(false)} />}
      {managingTags && canReadPrivate && <TagManager tags={tags} canAdd={canAddTags} canEdit={operator}
        close={() => setManagingTags(false)} saved={async (code, show) => {
          await refresh();
          if (show) layout.saveColumns([...layout.columns.map(t => t.code), code]);
        }} />}
    </section>
  );
}
