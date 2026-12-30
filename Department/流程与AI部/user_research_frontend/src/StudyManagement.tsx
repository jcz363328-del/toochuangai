import { useEffect, useState } from 'react';
import { Alert, App, Button, Drawer, Input, Popconfirm, Spin, Switch, Tag } from 'antd';
import { api, errorText, ownerLabel, safeHref, timeLabel, type Source } from './api';

export type Management = {
  status: string; revision: number; auto_sync: boolean; source_url?: string; syncing: boolean;
  completed_at?: string; completed_by?: string; owner?: string; last_success?: string; error?: string;
  events: { event: string; recorded_at: string; actor: string; note: string }[];
};
const statusNames: Record<string, string> = {
  active: '进行中', queued: '排队中', paused: '已暂停', done: '已完成', unknown: '状态待确认',
};
const actions: Record<string, string> = {
  start: '开始调研', sync: '立即同步', pause: '暂停调研', resume: '恢复调研',
  finish: '设为已完成', reopen: '重新开启', settings: '保存设置', sync_error: '同步失败', previous_report: '上次归档结论',
};
const eventNames = { ...actions, sync: '同步成功', settings: '更新同步设置' } as Record<string, string>;
type Submit = (event: string, changes?: Record<string, unknown>) => Promise<void>;

export function StudyControls({ info, survey, historical, bound, submit, disabled }: {
  info: Management; survey: boolean; historical?: boolean; bound?: boolean; submit: Submit; disabled: boolean;
}) {
  const [url, setUrl] = useState(info.source_url || '');
  const [auto, setAuto] = useState(info.auto_sync);
  const changed = url.trim() !== (info.source_url || '') || auto !== info.auto_sync;
  const linked = historical ? !!info.source_url : bound;
  const working = disabled || info.syncing;
  const active = info.status === 'active';
  const done = info.status === 'done';
  const save = () => submit('settings', { auto_sync: auto, ...(historical ? { source_url: url.trim() } : {}) });
  const transition = (event: string, message: string) => (
    <Popconfirm title={actions[event] + '？'} description={message} okText="确认" cancelText="取消"
      disabled={working || changed} onConfirm={() => submit(event)}>
      <Button type={['finish','start','reopen','resume'].includes(event) ? 'primary' : 'default'}
        disabled={working || changed}>{actions[event]}</Button>
    </Popconfirm>
  );
  return <div className="wb-box wb-stack study-controls">
    <h3>调研管理</h3>
    {info.owner && <small>负责人　{info.owner}</small>}
    {done && info.completed_at && <small>完成于 {timeLabel(info.completed_at)}　{info.completed_by}</small>}
    {survey && (historical || linked) && <>
      {historical && !done && <label className="wb-label">
        <span>飞书问卷结果表</span>
        <Input value={url} maxLength={1000} placeholder="粘贴结果表链接，多张结果表请指定 table"
          disabled={working} onChange={e => setUrl(e.target.value)} allowClear />
      </label>}
      {!done && <div className="wb-row">
        <Switch aria-label="每日自动同步" checked={auto && (!historical || !!url.trim())} disabled={working || (historical && !url.trim())}
          onChange={setAuto} />
        <span>每日自动同步</span>
        {changed && <Button disabled={working} type="primary" onClick={save}>保存设置</Button>}
      </div>}
      <small>{done ? '已停止自动同步。' : !active ? '进行中才会自动同步。'
        : !linked ? '绑定结果表后可每天同步答卷。' : auto ? '每天北京时间 02:00 更新回收量、脱敏答卷和统计。' : '自动同步已关闭。'}</small>
      {info.last_success && <small>最近同步成功　{timeLabel(info.last_success)}</small>}
      {info.error && <Alert type="warning" showIcon title={info.error} />}
      {info.syncing && <small>正在同步，完成后请刷新查看。</small>}
    </>}
    <div className="wb-row">
      {active && linked && survey && <Button disabled={working || changed} onClick={() => submit('sync')}>立即同步</Button>}
      {historical && ['queued', 'unknown'].includes(info.status) && transition('start', '开始后按同步设置更新数据。')}
      {active && transition('pause', '暂停期间不再自动同步，已有数据会保留。')}
      {info.status === 'paused' && transition('resume', '恢复为进行中，沿用之前的同步设置。')}
      {historical && (active || info.status === 'unknown') && transition('finish', linked
        ? '将最后同步一次，成功后停止每日更新。' : '保留已有资料，后续可重新开启。')}
      {done && transition('reopen', '恢复为进行中，沿用之前的同步设置。')}
    </div>
    {!!info.events.length && <details>
      <summary>操作记录</summary>
      {info.events.map((item, index) => <div className="study-log" key={index}>
        <span>{timeLabel(item.recorded_at)}　{eventNames[item.event]}　{item.note}</span>
        <small>{item.actor === 'scheduler' ? '系统定时任务' : item.actor}</small>
      </div>)}
    </details>}
  </div>;
}

export function HistoricalStudy({ source, close, reload }: {
  source: Source; close: () => void; reload: () => Promise<unknown>;
}) {
  const [info, setInfo] = useState<Management>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const { message } = App.useApp();
  const path = '/studies/' + encodeURIComponent(source.id);
  useEffect(() => {
    let alive = true;
    api<Management>(path).then(value => { if (alive) setInfo(value); })
      .catch(e => { if (alive) setError(errorText(e)); });
    return () => { alive = false; };
  }, [path]);
  const submit: Submit = async (event, changes) => {
    if (busy || !info) return;
    setBusy(true); setError('');
    try {
      const next = await api<Management>(path, { method: 'POST',
        body: JSON.stringify({ event, revision: info.revision, ...changes }) });
      setInfo(next);
      await reload();
      void message.success(event === 'sync' ? '同步完成' : '调研已更新');
    } catch (e) {
      setError(errorText(e));
      await reload();
    } finally { setBusy(false); }
  };
  return <Drawer open title="调研详情" size="min(600px,100vw)" onClose={close}>
    <div className="wb wb-stack">
      <div className="wb-row">
        {info && <Tag color={info.status === 'done' ? 'green' : 'blue'}>{statusNames[info.status]}</Tag>}
        {ownerLabel(source.departments)} · {source.kind === '调研' ? '问卷' : '深访'}
      </div>
      <h2>{source.title}</h2>
      <div className="wb-row">
        {source.submissions?.count != null && <span>累计回收 {source.submissions.count} 条</span>}
        {source.local_url ? <a href={safeHref(source.local_url)} rel="noopener noreferrer" target="_blank">查看存档原文 ↗</a>
          : <small>暂无存档正文</small>}
        {source.summary_state === 'ready' && source.local_url &&
          <a href={safeHref(source.local_url + '&summary=1')} target="_blank" rel="noopener noreferrer">查看 AI 摘要 ↗</a>}
      </div>
      {error && <Alert type="error" title={error} showIcon />}
      {info ? <StudyControls key={info.revision} info={info} survey={source.kind === '调研'}
        historical submit={submit} disabled={busy} /> : !error && <Spin />}
      {busy && <Spin tip="正在更新调研"><div style={{ height: 60 }} /></Spin>}
    </div>
  </Drawer>;
}
