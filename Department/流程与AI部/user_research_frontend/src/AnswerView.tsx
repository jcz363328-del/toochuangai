import { memo, useState } from 'react';
import { Button, Drawer, Empty, Progress, Spin, Tag } from 'antd';
import { Sources } from '@ant-design/x';
import { BarChartOutlined, ExperimentOutlined, FileSearchOutlined, FileTextOutlined, FormOutlined, ReloadOutlined } from '@ant-design/icons';
import { safeHref, type Answer, type Evidence, type Point, type SurveyStatistic } from './api';
import { DecisionView, decisionLabels } from './DecisionView';
import { ResearchStages, relevance, studyNote } from './ResearchStages';
import { CopyButton } from './CopyButton';

function pointText(point: Point) {
  return point.text.replace(/[（(](原始反馈|统计事实|分析推断|推断|分析建议)[）)]\s*$/, '');
}

function sampleLabel(stat?: SurveyStatistic) {
  if (!stat || stat.source_id.startsWith('wb:')) return '';
  return stat.answered + ' 条有效回答' + (stat.multiple ? ' · 多选' : '');
}

// Format the selected version only. Never copy the drawer's raw records or UI controls.
function answerText(answer: Answer, sections: [string, Point[]][]) {
  const blocks: string[] = [];
  function add(title: string, ...values: (string | undefined)[]) {
    const lines = values.filter(Boolean);
    if (lines.length) blocks.push([title, ...lines].join('\n'));
  }
  const { decision, advice, overview, sources, reviews, phase } = answer;
  if (phase && phase !== 'done') blocks.push('当前为阶段性回答，研究核对尚未完成。');
  add('通用建议（不作为内部调研结论）', advice);
  add(advice ? '内部研究依据' : answer.reading?.length || phase !== 'done' ? '初步判断' : '总体判断', overview);
  for (const [title, points] of sections) {
    add(title, ...points.map(p => {
      const refs = p.evidence_ids.map(id => {
        const title = sources.find(s => s.evidence_id === id)?.title;
        const sample = sampleLabel(answer.statistics?.find(s => s.evidence_id === id));
        return title && sample ? title + ' · ' + sample : title;
      }).filter(Boolean);
      return (p.origin === 'rule' ? '（预设规则）' : '') + pointText(p) +
        (refs.length ? '（来源：' + [...new Set(refs)].join('、') + '）' : '');
    }));
  }
  if (decision) {
    const enough = decision.status === 'sufficient';
    const lead = answer.findings.find(p => p.kind === 'fact')?.text;
    add(decisionLabels[decision.status], decision.scope, (enough || !lead) && decision.conclusion !== lead ? decision.conclusion : '');
    add('判断依据', ...decision.basis.map(item => item.text));
    if (decision.segments.length) add('匹配的用户画像', ...decision.segments.map(s => s.label + ' · ' + s.count + ' 份档案'),
      '匹配档案数不代表参与人数或支持该结论的人数。');
    add('还缺什么', ...decision.gaps);
    add(enough ? '适用人群' : '建议了解', decision.audience);
    add('决策建议', decision.recommendation);
    add('建议补问', ...decision.questions);
  }
  add('人群范围', answer.audience);
  add('建议补问', ...(answer.questions || []));
  add('证据局限', ...(answer.gaps || []));
  add('数据支撑', answer.statistics_note);
  for (const doc of sources) {
    if (!phase || !doc.evidence_id.startsWith('R')) continue;
    const review = reviews?.find(r => 'R' + r.id === doc.evidence_id);
    const status = review ? relevance[review.fit] : '相关性未核实';
    add(doc.title + '（' + doc.kind + ' · ' + status + '）', review?.summary || doc.summary_preview, studyNote(doc, review?.note));
  }
  if (answer.mode === 'evidence_only') add('检索到的相关资料', ...sources.map(s => s.title));
  return blocks.join('\n\n');
}

const StatisticsCard = memo(function StatisticsCard({ stat, number }: { stat: SurveyStatistic; number?: number }) {
  const [expanded, setExpanded] = useState(false);
  const options = [...stat.options].sort((a, b) => b.count - a.count);
  const profile = stat.source_id.startsWith('wb:') && stat.table.startsWith('可见档案');
  const aggregate = stat.source_id.startsWith('wb:');
  return <article className="statistics-card">
    <div className="statistics-card-top">
      {number && <b>统计 {number}</b>}
      <Tag color="blue" bordered={false}>{profile ? '用户画像' : aggregate ? '答卷汇总' : stat.multiple ? '多选题' : '单选题'}</Tag>
      <span>{stat.table}{stat.stage && ` · ${stat.stage}`}</span>
      {stat.answered < 5 && <Tag color="gold" bordered={false}>仅 {stat.answered} 条回答</Tag>}
    </div>
    <h4>{stat.question}</h4>
    <div className="statistics-sample"><div><strong>{stat.answered}<small> 条</small></strong><span>{profile ? '已记录该特征' : '本题有效回答'}</span></div><p>全表 {stat.total_records} 条记录<br />{profile ? '未记录' : '本题未回答'} {stat.missing} 条</p></div>
    <div className="statistics-options">{(expanded ? options : options.slice(0, 3)).map(option => <div className="statistics-option" key={option.label}>
      <div className="option-heading"><span>{option.label}</span><strong>{option.percent.toFixed(1)}%</strong></div>
      <Progress percent={option.percent} showInfo={false} size="small" strokeColor="#6c93ed" trailColor="#edf2fc" />
      <div className="option-count">{option.count} / {stat.answered} {profile ? '份档案' : '条回答记录'}</div>
    </div>)}</div>
    {options.length > 3 && <Button type="link" size="small" className="statistics-expand" onClick={() => setExpanded(!expanded)}>{expanded ? '收起选项' : `查看全部 ${options.length} 个选项`}</Button>}
    <p className="statistics-method">{aggregate
      ? (profile ? '占比按已记录该特征的档案计算，不能代表本次问卷的回答者。' : '占比按本题有效答卷计算，答卷数不等于去重人数。') + '仅展示达到汇总门槛的值。'
      : '占比 = 选项回答记录数 ÷ 本题有效回答数。' + (stat.multiple ? '多选题，每条记录可选多项，比例之和可能超过 100%。' : '单选题，四舍五入后比例之和可能略有差异。') + '记录条数不等于去重人数。'}</p>
    <a className="statistics-source" href={safeHref(stat.local_url || stat.url)} target="_blank" rel="noopener noreferrer"><FileTextOutlined /> {stat.title} ↗</a>
    {!!stat.saved_at && <p className="statistics-saved">存档于 {new Date(stat.saved_at).toLocaleDateString('zh-CN', { timeZone: 'Asia/Shanghai' })}</p>}
  </article>;
});

function Citation({ source }: { source: Evidence }) {
  const href = safeHref(source.local_url || source.url);
  return <Sources inline rootClassName="inline-source" popoverOverlayWidth="min(360px, 88vw)"
    title={<a className="citation" aria-label={'查看原文 ' + source.evidence_id.slice(1) + ' ' + source.title}
      href={href} target="_blank" rel="noopener noreferrer">[{source.evidence_id.slice(1)}]</a>}
    items={[{ key: source.evidence_id, title: source.title, url: href, icon: <FileTextOutlined />,
      description: <div className="source-popover"><span>{source.kind} · 原文片段 {source.position}</span><p>{source.content.slice(0, 420)}{source.content.length > 420 ? '…' : ''}</p></div> }]} />;
}
function StatisticsDrawer({ statistics, active, select }: {
  statistics: SurveyStatistic[];
  active?: string;
  select: (id?: string) => void;
}) {
  const index = statistics.findIndex(item => item.statistic_id === active);
  const stat = statistics[index];
  return <Drawer title="数据支撑" open={!!stat} onClose={() => select()} size={485} destroyOnHidden>
    {stat && <>
      {statistics.length > 1 && <div className="statistics-picker">
        <select aria-label="选择统计题目" value={active} onChange={event => select(event.target.value)}>
          {statistics.map((item, i) => <option key={item.statistic_id} value={item.statistic_id}>{i + 1}. {item.question}</option>)}
        </select>
        <Button size="small" disabled={!index} onClick={() => select(statistics[index - 1].statistic_id)}>上一题</Button>
        <span>{index + 1} / {statistics.length}</span>
        <Button size="small" disabled={index === statistics.length - 1} onClick={() => select(statistics[index + 1].statistic_id)}>下一题</Button>
      </div>}
      <StatisticsCard key={stat.statistic_id} stat={stat} />
    </>}
  </Drawer>;
}

export function AnswerView({ answer: original, detailed, onEvidence, onRequest, onDeepen, onDetail, onRetry, disabled }: {
  answer: Answer;
  detailed?: boolean;
  onEvidence: (sources: Evidence[]) => void;
  onRequest?: () => void;
  onDeepen?: () => void;
  onDetail?: () => void;
  onRetry?: () => void;
  disabled?: boolean;
}) {
  const [statId, setStatId] = useState<string>();
  const [firstVersion, setFirstVersion] = useState(false);
  const answer = original.expanded && !firstVersion ? { ...original, ...original.expanded } : original;
  const lookup = new Map(answer.sources.map(source => [source.evidence_id, source]));
  const stats = answer.statistics || [];
  const previousWithoutStats = detailed && !stats.length && !answer.statistics_note && answer.phase === 'done';
  const pending = answer.mode === 'preview';
  if (answer.mode === 'no_evidence' || answer.mode === 'review_required') {
    const { decision } = answer;
    const title = answer.mode === 'review_required' ? '历史回答已标记' : '暂无直接证据';
    const gaps = decision?.gaps.length ? decision.gaps : answer.gaps;
    const link = safeHref(answer.sources.find(item => item.context_only)?.local_url);
    const retry = answer.mode === 'review_required' || decision?.status === 'unavailable';
    return <div className="answer-content selection-answer">
      <section className="selection-research">
        <strong>{title}</strong>
        {gaps.map((line, i) =>
          <p key={line}>{line} {i === 0 && link && <a href={link} target="_blank" rel="noopener noreferrer">查看相关研究 ↗</a>}</p>)}
        {decision && <details open>
          <summary>建议调研对象与补问</summary>
          <p>{decision.audience}</p>
          <ol>{decision.questions.map(q => <li key={q}>{q}</li>)}</ol>
        </details>}
      </section>
      <div className="answer-tools">
        <CopyButton label="复制回答" getText={() => [title, ...gaps, decision?.audience, ...(decision?.questions || [])].filter(Boolean).join('\n')} />
        {retry && onRetry && <Button size="small" type="text" icon={<ReloadOutlined />} disabled={disabled} onClick={onRetry}>重新分析</Button>}
        {onRequest && <Button size="small" type="text" className="request-from-answer" icon={<FormOutlined />} onClick={onRequest}>转为调研需求</Button>}
      </div>
    </div>;
  }
  const coverage = answer.coverage;
  const range = !answer.phase && coverage && <span className="analysis-coverage" title="资料和片段数量不代表受访者人数">
    {answer.focus && answer.focus + ' · '}{coverage.sources} 份资料 · {coverage.passages} 处原文
  </span>;
  if (pending && !answer.findings.length) {
    const stat = answer.preview_id ? stats.find(item => item.evidence_id === answer.preview_id) : stats[0];
    const source = answer.preview_id ? lookup.get(answer.preview_id) : stat ? lookup.get(stat.evidence_id) : answer.sources[0];
    const excerpt = answer.excerpt || source?.content || '';
    return <section className="research-preview">
      <div className="analysis-loading"><Spin size="small" />已找到资料，正在整理发现… {range}</div>
      {stat ? <>
        <strong>{stat.question}</strong>
        <p>{stat.table} · {stat.answered} 条有效记录{stat.multiple && ' · 多选'}</p>
        {[...stat.options].sort((a, b) => b.count - a.count).slice(0, 3).map(option =>
          <div className="preview-option" key={option.label}>
            <span>{option.label}</span><b>{option.count} / {stat.answered}　{option.percent.toFixed(1)}%</b>
          </div>)}
      </> : source && <><strong>相关原文</strong><p>{excerpt.slice(0, 260)}{excerpt.length > 260 && '…'}</p></>}
      {source && <a href={safeHref(source.local_url || source.url)} target="_blank" rel="noopener noreferrer">{source.title} ↗</a>}
      <Button type="link" size="small" onClick={() => onEvidence(answer.sources)}>查看参考原文</Button>
    </section>;
  }

  const facts = answer.findings.filter(item => item.kind === 'fact');
  const lead = facts[0];
  const otherFacts = facts.slice(1);
  const isInterview = (point: Point) => !point.statistic_ids?.length && point.evidence_ids.length > 0 &&
    point.evidence_ids.every(id => lookup.get(id)?.kind === '深访');
  const leadTitle = answer.phase ? '精读结论' : answer.mode === 'extractive' || answer.mode === 'local_analysis'
    ? (lead?.statistic_ids?.length ? '题目统计' : '原文摘录')
    : answer.mode === 'partial' ? '初步发现' : lead && isInterview(lead) ? '核心反馈' : '核心发现';
  const groups: [string, Point[]][] = [
    ['访谈反馈', otherFacts.filter(isInterview)],
    ['其他发现', otherFacts.filter(item => !isInterview(item) && !item.statistic_ids?.length)],
    ['统计结果', otherFacts.filter(item => !!item.statistic_ids?.length)],
    ['分析推断', answer.findings.filter(item => item.kind !== 'fact')],
    ['验证建议', answer.actions],
  ];
  function renderPoint(point: Point) {
    const refs = point.statistic_ids?.filter(id => stats.some(s => s.statistic_id === id)) || [];
    return <div className="answer-point">
      {point.origin && <Tag bordered={false}>{point.origin === 'rule' ? '预设规则' : refs.length ? '题目统计' : '原文摘录'}</Tag>}
      <span>{pointText(point)}</span>
      {point.evidence_ids.map(id => {
        const source = lookup.get(id);
        return source && <Citation key={id} source={source} />;
      })}
      {refs.map(id => {
        const sample = answer.phase && sampleLabel(stats.find(s => s.statistic_id === id));
        return <button key={id} className="statistics-jump" type="button" onClick={() => setStatId(id)}>
          <BarChartOutlined />查看统计 {stats.findIndex(s => s.statistic_id === id) + 1}{sample && ' · ' + sample}
        </button>;
      })}
    </div>;
  }
  return <div className={pending ? 'research-preview is-answering' : 'answer-content'}>
    {answer.phase && <ResearchStages answer={answer} />}
    {original.expanding && <div className="detail-status" role="status"><Spin size="small" />正在补充完整分析，可继续提问</div>}
    {original.expanded && <div className="detail-status">
      <div className="research-speed" role="group" aria-label="回答版本">
        <button type="button" aria-pressed={!firstVersion} onClick={() => setFirstVersion(false)}>完整分析</button>
        <button type="button" aria-pressed={firstVersion} onClick={() => setFirstVersion(true)}>首版回答</button>
      </div>
      {firstVersion ? (original.mode === 'local_analysis' ? '本地整理，推断与建议来自预设规则' : '初步结果')
        : original.expanded.elapsed_ms != null && '完整用时 ' + (original.expanded.elapsed_ms / 1000).toFixed(1) + ' 秒'}
    </div>}
    {pending && <div className="analysis-loading"><Spin size="small" />正在整理后续分析，以下为初步发现…</div>}
    {lead ? <section className="answer-lead">
      <div><h3>{leadTitle}</h3>{range}</div>
      {renderPoint(lead)}
    </section> : range}
    {!pending && answer.decision && <DecisionView decision={answer.decision} lead={lead?.text}
      sources={lookup} onEvidence={onEvidence} />}
    <div className="answer-groups">
      {groups.map(([heading, points]) => !!points.length && <section className="answer-section" key={heading}>
        <h3>{heading}</h3>
        <ul>{points.map((point, index) => <li key={index}>{renderPoint(point)}</li>)}</ul>
      </section>)}
    </div>
    {answer.audience && <div className="evidence-boundary"><strong>人群范围</strong><p>{answer.audience}</p></div>}
    {!!answer.questions?.length && <div className="evidence-boundary"><strong>建议补问</strong>
      <div>{answer.questions.map((text, i) => <p key={i}>{text}</p>)}</div></div>}
    {!!answer.gaps?.length && <div className="evidence-boundary">
      <strong>{answer.mode === 'analysis' || answer.mode === 'local_analysis' ? '证据局限' : '分析说明'}</strong>
      <div>{answer.gaps.map((gap, index) => <p key={index}>{gap}</p>)}</div>
    </div>}
    {answer.mode === 'evidence_only' && !!answer.sources.length &&
      <Sources title="检索到的相关资料" rootClassName="fallback-sources" items={answer.sources.map(source => ({
        key: source.evidence_id, title: source.title, url: safeHref(source.local_url || source.url), icon: <FileTextOutlined />,
      }))} />}
    {!pending && (stats.length > 0 || answer.statistics_note || previousWithoutStats) &&
      <section className="statistics-section" aria-label="数据支撑">
        <h3>数据支撑{stats.length > 0 && <small> · {stats.length} 项</small>}</h3>
        {stats.length > 0 ? <>
          <p>各题按自己的有效记录计算占比，不合并不同问卷的样本。</p>
          <div className="statistics-grid">
            {stats.map((stat, i) => <StatisticsCard key={stat.statistic_id} stat={stat} number={i + 1} />)}
          </div>
        </> : <p>{answer.statistics_note || '这条历史回答没有保存统计数据，可重新分析核对原始资料。'}</p>}
      </section>}
    <div className="answer-tools">
      {answer.mode !== 'access_changed' && !!(answer.overview || answer.advice || answer.findings.length ||
        answer.actions.length || answer.decision || answer.gaps?.length || answer.mode === 'evidence_only') &&
        <CopyButton label="复制回答" getText={() => answerText(answer, [[leadTitle, lead ? [lead] : []], ...groups])} />}
      {(answer.phase === 'partial' || previousWithoutStats) && onRetry && <Button size="small" type="text" icon={<ReloadOutlined />} disabled={disabled} onClick={onRetry}>重新分析</Button>}
      {onDeepen && <Button size="small" type="text" className="research-deepen" icon={<ExperimentOutlined />}
        aria-label="深入分析此问题" disabled={disabled} onClick={onDeepen}>深入分析</Button>}
      {onDetail && <Button size="small" type="text" className="research-deepen" icon={<FileTextOutlined />}
        aria-label="详细回答此问题" disabled={disabled} onClick={onDetail}>详细回答</Button>}
      {!!stats.length && <Button size="small" type="text" icon={<BarChartOutlined />}
        onClick={() => setStatId(stats[0].statistic_id)}>数据支撑 · {stats.length} 项</Button>}
      {!!answer.sources.some(item => !item.evidence_id.startsWith('R')) && <Button type="text" size="small" className="evidence-trigger" icon={<FileSearchOutlined />}
        onClick={() => onEvidence(answer.sources.filter(item => !item.evidence_id.startsWith('R')))}>参考原文 · {answer.sources.filter(item => !item.evidence_id.startsWith('R')).length} 条</Button>}
      {onRequest && <Button size="small" type="text" className="request-from-answer" icon={<FormOutlined />} onClick={onRequest}>转为调研需求</Button>}
    </div>
    {!!stats.length && <StatisticsDrawer statistics={stats} active={statId} select={setStatId} />}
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
