import { useState } from 'react';
import { DistributionChart } from './BoardCharts';

export const numberLabel = (count: number) => count.toLocaleString('zh-CN');
export const stageTone = (stage: string) =>
  (({ 潜在用户: 'blue', 新接触用户: 'purple', 已激活用户: 'green', 待确认: 'amber' }) as Record<string, string>)[
    stage
  ] || 'slate';

export const dimensionLabels: Record<string, string> = {
  BT: '用户阶段', M: '年龄段', H: '国家 / 地区', G: '职业', O: '肤色', N: '族裔',
  BQ: '来源品牌', U: '睫毛类型', V: '睫毛风格', Y: '睫毛颜色',
};
const profile = { M: '年龄', H: '地区', G: '职业', O: '肤色', N: '族裔' };
const preferences = { BQ: '品牌', U: '类型', V: '风格', Y: '颜色' };

type Dimension = { recorded: number; distinct: number; multiple: boolean; values: [string, number][] };
export type UserDashboard = {
  summary: Record<'all' | 'brand' | 'region' | 'preference', number>;
  dimensions: Record<string, Dimension>;
};
// Undefined clears a selection, null explicitly selects profiles without a recorded value.
export type DirectoryFilters = Record<string, string | null | undefined>;
type Props = {
  dashboard: UserDashboard;
  filters: DirectoryFilters;
  filter: (code: string, value?: string | null) => void;
};

function DimensionChart({ title, options, dashboard, filters, filter }: Props & {
  title: string;
  options: Record<string, string>;
}) {
  const [tab, setTab] = useState('');
  const available = Object.keys(options).filter((code) => dashboard.dimensions[code]);
  const code = available.includes(tab) ? tab : available[0];
  if (!code) return null;
  const { recorded, distinct, multiple, values } = dashboard.dimensions[code];
  const selected = filters[code];
  const label = dimensionLabels[code];
  const missing = dashboard.summary.all - recorded;
  const peak = values[0]?.[1] || 1;
  const choose = (value: string | null) => filter(code, value === selected ? undefined : value);
  return (
    <section className="wb-chart ud-dimension" data-group={options === profile ? 'profile' : 'preference'} aria-label={title}>
      <div className="wb-chart-heading">
        <h3>{title}</h3>
        <div className="wb-chart-toggle">
          {available.map((k) => (
            <button key={k} type="button" aria-label={'按' + dimensionLabels[k] + '查看'} aria-pressed={code === k}
              onClick={() => setTab(k)}>{options[k]}</button>
          ))}
        </div>
      </div>
      <div className="wb-bars" aria-label={label + '分布'}>
        {values.map(([name, count]) => (
          <button type="button" key={name} aria-pressed={selected === name} aria-label={'筛选' + label + ' ' + name}
            title={name + ' · ' + numberLabel(count) + ' 人'} onClick={() => choose(name)}>
            <span>{name}</span>
            <i><i style={{ width: (count / peak) * 100 + '%' }} /></i>
            <b>{numberLabel(count)}</b>
          </button>
        ))}
        {!values.length && <small>{dashboard.summary.all ? '暂无' + label + '记录' : '暂无匹配用户'}</small>}
      </div>
      <div className="ud-chart-footer">
        <small title={multiple ? '每个选项按人数去重，同一人可计入多个选项' : undefined}>
          已记录 {numberLabel(recorded)} 人{distinct > values.length && ' · 前 ' + values.length + ' 项'}{multiple && ' · 含多选'}
        </small>
        <button type="button" aria-label={'筛选未记录' + label} aria-pressed={selected === null}
          disabled={!missing && selected !== null} onClick={() => choose(null)}>未记录 {numberLabel(missing)} 人</button>
      </div>
    </section>
  );
}

export function UserCharts(props: Props) {
  const [view, setView] = useState('stage');
  const { dashboard: { summary, dimensions }, filters, filter } = props;
  const stages = (dimensions.BT?.values || []).map(([key, count]) => ({ key, name: key, tone: stageTone(key), count }));
  if (dimensions.BT && dimensions.BT.recorded < summary.all) {
    stages.push({ key: '', name: '未记录', tone: 'slate', count: summary.all - dimensions.BT.recorded });
  }
  const charts = [
    { key: 'stage', title: '用户阶段', visible: !!dimensions.BT },
    { key: 'profile', title: '基础画像', visible: Object.keys(profile).some((code) => dimensions[code]) },
    { key: 'preference', title: '品牌与偏好', visible: Object.keys(preferences).some((code) => dimensions[code]) },
  ].filter((item) => item.visible);
  const active = charts.find((item) => item.key === view) || charts[0];
  if (!active) return null;
  return (
    <div className="wb-charts ud-charts" data-view={active.key}>
      <div className="wb-chart-toggle ud-chart-picker">
        {charts.map(({ key, title }) => (
          <button key={key} type="button" aria-pressed={active.key === key} onClick={() => setView(key)}>{title}</button>
        ))}
      </div>
      {dimensions.BT && (
        <DistributionChart title="用户阶段" stages={stages} unit="人" allLabel="用户数" resetLabel="全部阶段"
          filterLabel="筛选用户阶段" value={filters.BT === null ? '' : filters.BT}
          onChange={(value) => filter('BT', value === '' ? null : value)} />
      )}
      <DimensionChart {...props} title="基础画像" options={profile} />
      <DimensionChart {...props} title="品牌与偏好" options={preferences} />
    </div>
  );
}
