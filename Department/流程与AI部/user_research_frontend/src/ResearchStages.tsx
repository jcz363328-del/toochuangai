import { CheckCircleFilled, LoadingOutlined } from '@ant-design/icons';
import { safeHref, type Answer, type Evidence } from './api';

export const relevance = { direct: '直接相关', context: '背景资料', skip: '已排除' };

export function studyNote(doc: Evidence, note?: string) {
  // A single survey response alone does not establish that an interview took place.
  if (note?.includes('深访') && doc.kind !== '深访' && !/深访|深度访谈/.test(doc.title + doc.content)) return '';
  return note;
}

export function ResearchStages({ answer }: { answer: Answer }) {
  const { phase, total_titles: total, overview, advice, reviews = [], reading = [] } = answer;
  const done = phase === 'done';
  const stopped = phase === 'partial';
  const selected = answer.sources.filter(s => s.evidence_id.startsWith('R'));
  const kinds = [...new Set(selected.map(doc => doc.kind))].map(kind =>
    kind + ' ' + selected.filter(doc => doc.kind === kind).length + ' 份');
  const remaining = selected.length - reviews.length;
  const checked = '已核对 ' + reviews.length + ' / ' + selected.length + ' 份研究';
  const readCount = reading.length ? ' · 已精读 ' + reading.length + ' 份原文' : '';
  const partialStatus = remaining > 0 ? checked + readCount + ' · 另有 ' + remaining + ' 份相关性未核实'
    : selected.length ? checked + readCount + ' · 原文核对未完成'
      : advice ? '已给出通用建议 · 研究核对未完成' : '本次分析未完成';
  const active = phase === 'titles' ? 0 : phase === 'overview' ? 1 : 2;
  const steps = ['筛选标题', '分析摘要', '精读核对'];
  const progress = answer.rechecking ? checked + '，正在补核遗漏的 ' + answer.rechecking + ' 份'
    : phase === 'titles' ? (total == null ? '读取可见目录' : '正在筛选 ' + total + ' 份资料')
    : phase === 'overview' ? (selected.length ? '逐份分析，已完成 ' + reviews.length + ' / ' + selected.length : '正在核对资料能否回答问题')
      : '正在精读 ' + reading.length + ' 份研究';
  return <section className="research-stages">
    <div className="stage-track" role="status">
      {done ? <><CheckCircleFilled /> 已核对 {total} 个标题 · {selected.length ? '逐份核对 ' + reviews.length + ' / ' + selected.length + ' 份摘要' : '没有入选研究'}{readCount}</> : stopped ? partialStatus :
        steps.map((text, i) => <span key={text} data-state={i === active ? 'active' : i < active ? 'done' : 'later'}>
          {i === active ? <LoadingOutlined /> : i < active ? <CheckCircleFilled /> : <i>{i + 1}</i>}{text}
        </span>)}
    </div>
    {!done && !stopped && <div className="stage-activity">{progress}…</div>}
    {!!answer.duplicates && <div className="stage-activity">已合并 {answer.duplicates} 份正文相同的资料</div>}
    {answer.focus && !overview && !advice && <p className="stage-focus">{answer.focus}</p>}
    {advice && <div className="stage-advice">
      <h3>通用建议 <small>{done && !reviews.some(r => r.fit === 'direct')
        ? '当前资料未提供直接依据，不作为内部调研结论' : '不作为内部调研结论'}</small></h3>
      <p>{advice}</p>
    </div>}
    {overview && <div className="stage-overview">
      <h3>{advice ? '内部研究依据' : reading.length || !done ? '初步判断' : '总体判断'}
        {answer.overview_count != null && answer.overview_count < selected.length &&
          <small> · 仅基于已读的 {answer.overview_count} 份研究，另有 {selected.length - answer.overview_count} 份待核对</small>}
      </h3>
      <p>{overview}</p>
    </div>}
    {!!selected.length && <details className="stage-studies" open={selected.length <= 3 || !done}>
      <summary>入选研究 · {selected.length} 份{(done || stopped) && <small>{kinds.join(' · ')}</small>}</summary>
      {selected.map(doc => {
        const id = Number(doc.evidence_id.slice(1));
        const review = reviews.find(r => r.id === id);
        const note = studyNote(doc, review?.note);
        return <article key={id}>
          <div><a href={safeHref(doc.local_url)} target="_blank" rel="noopener noreferrer">{doc.title} ↗</a>
            <small>{doc.kind} · {review ? relevance[review.fit] : stopped || done
              ? doc.summary_preview ? '已读取摘要 · 相关性未核实' : '相关性未核实'
              : answer.rechecking ? '正在补核' : '待分析'}{reading.includes(id) && ' · 精读'}</small></div>
          {(review?.summary || doc.summary_preview) && <p>{review?.summary || doc.summary_preview}</p>}
          {note && <p className="stage-note">{note}</p>}
          {doc.summary_url && <a href={safeHref(doc.summary_url)} target="_blank" rel="noopener noreferrer">查看完整摘要 ↗</a>}
        </article>;
      })}
    </details>}
  </section>;
}
