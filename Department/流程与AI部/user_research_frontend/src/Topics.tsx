import type { Source } from './api';

export type TopicSelection = { topic?: string; subtopic?: string };
type Controls = {
  selection: TopicSelection;
  onChange: (topic: string, subtopic: string) => void;
};

export const missingTopic = '__untagged__';
const labels = { topic: '主主题', subtopic: '子主题' };

export function matchesTopics(source: Source, { topic, subtopic }: TopicSelection) {
  return (!topic || (source.topic || missingTopic) === topic) &&
    (!subtopic || (source.subtopic || missingTopic) === subtopic);
}

export function TopicFilters({ sources, selection, onChange }: Controls & { sources: Source[] }) {
  const { topic = '', subtopic = '' } = selection;
  const children = sources.filter((s) => matchesTopics(s, { topic }));
  return (
    <>
      {(['topic', 'subtopic'] as const).map((key) => {
        const main = key === 'topic';
        const items = main ? sources : children;
        const values = new Set(items.map((s) => s[key] || missingTopic));
        const selected = selection[key] || '';
        // A refresh can remove the last matching source. Keep the filter clearable.
        if (selected) values.add(selected);
        const hasMissing = values.delete(missingTopic);
        return (
          <select
            key={key}
            aria-label={'全部' + labels[key]}
            value={selected}
            onChange={(e) => main ? onChange(e.target.value, '') : onChange(topic, e.target.value)}
          >
            <option value="">全部{labels[key]}</option>
            {[...values].sort((a, b) => a.localeCompare(b, 'zh-CN')).map((value) => (
              <option key={value} value={value}>{value}</option>
            ))}
            {hasMissing && <option value={missingTopic}>未填{labels[key]}</option>}
          </select>
        );
      })}
    </>
  );
}

export function TopicTags({ source, selection, onChange }: Controls & { source: Source }) {
  if (!source.topic && !source.subtopic) return null;
  return (
    <span className="research-topics">
      {(['topic', 'subtopic'] as const).map((key) => {
        const value = source[key];
        if (!value) return null;
        const selected = selection[key] === value;
        const next = selected ? '' : value;
        return (
          <button
            key={key}
            type="button"
            className={'research-' + key}
            aria-label={labels[key] + ' ' + value}
            aria-pressed={selected}
            title={(selected ? '取消筛选' : '筛选') + labels[key] + '「' + value + '」'}
            onClick={() => key === 'topic' ? onChange(next, '') : onChange(selection.topic || '', next)}
          >
            {value}
          </button>
        );
      })}
    </span>
  );
}
