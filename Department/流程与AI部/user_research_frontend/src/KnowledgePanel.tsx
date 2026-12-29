import { useEffect, useState } from 'react';
import { Alert, Button, Checkbox, Drawer, Empty, Form, Input, Modal, Popconfirm, Segmented, Select, Space, Spin, Tag, Typography, type UploadFile } from 'antd';
import { Attachments } from '@ant-design/x';
import { CloudSyncOutlined, FileTextOutlined, LinkOutlined, PlusOutlined, SearchOutlined, UploadOutlined } from '@ant-design/icons';
import { api, config, ownerLabel, ownerOptions, type ResearchDepartment, errorText, safeHref, timeLabel, type Library, type Scope } from './api';
import { matchesTopics, TopicFilters, TopicTags, type TopicSelection } from './Topics';

export function ImportModal({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved: () => Promise<unknown> }) {
  const [form] = Form.useForm();
  const mode = Form.useWatch('mode', form) || 'feishu';
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [departments, setDepartments] = useState<ResearchDepartment[]>([]);
  useEffect(() => {
    if (!open) return;
    setDepartments([]); setError('');
    api<{ departments: ResearchDepartment[] }>('/access/departments')
      .then(result => setDepartments(result.departments)).catch(e => setError(errorText(e)));
  }, [open]);
  async function submit(values: Record<string, string>) {
    setError('');
    if (mode === 'file' && !files[0]?.originFileObj) { setError('请选择要导入的文件。'); return; }
    setSaving(true);
    try {
      let body: string | FormData;
      if (mode === 'file') {
        body = new FormData();
        for (const name of ['title', 'url', 'kind', 'mode', 'department']) body.append(name, values[name]);
        body.append('file', files[0].originFileObj!);
      } else body = JSON.stringify(values);
      await api('/import', { method: 'POST', body });
      form.resetFields(); setFiles([]); onClose(); await onSaved();
    } catch (caught) { setError(errorText(caught)); }
    finally { setSaving(false); }
  }
  return <Modal title="添加研究资料" open={open} onCancel={() => !saving && onClose()} footer={null} maskClosable={!saving} closable={!saving} keyboard={!saving} width={560}>
    <p className="dialog-intro">把问卷结果与访谈纪要加入共享资料库，供有用研权限的同事检索。</p>
    <Form form={form} layout="vertical" initialValues={{ kind: '调研', mode: 'feishu', department: '' }} onFinish={submit} disabled={saving}>
      <Form.Item name="title" label="资料名称" rules={[{ required: true, whitespace: true, message: '请输入资料名称' }]}><Input maxLength={250} placeholder="例如：弯弧梗用户深访 · 12 月" /></Form.Item>
      <div className="form-columns">
        <Form.Item name="kind" label="资料类型"><Select options={[{ value: '调研', label: '问卷调研' }, { value: '深访', label: '用户深访' }, { value: '搜集', label: '其他研究' }]} /></Form.Item>
        <Form.Item name="mode" label="添加方式"><Select options={[{ value: 'feishu', label: '读取飞书链接' }, { value: 'text', label: '粘贴正文' }, { value: 'file', label: '上传文件' }]} /></Form.Item>
      </div>
      <Form.Item name="department" label="提报部门" extra="归属不明确时请选择待确认。关联资料沿用更严格的可见范围。">
        <Select showSearch={{optionFilterProp: 'keywords'}} options={ownerOptions(departments)} />
      </Form.Item>
      <Form.Item name="url" label="原文链接" rules={[{ required: true, message: '请填写原文链接' }, { pattern: /^https:\/\//, message: '请填写完整的 HTTPS 链接' }]} extra="保留资料出处，导入成功后可直接查看本地全文。"><Input placeholder="https://…" prefix={<LinkOutlined />} /></Form.Item>
      {mode === 'text' && <Form.Item name="content" label="资料正文" rules={[{ required: true, whitespace: true, message: '请粘贴资料正文' }]}><Input.TextArea rows={6} maxLength={3000000} placeholder="粘贴实际问卷回答、研究总结或访谈内容" /></Form.Item>}
      {mode === 'file' && <Form.Item label="选择文件" required extra="最大 12 MB。支持 TXT、Markdown、CSV、DOCX、XLSX 和文字版 PDF。">
        <Attachments items={files} maxCount={1} disabled={saving} accept=".txt,.md,.csv,.docx,.xlsx,.pdf" overflow="wrap"
          beforeUpload={file => {
            if (file.size > 12 * 1024 * 1024) { setError('文件不能超过 12 MB。'); return false; }
            if (!/\.(txt|md|csv|docx|xlsx|pdf)$/i.test(file.name)) { setError('请选择支持的文字文件。'); return false; }
            setFiles([{ uid: file.uid, name: file.name, size: file.size, originFileObj: file }]); setError(''); return false;
          }} onRemove={() => { setFiles([]); return true; }}
          placeholder={{ icon: <UploadOutlined />, title: '点击选择研究文件', description: '问卷、访谈或研究总结' }} />
      </Form.Item>}
      {error && <Alert type="error" showIcon title={error} className="form-error" />}
      <div className="modal-actions"><Button disabled={saving} onClick={onClose}>取消</Button><Button type="primary" htmlType="submit" loading={saving}>导入资料</Button></div>
    </Form>
  </Modal>;
}

function SyncStatus({ job }: { job: Library['job'] }) {
  const stats = job?.stats;
  if (job?.state === 'failed') return <div className="pending-label">{job.message}</div>;
  if (!job || !stats) return <span className="submission-sync-note">{job?.state === 'running'
    ? job.message : '先刷新未结束问卷的回收量，正文和图片在后台同步。'}</span>;
  const counting = stats.phase === 'counts';
  const running = job.state === 'running';
  const current = counting ? job.progress : stats.content_done;
  const total = counting ? job.total : stats.content_total;
  return <div className="sync-summary">
    <div className="sync-row">
      <strong>{running ? '问卷回收量' : '上次同步'} · {job.total ? `${stats.refreshed}/${job.total} 份已更新` : '无待更新问卷'}</strong>
      <span>已结束 {stats.closed} 份，不计入回收量同步</span>
    </div>
    {running && <>
      <div className="sync-row"><span>{counting ? '正在核对问卷数量' : '后台同步正文和图片'}
        {stats.images && ` · 本表图片 ${stats.images.done}/${stats.images.total}`}</span><span>{current}/{total}</span></div>
      {total > 0 && <progress value={current} max={total} aria-label={counting ? '数量同步进度' : '图文同步进度'} />}
      <span>关闭面板不影响同步，分析仍可使用已存档的正文。</span>
    </>}
    {!counting && stats.refreshed < job.total && <div className="pending-label">{job.total - stats.refreshed} 份未能快速读取，请以资料卡片的数量和时间为准。</div>}
  </div>;
}

export function KnowledgePanel({ open, onClose, library, loading, scope, setScope, locked, reload, onImport, onNotice }: {
  open: boolean; onClose: () => void; library: Library; loading: boolean; scope: Scope; setScope: (scope: Scope) => void;
  locked: boolean; reload: () => Promise<unknown>; onImport: () => void; onNotice: (text: string) => void;
}) {
  const [search, setSearch] = useState('');
  const [topics, setTopics] = useState<TopicSelection>({});
  const topicControls = {
    selection: topics,
    onChange: (topic: string, subtopic: string) => setTopics({ topic, subtopic }),
  };
  const [syncStarting, setSyncStarting] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const ready = library.sources.filter(source => source.status === 'ready').length;
  const summaries = library.sources.filter(source => source.status === 'ready' && source.summary_state === 'ready').length;
  useEffect(() => {
    if (!open || summaries === ready || library.job?.state === 'running') return;
    const timer = setInterval(() => void reload(), 12000);
    return () => clearInterval(timer);
  }, [open, summaries, ready, reload, library.job?.state]);
  const rows = library.sources.filter(source => (!scope.kind || source.kind === scope.kind) &&
    matchesTopics(source, topics) && [source.title, source.topic, source.subtopic].join(' ').toLowerCase().includes(search.toLowerCase()));
  async function sync() {
    setSyncStarting(true);
    try { await api('/sync', { method: 'POST', body: '{}' }); await reload(); }
    catch (error) { onNotice(errorText(error)); }
    finally { setSyncStarting(false); }
  }
  async function remove(id: string) {
    setRemoving(id);
    try {
      await api(`/sources/${encodeURIComponent(id)}`, { method: 'DELETE' });
      setScope({ ...scope, source_ids: scope.source_ids.filter(key => key !== id) }); await reload();
    } catch (error) { onNotice(errorText(error)); }
    finally { setRemoving(null); }
  }
  return <Drawer title={<Space><FileTextOutlined />研究资料<Tag color="blue">{ready} 份可分析</Tag></Space>} open={open} onClose={onClose} size={440} className="knowledge-drawer">
    <p className="drawer-intro">选用过往的研究，回答今天的问题。勾选资料可限定本次分析范围。</p>
    {library.access && <p className="access-scope">{library.access.label} · {library.access.department_names.join('、') || library.access.reason}</p>}
    {config.canManage && <div className="library-actions"><Button icon={<CloudSyncOutlined />} loading={syncStarting || library.job?.state === 'running'} onClick={() => void sync()}>{library.job?.state === 'running' && library.job.stats?.phase === 'content' ? '图文同步中' : '同步飞书'}</Button><Button type="primary" icon={<PlusOutlined />} onClick={onImport}>添加资料</Button></div>}
    <div className="library-status" role="status">
      {library.sources.length} 份资料 · {ready} 份已保存正文 · {summaries} 份已有 AI 摘要
      {config.canManage && <SyncStatus job={library.job} />}
    </div>
    <Input allowClear value={search} onChange={event => setSearch(event.target.value)} prefix={<SearchOutlined />} placeholder="搜索主题或资料名称" aria-label="搜索资料" />
    <Segmented block className="kind-filter" value={scope.kind} disabled={locked} onChange={value => setScope({ kind: String(value), source_ids: [] })}
      options={[{ label: '全部', value: '' }, { label: '问卷', value: '调研' }, { label: '深访', value: '深访' }, { label: '其他', value: '搜集' }]} />
    <div className="library-topic-filters"><TopicFilters sources={library.sources} {...topicControls} /></div>
    <div className="scope-summary"><span>{scope.source_ids.length ? `已选择 ${scope.source_ids.length} 份资料` : '分析全部可用资料'}</span>{!!scope.source_ids.length && <Button type="link" size="small" disabled={locked} onClick={() => setScope({ ...scope, source_ids: [] })}>清除选择</Button>}</div>
    <Spin spinning={loading}><div className="source-list">
      {!rows.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={search || topics.topic || topics.subtopic ? '没有匹配的资料' : '暂时没有研究资料'} />}
      {rows.map(source => <article className="source-card" key={source.id} data-source-id={source.id}>
        <Checkbox aria-label={`选择资料：${source.title}`} disabled={locked || source.status !== 'ready'} checked={scope.source_ids.includes(source.id)}
          onChange={event => setScope({ ...scope, source_ids: event.target.checked ? [...scope.source_ids, source.id] : scope.source_ids.filter(id => id !== source.id) })} />
        <div className="source-content">
          <a href={safeHref(source.local_url || source.url)} target="_blank" rel="noopener noreferrer" className="source-title">{source.title}</a>
          <TopicTags source={source} {...topicControls} />
          <div className="source-meta"><Tag bordered={false}>{source.kind === '调研' ? '问卷' : source.kind}</Tag><span className={source.status === 'ready' ? 'saved-label' : 'pending-label'}>{source.status === 'ready' ? '已存档' : source.status === 'pending' ? '正文待同步' : '待补充 / 授权'}</span>{source.stage && <span>{source.stage}</span>}</div>
          <Tag className="source-project-group">{ownerLabel(source.departments)}</Tag>
          {source.submissions && <div className="source-submissions">
            <div className="submission-heading">{source.submissions.count !== null ? <><span>已提交问卷</span><strong>{source.submissions.count.toLocaleString('zh-CN')}<small> 条</small></strong></> : <span>{source.submissions.tables.length ? '问卷结果表记录' : '已提交数量待补充'}</span>}</div>
            {source.submissions.tables.map(table => <div className="submission-table" key={table.name}>{table.name}{source.submissions!.tables.length > 1 && `：${table.records.toLocaleString('zh-CN')} 条`}</div>)}
            <p className="submission-method">{source.submissions.note}</p>
            {source.submissions.as_of && <div className="submission-time">数量同步于 {timeLabel(source.submissions.as_of)}{source.submissions.stale && <span> · 本次未更新，保留上次数量</span>}</div>}
            {source.submissions.live && source.status === 'ready' && <div className="submission-time">正文同步于 {timeLabel(source.updated_at)}</div>}
          </div>}
          {source.detail && <p className="source-detail">{source.detail}</p>}
          <div className="source-actions"><a href={safeHref(source.url)} target="_blank" rel="noopener noreferrer">来源页面 ↗</a>
            {source.status === 'ready' && source.summary_state && (source.summary_state === 'ready' && source.local_url ?
              <a href={safeHref(source.local_url + '&summary=1')} target="_blank" rel="noopener noreferrer">查看 AI 摘要 ↗</a> :
              <span className="pending-label">{source.summary_state === 'running' ? '正在精读' :
                source.summary_state === 'failed' ? '摘要待重试' : '摘要排队中'}</span>)}
            {config.canManage && source.origin === 'manual' && <Popconfirm title="移除这份本地资料？" description="会同时删除本地全文版本，已保存的回答摘录仍保留。" onConfirm={() => remove(source.id)} okText="移除" cancelText="取消"><Button type="text" size="small" danger loading={removing === source.id} disabled={locked}>移除</Button></Popconfirm>}
          </div>
        </div>
      </article>)}
    </div></Spin>
    <Typography.Text type="secondary" className="library-note">已保存原文可直接查看，无需飞书文档权限。</Typography.Text>
  </Drawer>;
}
