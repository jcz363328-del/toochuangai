import { Button, Drawer, Empty, Tag } from 'antd';
import { Sources } from '@ant-design/x';
import { FileSearchOutlined, FileTextOutlined, RightOutlined } from '@ant-design/icons';
import { safeHref, type Answer, type Evidence } from './api';

function Citation({ source }: { source: Evidence }) {
  const href = safeHref(source.local_url || source.url);
  return <Sources inline rootClassName="inline-source" popoverOverlayWidth="min(360px, 88vw)"
    title={<a className="citation" href={href} target="_blank" rel="noopener noreferrer">[{source.evidence_id.slice(1)}] {source.title} <span aria-hidden>↗</span></a>}
    items={[{ key: source.evidence_id, title: source.title, url: href, icon: <FileTextOutlined />,
      description: <div className="source-popover"><span>{source.kind} · 原文片段 {source.position}</span><p>{source.content.slice(0, 420)}{source.content.length > 420 ? '…' : ''}</p></div> }]} />;
}
export function AnswerView({ answer, onEvidence }: { answer: Answer; onEvidence: (sources: Evidence[]) => void }) {
  const lookup = new Map(answer.sources.map(source => [source.evidence_id, source]));
  return <div className="answer-content">
    {([['findings', '需求洞察'], ['actions', '建议与验证方向']] as const).map(([key, heading]) => !!answer[key]?.length && <section className="answer-section" key={key}>
      <h3>{heading}</h3>
      {answer[key].map((point, index) => <div className="answer-point" key={index}>
        <p><Tag color={point.kind === 'fact' ? 'green' : 'gold'} bordered={false}>{point.kind === 'fact' ? '研究依据' : '分析建议'}</Tag>{point.text}</p>
        <div className="citations">{point.evidence_ids.map(id => { const source = lookup.get(id); return source && <Citation key={id} source={source} />; })}</div>
      </div>)}
    </section>)}
    {!!answer.gaps?.length && <div className="evidence-boundary"><strong>证据边界</strong>{answer.gaps.map((gap, index) => <p key={index}>{gap}</p>)}</div>}
    {answer.mode !== 'analysis' && !!answer.sources.length && <Sources title="检索到的相关资料" rootClassName="fallback-sources" items={answer.sources.map(source => ({ key: source.evidence_id, title: source.title, url: safeHref(source.local_url || source.url), icon: <FileTextOutlined /> }))} />}
    {!!answer.sources.length && <Button type="text" className="evidence-trigger" icon={<FileSearchOutlined />} onClick={() => onEvidence(answer.sources)}>查看 {answer.sources.length} 条参考原文 <RightOutlined /></Button>}
  </div>;
}
export function EvidenceDrawer({ sources, onClose }: { sources: Evidence[] | null; onClose: () => void }) {
  return <Drawer title="参考原文" open={sources !== null} onClose={onClose} size={440}>
    <p className="drawer-intro">保留本次分析引用的原文片段，点击蓝色标题查看对应版本的全文。</p>
    {!sources?.length && <Empty description="暂时没有引用资料" />}
    {sources?.map(source => <article key={source.evidence_id} className="evidence-card">
      <a href={safeHref(source.local_url || source.url)} target="_blank" rel="noopener noreferrer">[{source.evidence_id.slice(1)}] {source.title} ↗</a>
      <div className="evidence-meta">{source.kind} · 原文片段 {source.position}{source.stage && ` · ${source.stage}`}</div>
      <details><summary>展开原文片段</summary><blockquote>{source.content}</blockquote></details>
    </article>)}
  </Drawer>;
}
