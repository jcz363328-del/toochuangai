import { useState } from 'react';
import type { Source } from './api';
import { matchesTopics, missingTopic } from './Topics';

type Stage = { key: string; name: string; tone: string; count: number };
type Props = {
  stages: Stage[];
  sources: Source[];
  filters: Record<string, string>;
  onStatus: (status: string) => void;
  onTopics: (topic: string, subtopic: string) => void;
};

function StatusChart({ stages, filters, onStatus }: Pick<Props, 'stages' | 'filters' | 'onStatus'>) {
  const total = stages.reduce((sum, stage) => sum + stage.count, 0);
  const current = stages.find((stage) => stage.key === filters.status);
  const select = (key: string) => onStatus(key === current?.key ? '' : key);
  let offset = 0;
  const slices = stages.map((stage) => {
    const start = offset;
    const percent = total ? (stage.count / total) * 100 : 0;
    offset += percent;
    const gap = stage.count === total ? 0 : Math.min(0.55, percent / 4);
    return { ...stage, start, percent, gap };
  });
  return (
    <section className="wb-chart wb-status-chart" aria-label="调研状态分布">
      <div className="wb-chart-heading">
        <h3>调研状态</h3>
        {current && <button type="button" onClick={() => onStatus('')}>全部状态</button>}
      </div>
      <div className="wb-chart-body">
        <div className="wb-donut">
          <svg viewBox="0 0 120 120" aria-hidden="true" fill="none" strokeWidth="15">
            <circle cx="60" cy="60" r="50" stroke="#edf1f7" />
            {slices.map(({ key, name, count, start, percent, gap, tone }) => count > 0 && (
              <circle key={key} className={'tone-' + tone} cx="60" cy="60" r="50" pathLength="100"
                transform="rotate(-90 60 60)" stroke="var(--tone, #8594ad)"
                strokeDasharray={`${percent - gap} 100`} strokeDashoffset={-start}
                opacity={current && current.key !== key ? 0.22 : 1} onClick={() => select(key)}>
                <title>{name} · {count} 项</title>
              </circle>
            ))}
          </svg>
          <div><strong>{current ? current.count : total}</strong><small>{current?.name || '全部调研'}</small></div>
        </div>
        <div className="wb-chart-legend">
          {slices.map(({ key, name, count, percent, tone }) => (
            <button key={key} type="button" className={'tone-' + tone} aria-label={'筛选状态 ' + name}
              aria-pressed={current?.key === key} onClick={() => select(key)}>
              <i className="wb-dot" /><span>{name}</span><b>{count}</b><small>{Math.round(percent)}%</small>
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}

function TopicChart({ sources, filters, onTopics }: Pick<Props, 'sources' | 'filters' | 'onTopics'>) {
  const [field, setField] = useState<'topic' | 'subtopic'>('topic');
  const main = field === 'topic';
  const counts = new Map<string, number>();
  for (const source of sources) {
    if (!main && !matchesTopics(source, { topic: filters.topic })) continue;
    const key = source[field] || missingTopic;
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  const rows = [...counts].sort(([a, x], [b, y]) => y - x || a.localeCompare(b, 'zh-CN'));
  const max = rows[0]?.[1] || 1;
  const rowCount = rows.length > 6 ? Math.ceil(rows.length / 2) : rows.length;
  return (
    <section className="wb-chart wb-topic-chart" aria-label="资料主题分布">
      <div className="wb-chart-heading">
        <h3>主题分布</h3>
        <div className="wb-chart-toggle">
          <button type="button" aria-pressed={main} onClick={() => setField('topic')}>主主题</button>
          <button type="button" aria-pressed={!main} onClick={() => setField('subtopic')}>子主题</button>
        </div>
      </div>
      {rows.length ? (
        <div className="wb-bars" style={{ gridTemplateRows: `repeat(${rowCount}, minmax(26px, 1fr))` }}>
          {rows.map(([key, count]) => {
            const name = key === missingTopic ? (main ? '未填主主题' : '未填子主题') : key;
            const selected = filters[field] === key;
            const next = selected ? '' : key;
            return (
              <button type="button" key={key} aria-label={'筛选' + (main ? '主主题 ' : '子主题 ') + name}
                aria-pressed={selected} title={name + ' · ' + count + ' 项'}
                onClick={() => main ? onTopics(next, '') : onTopics(filters.topic || '', next)}>
                <span>{name}</span>
                <i><i style={{ width: (count / max) * 100 + '%' }} /></i>
                <b>{count}</b>
              </button>
            );
          })}
        </div>
      ) : <small className="wb-no-topics">暂无符合条件的资料库主题</small>}
    </section>
  );
}

export function BoardCharts(props: Props) {
  const [topics, setTopics] = useState(false);
  return (
    <div className="wb-charts" data-view={topics ? 'topics' : 'status'}>
      <div className="wb-chart-toggle wb-chart-picker">
        <button type="button" aria-pressed={!topics} onClick={() => setTopics(false)}>调研状态</button>
        <button type="button" aria-pressed={topics} onClick={() => setTopics(true)}>主题分布</button>
      </div>
      <StatusChart {...props} />
      <TopicChart {...props} />
    </div>
  );
}
