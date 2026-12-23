import { useId, useState } from 'react';
import { Button, Drawer, Empty, Progress, Spin, Tag } from 'antd';
import { Sources } from '@ant-design/x';
import { FileSearchOutlined, FileTextOutlined, RightOutlined } from '@ant-design/icons';
import { safeHref, type Answer, type Evidence, type SurveyStatistic } from './api';

function StatisticsCard({ stat, anchor }: { stat: SurveyStatistic; anchor: string }) {
  const [expanded, setExpanded] = useState(false);
  const options = [...stat.options].sort((a, b) => b.count - a.count);
  return <article id={anchor} className="statistics-card">
    <div className="statistics-card-top"><Tag color="blue" bordered={false}>{stat.multiple ? '多选题' : '单选题'}</Tag><span>{stat.table}{stat.stage && ` · ${stat.stage}`}</span>{stat.answered < 5 && <Tag color="gold" bordered={false}>仅 {stat.answered} 条回答</Tag>}</div>
    <h4>{stat.question}</h4>
    <div className="statistics-sample"><div><strong>{stat.answered}<small> 条</small></strong><span>本题有效回答</span></div><p>全表 {stat.total_records} 条记录<br />本题未回答 {stat.missing} 条</p></div>
    <div className="statistics-options">{(expanded ? options : options.slice(0, 3)).map(option => <div className="statistics-option" key={option.label}>
      <div className="option-heading"><span>{option.label}</span><strong>{option.percent.toFixed(1)}%</strong></div>
      <Progress percent={option.percent} showInfo={false} size="small" strokeColor="#6c93ed" trailColor="#edf2fc" />
      <div className="option-count">{option.count} / {stat.answered} 条回答记录</div>
    </div>)}</div>
    {options.length > 3 && <Button type="link" size="small" className="statistics-expand" onClick={() => setExpanded(!expanded)}>{expanded ? '收起选项' : `查看全部 ${options.length} 个选项`}</Button>}
    <p className="statistics-method">占比 = 选项回答记录数 ÷ 本题有效回答数。{stat.multiple ? '多选题，每条记录可选多项，比例之和可能超过 100%。' : '单选题，四舍五入后比例之和可能略有差异。'}记录条数不等于去重人数。</p>
    <a className="statistics-source" href={safeHref(stat.local_url || stat.url)} target="_blank" rel="noopener noreferrer"><FileTextOutlined /> {stat.title} ↗</a>
    <p className="statistics-saved">存档于 {new Date(stat.saved_at).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' })} · 统计仅反映本题回答记录</p>
  </article>;
}

function Citation({ source }: { source: Evidence }) {
  const href = safeHref(source.local_url || source.url);
  return <Sources inline rootClassName="inline-source" popoverOverlayWidth="min(360px, 88vw)"
    title={<a className="citation" href={href} target="_blank" rel="noopener noreferrer">[{source.evidence_id.slice(1)}] {source.title} <span aria-hidden>↗</span></a>}
    items={[{ key: source.evidence_id, title: source.title, url: href, icon: <FileTextOutlined />,
      description: <div className="source-popover"><span>{source.kind} · 原文片段 {source.position}</span><p>{source.content.slice(0, 420)}{source.content.length > 420 ? '…' : ''}</p></div> }]} />;
}
export function AnswerView({ answer, onEvidence }: { answer: Answer; onEvidence: (sources: Evidence[]) => void }) {
  const statisticsId = useId();
  const lookup = new Map(answer.sources.map(source => [source.evidence_id, source]));
  if (answer.mode === 'preview') {
    const stat = answer.statistics?.[0];
    const source = stat ? lookup.get(stat.evidence_id) : answer.sources[0];
    return <section className="research-preview">
      <div className="analysis-loading"><Spin size="small" />已找到相关资料，正在整理结论和建议…</div>
      {stat ? <>
        <strong>{stat.question}</strong>
        <p>{stat.table} · {stat.answered} 条有效记录{stat.multiple && ' · 多选'}</p>
        {[...stat.options].sort((a, b) => b.count - a.count).slice(0, 3).map(option =>
          <div className="preview-option" key={option.label}>
            <span>{option.label}</span><b>{option.count} / {stat.answered}　{option.percent.toFixed(1)}%</b>
          </div>)}
      </> : source && <><strong>相关原文</strong><p>{source.content.slice(0, 200)}{source.content.length > 200 && '…'}</p></>}
      {source && <a href={safeHref(source.local_url || source.url)} target="_blank" rel="noopener noreferrer">{source.title} ↗</a>}
      <Button type="link" size="small" onClick={() => onEvidence(answer.sources)}>查看参考原文</Button>
    </section>;
  }
  return <div className="answer-content">
    {answer.coverage && <div className="analysis-coverage">本次检索覆盖 {answer.coverage.sources} 份资料 · {answer.coverage.passages} 个原文片段<span>此处为资料范围，不是受访者人数</span></div>}
    {([['findings', '需求洞察'], ['actions', '建议与验证方向']] as const).map(([key, heading]) => !!answer[key]?.length && <section className="answer-section" key={key}>
      <h3>{heading}</h3>
      {answer[key].map((point, index) => <div className="answer-point" key={index}>
        <p><Tag color={point.kind === 'fact' ? 'green' : 'gold'} bordered={false}>{point.kind === 'fact' ? '研究依据' : '分析建议'}</Tag>{point.text}</p>
        <div className="citations">{point.evidence_ids.map(id => { const source = lookup.get(id); return source && <Citation key={id} source={source} />; })}</div>
        {!!point.statistic_ids?.length && <Button type="link" size="small" className="statistics-jump" onClick={() => document.getElementById(`${statisticsId}-${point.statistic_ids![0]}`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })}>查看对应统计</Button>}
      </div>)}
    </section>)}
    {!!answer.gaps?.length && <div className="evidence-boundary"><strong>证据边界</strong>{answer.gaps.map((gap, index) => <p key={index}>{gap}</p>)}</div>}
    {answer.statistics !== undefined && <section className="statistics-section" aria-label="数据支撑">
      <h3>数据支撑</h3>
      {answer.statistics.length ? <><p className="statistics-intro">以下按相关题目的完整回答统计，不合并不同问卷的样本。</p><div className="statistics-grid">{answer.statistics.map(stat => <StatisticsCard stat={stat} key={stat.statistic_id} anchor={`${statisticsId}-${stat.statistic_id}`} />)}</div></>
        : <p className="statistics-empty">本次未提取到可核对的完整题目统计，分析仅作为定性参考，不据此推算整体占比。</p>}
    </section>}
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
