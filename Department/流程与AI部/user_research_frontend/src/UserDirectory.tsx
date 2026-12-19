import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Alert, Button, Empty, Input, Pagination, Select, Spin, Tooltip } from 'antd';
import {
  DownOutlined,
  FilterOutlined,
  GlobalOutlined,
  PlusOutlined,
  ReloadOutlined,
  RightOutlined,
  SearchOutlined,
  ShopOutlined,
  HeartOutlined,
  TeamOutlined,
  UpOutlined,
  UploadOutlined,
  UserOutlined,
} from '@ant-design/icons';
import { api, errorText } from './api';
import './directory.css';

type Profile = { id: string; fields: Record<string, string> };
type Scope = 'all' | 'region' | 'brand' | 'preference';
type Directory = {
  rows: Profile[];
  total: number;
  summary: Record<Scope, number>;
  facets: Record<string, [string, number][]>;
};
type Query = {
  q: string;
  code: string;
  value: string;
  filters: Record<string, string | undefined>;
  coverage: '' | Exclude<Scope, 'all'>;
  page: number;
  size: number;
};
const initialQuery: Query = { q: '', code: 'BQ', value: '', filters: {}, coverage: '', page: 1, size: 30 };
export const numberLabel = (count: number) => count.toLocaleString('zh-CN');
export const stageTone = (stage: string) =>
  (({ 潜在用户: 'blue', 新接触用户: 'purple', 已激活用户: 'green', 待确认: 'amber' }) as Record<string, string>)[
    stage
  ] || 'slate';

export function useDirectory(active: boolean, revision: number) {
  const [query, setQuery] = useState(initialQuery);
  const [result, setResult] = useState<Directory>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const update = (changes: Partial<Query>) => setQuery((old) => ({ ...old, page: 1, ...changes }));
  const filter = (code: string, value?: string) => update({ filters: { ...query.filters, [code]: value } });
  useEffect(() => {
    if (!active) return;
    const controller = new AbortController();
    setLoading(true);
    setError('');
    const { page, size, ...params } = query;
    const timer = window.setTimeout(
      async () => {
        try {
          const next = await api<Directory>('/workbench/people', {
            method: 'POST',
            signal: controller.signal,
            body: JSON.stringify({ ...params, size, offset: (page - 1) * size }),
          });
          if (controller.signal.aborted) return;
          if (page > 1 && !next.rows.length) {
            setQuery({ ...query, page: Math.max(1, Math.ceil(next.total / size)) });
            return;
          }
          if (!next.summary || !next.facets) throw new Error('用户查询接口版本过旧，请更新主服务后重试。');
          setResult(next);
        } catch (e) {
          if (!controller.signal.aborted) {
            setResult(undefined);
            setError(errorText(e));
          }
        } finally {
          if (!controller.signal.aborted) setLoading(false);
        }
      },
      query.q || query.value ? 280 : 0,
    );
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [active, query, revision, retry]);
  return { query, result, loading, error, filter, update, reload: () => setRetry((x) => x + 1) };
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
const quickFilters: Record<string, string> = {
  BQ: '来源品牌',
  H: '国家 / 地区',
  M: '年龄段',
  U: '睫毛类型',
  V: '睫毛风格',
  Y: '睫毛颜色',
  BT: '用户阶段',
};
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
const dash = <span className="ud-missing">—</span>;
function Preference({ fields }: { fields: Profile['fields'] }) {
  const items = ['U', 'V', 'Y'].flatMap(
    (k) =>
      fields[k]
        ?.split(/[；;]/)
        .map((v) => ({ k, v: v.trim() }))
        .filter((item) => item.v) ?? [],
  );
  if (!items.length) return dash;
  return (
    <Tooltip
      title={items.map(({ k, v }, i) => (
        <div key={i}>
          {quickFilters[k]}　{v}
        </div>
      ))}
    >
      <div className="ud-pref">
        {items.slice(0, 2).map(({ k, v }, i) => (
          <span key={i} className={'ud-badge pref-' + k}>
            {v}
          </span>
        ))}
        {items.length > 2 && <small>+{items.length - 2}</small>}
      </div>
    </Tooltip>
  );
}
function UserRow({ user, open }: { user: Profile; open: (id: string) => void }) {
  const { id, fields: f } = user;
  const shortId = id.slice(0, 8).toUpperCase();
  return (
    <tr onClick={() => open(id)}>
      <td>
        <button type="button" className="ud-person" aria-label={'查看档案 ' + shortId}>
          <AvatarMark id={id} />
          <span>
            <strong title={f.B || shortId}>{f.B || shortId}</strong>
            {f.B && <small>{shortId}</small>}
          </span>
        </button>
      </td>
      <td data-label="用户阶段">{f.BT ? <StageLabel stage={f.BT} /> : dash}</td>
      <td data-label="来源品牌">
        {f.BQ ? (
          <span className="ud-brand" title={f.BQ}>
            {f.BQ}
          </span>
        ) : (
          dash
        )}
      </td>
      <td data-label="国家 / 地区">{f.H || dash}</td>
      <td data-label="年龄段">{f.M || dash}</td>
      <td data-label="睫毛偏好">
        <Preference fields={f} />
      </td>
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
  tags,
  open,
  upload,
}: {
  directory: ReturnType<typeof useDirectory>;
  operator: boolean;
  tags: { code: string; label: string; is_private: boolean }[];
  open: (id: string) => void;
  upload: () => void;
}) {
  const { query, result, loading, error, update, filter, reload } = directory;
  const { filters, coverage, page, size } = query;
  const [more, setMore] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const advanced = ['BT', 'M', 'U', 'Y'];
  const advancedCount = advanced.filter((k) => k !== 'BT' && filters[k]).length + Number(!!query.value);
  const hasFilters = !!(coverage || query.q || query.value || Object.values(filters).some(Boolean));
  const reset = () => update({ ...initialQuery, size });
  const quick = (k: string) => (
    <Select
      key={k}
      allowClear
      showSearch
      aria-label={quickFilters[k]}
      placeholder={quickFilters[k]}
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
        <h2>用户总览</h2>
        {operator && (
          <div className="wb-row">
            <Button icon={<UploadOutlined />} onClick={upload}>
              导入用户
            </Button>
            <Button type="primary" icon={<PlusOutlined />} onClick={() => open('new')}>
              登记用户
            </Button>
          </div>
        )}
      </div>
      <div className="ud-metrics" aria-label="用户资料概览">
        {metrics.map(({ key, title, icon, hint }) => {
          const count = result?.summary?.[key];
          const percent = result?.summary?.all ? Math.round((100 * (count || 0)) / result.summary.all) : 0;
          const selected = key === 'all' ? !hasFilters : coverage === key;
          return (
            <button
              key={key}
              className={'ud-metric metric-' + key}
              aria-pressed={selected}
              title={hint}
              onClick={() => (key === 'all' ? reset() : update({ coverage: selected ? '' : key }))}
            >
              <span className="ud-metric-icon">{icon}</span>
              <span className="ud-metric-copy">
                <span>{title}</span>
                <span>
                  <strong>{count === undefined ? '—' : numberLabel(count)}</strong>
                  {key !== 'all' && count !== undefined && <small>{percent}%</small>}
                </span>
              </span>
            </button>
          );
        })}
      </div>
      <div className="ud-panel" ref={panel}>
        <div className="ud-tools">
          <div className="ud-search">
            <Input
              prefix={<SearchOutlined />}
              placeholder={operator ? '搜索编号、资料或完整账号' : '搜索编号或资料关键词'}
              allowClear
              maxLength={100}
              value={query.q}
              onChange={(e) => update({ q: e.target.value })}
            />
            {['BQ', 'H', 'V'].map(quick)}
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
                options={tags.filter((t) => !t.is_private).map((t) => ({ value: t.code, label: t.label }))}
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
            <span role="status">
              {loading ? '正在查询…' : result ? '共 ' + numberLabel(result.total) + ' 份档案' : '查询失败'}
            </span>
            {filters.BT && (
              <button className="ud-clear-stage" onClick={() => filter('BT')} aria-label="清除用户阶段">
                {filters.BT} ×
              </button>
            )}
            {hasFilters && (
              <Button type="link" size="small" icon={<ReloadOutlined />} onClick={reset}>
                重置筛选
              </Button>
            )}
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
                <table className="ud-table" aria-label="用户档案列表">
                  <thead>
                    <tr>
                      {['用户档案', '用户阶段', '来源品牌', '国家 / 地区', '年龄段', '睫毛偏好', '操作'].map((t) => (
                        <th scope="col" key={t}>
                          {t}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {result.rows.map((user) => (
                      <UserRow key={user.id} user={user} open={open} />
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
        {result && result.total > 0 && (
          <Pagination
            current={page}
            total={result.total}
            pageSize={size}
            disabled={loading}
            pageSizeOptions={[15, 30, 60]}
            showSizeChanger
            showLessItems
            responsive
            onChange={(p, n) => {
              update({ page: n === size ? p : 1, size: n });
              panel.current?.scrollIntoView({ block: 'start' });
            }}
          />
        )}
      </div>
    </section>
  );
}
