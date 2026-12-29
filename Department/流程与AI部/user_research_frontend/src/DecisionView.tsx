import { safeHref, type Decision, type Evidence } from './api';

export const decisionLabels = {
  sufficient: '现有证据可以回答',
  partial: '还需补充证据',
  insufficient: '缺少直接证据',
  unavailable: '部分资料暂不可用',
};

export function DecisionView({ decision: d, sources, onEvidence, lead }: {
  decision: Decision;
  sources?: Map<string, Evidence>;
  onEvidence?: (items: Evidence[]) => void;
  lead?: string;
}) {
  const enough = d.status === 'sufficient';
  return (
    <section className="decision-check" data-status={d.status} aria-label="证据判断">
      <div className="decision-title"><strong>{decisionLabels[d.status]}</strong><span>{d.scope}</span></div>
      {lead !== d.conclusion && (!sources || enough || !lead) && <p>{d.conclusion}</p>}
      {!!d.basis.length && <details open={!sources}>
        <summary>查看判断依据 · {d.basis.length} 条</summary>
        <ul>{d.basis.map((fact, i) => {
          const doc = sources?.get(fact.id);
          const url = safeHref(fact.url);
          return <li key={i}>{fact.text}{' '}
            {doc && onEvidence ? <button type="button" onClick={() => onEvidence([doc])}>{doc.title}</button>
              : url ? <a href={url} target="_blank" rel="noopener noreferrer">{fact.title}</a> : fact.title}
          </li>;
        })}</ul>
      </details>}
      {!!d.segments.length && <div>
        <b>匹配的用户画像</b>
        {d.segments.map(group => <p key={group.label}>{group.label} · {group.count} 份档案</p>)}
        <small>匹配档案数不代表参与人数或支持该结论的人数。</small>
      </div>}
      {d.gaps.length > 0 && <div><b>还缺什么</b><ul>{d.gaps.map(g => <li key={g}>{g}</li>)}</ul></div>}
      {d.audience && <p><b>{enough ? '适用人群' : '建议了解'}</b>　{d.audience}</p>}
      {d.recommendation && <p><b>决策建议</b>　{d.recommendation}</p>}
      {!!d.questions.length && <details open={!sources}>
        <summary>建议补问 · {d.questions.length} 题</summary>
        <ol>{d.questions.map(q => <li key={q}>{q}</li>)}</ol>
      </details>}
    </section>
  );
}
