import { useMemo, useState } from 'react';
import { Alert, App, Button, Checkbox, Drawer, Empty, Input, Modal, Segmented, Tag } from 'antd';
import { LockOutlined, PlusOutlined, RightOutlined, SearchOutlined } from '@ant-design/icons';
import { api, errorText } from './api';
import type { DirectoryField } from './DirectorySettings';
import { checkTagName, indexTags, searchTags, tagKey } from './tagSearch';

type Saved = (code: string, show: boolean, label: string) => Promise<void>;
const lines = (v: string) => [...new Set(v.split('\n').map(s => s.trim()).filter(Boolean))];

function TagDetails({ tag }: { tag: DirectoryField }) {
  return (
    <div className="ud-tag-details">
      {tag.description && <p>{tag.description}</p>}
      <p><b>标签选项</b>{tag.options.length ? tag.options.join('、') : '未设置'}</p>
      <p><b>同义问法</b>{tag.aliases.length ? tag.aliases.join('、') : '未设置'}</p>
    </div>
  );
}

export function TagEditor({ tags, field, close, saved, reuse }: {
  tags: DirectoryField[];
  field?: DirectoryField;
  close: () => void;
  saved: Saved;
  reuse?: (code: string) => void;
}) {
  const [label, setLabel] = useState(field?.label || '');
  const [options, setOptions] = useState(field?.options.join('\n') || '');
  const [aliases, setAliases] = useState(field?.aliases.join('\n') || '');
  const offerColumn = !field && !reuse;
  const [show, setShow] = useState(offerColumn);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const { message } = App.useApp();
  const others = useMemo(() => indexTags(tags.filter(tag => tag.code !== field?.code)), [tags, field]);
  const { conflict, source, similar } = checkTagName(others, label, lines(aliases));
  const matches = conflict ? [conflict] : similar;
  const invalid = !tagKey(label) || !!conflict;

  async function submit() {
    if (busy || invalid) return;
    setBusy(true);
    setError('');
    try {
      const { code } = await api<{ code: string }>('/workbench/tag', {
        method: 'POST', body: JSON.stringify({
          code: field?.code, label: label.trim(), options: lines(options), aliases: lines(aliases),
        }),
      });
      close();
      try {
        await saved(code, show, label.trim());
        void message.success((field ? '已更新标签「' : '已新增标签「') + label.trim() + '」');
      } catch {
        void message.warning('标签已保存，请刷新工作台查看。');
      }
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }
  return (
    <Modal open title={field ? '编辑标签' : '新增标签'} onCancel={() => !busy && close()} onOk={() => void submit()}
      confirmLoading={busy} okText={field ? '保存修改' : '创建标签'} cancelText="取消" okButtonProps={{ disabled: invalid }}>
      <div className="ud-tag-form" onChange={() => setError('')}>
        <p className="ud-help">
          {field?.is_builtin ? '内置标签名称固定，可维护选项和同义问法。' : '标签由团队共享，请勿填写个人联系方式。'}
          {field && '修改选项不会覆盖历史值。'}
        </p>
        <label>标签名称<Input value={label} maxLength={128} placeholder="例如，试用意愿"
          readOnly={field?.is_builtin} onChange={e => setLabel(e.target.value)} /></label>
        {!!label.trim() && !tagKey(label) && <Alert type="warning" title="标签名称需要包含文字或数字" />}
        {!!matches.length && (
          <Alert showIcon type={conflict ? 'warning' : 'info'} className="ud-tag-matches"
            title={conflict ? source + '与现有标签或同义问法重复' : '发现相似标签，请确认是否可以复用'}
            description={matches.map(tag => (
              <details key={tag.code}>
                <summary>{tag.label} · {tag.section_name}</summary>
                <TagDetails tag={tag} />
                {reuse && !tag.is_builtin && !tag.is_private &&
                  <Button size="small" onClick={() => reuse(tag.code)}>使用已有标签</Button>}
              </details>
            ))} />
        )}
        <label>标签选项（选填）<Input.TextArea value={options} rows={3} onChange={e => setOptions(e.target.value)}
          placeholder="每行一个选项，留空可自由填写" /></label>
        <label>同义问法（选填）<Input.TextArea value={aliases} rows={2} onChange={e => setAliases(e.target.value)}
          placeholder="每行一条，导入问卷时用于匹配" /></label>
        {offerColumn && <Checkbox checked={show} onChange={e => setShow(e.target.checked)}>同时设为默认展示列</Checkbox>}
        {error && <Alert type="error" showIcon title={error} />}
      </div>
    </Modal>
  );
}

export function TagManager({ tags, canAdd, canEdit, close, saved }: {
  tags: DirectoryField[];
  canAdd: boolean;
  canEdit: boolean;
  close: () => void;
  saved: Saved;
}) {
  const [query, setQuery] = useState('');
  const [group, setGroup] = useState('全部');
  const [expanded, setExpanded] = useState('');
  const [editing, setEditing] = useState<DirectoryField | 'new'>();
  const index = useMemo(() => indexTags(tags), [tags]);
  const results = useMemo(() => searchTags(index, query), [index, query]);
  const items = results.filter(({ tag }) => group === '全部' || tag.is_builtin === (group === '内置'));
  const custom = results.filter(({ tag }) => !tag.is_builtin).length;
  return (
    <Drawer open title="标签管理" placement="right" size="min(600px,100vw)" onClose={close}
      rootClassName="ud-tag-manager"
      extra={canAdd && <Button type="primary" aria-label="新增标签" icon={<PlusOutlined />}
        onClick={() => setEditing('new')}>新增标签</Button>}>
      <Input allowClear prefix={<SearchOutlined />} aria-label="搜索标签" placeholder="搜索标签名称、分组、同义问法或选项"
        value={query} onChange={e => setQuery(e.target.value)} />
      <Segmented block value={group} onChange={setGroup} options={[
        { label: '全部 ' + results.length, value: '全部' },
        { label: '自定义 ' + custom, value: '自定义' },
        { label: '内置 ' + (results.length - custom), value: '内置' },
      ]} />
      <div className="ud-tag-list" key={query + ':' + group}>
        {items.map(({ tag, hint }) => {
          const open = expanded === tag.code;
          return (
            <section key={tag.code} className="ud-tag-item">
              <div className="ud-tag-line">
                <button type="button" aria-expanded={open} aria-label={tag.label}
                  onClick={() => setExpanded(open ? '' : tag.code)}>
                  <RightOutlined rotate={open ? 90 : 0} />
                  <span>
                    <strong>{tag.label}</strong>
                    {tag.is_private && <Tag color="orange" icon={<LockOutlined />}>保密</Tag>}
                    <small>{tag.section_name}{tag.is_builtin && ' · 内置'}</small>
                    {hint && <small className="ud-tag-hint">{hint}</small>}
                  </span>
                </button>
                {canEdit && !tag.is_private && <Button type="link" aria-label={'编辑' + tag.label}
                  onClick={() => setEditing(tag)}>编辑</Button>}
              </div>
              {open && <TagDetails tag={tag} />}
            </section>
          );
        })}
        {!items.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的标签">
          <Button onClick={() => { setGroup('全部'); setQuery(''); }}>查看全部标签</Button>
        </Empty>}
      </div>
      <p className="ud-help">新问卷按标签名称、同义问法和选项匹配。遇到冲突或未知回答时进入待复核，修改选项不会覆盖历史值。</p>
      {editing && (editing === 'new' ? canAdd : canEdit && !editing.is_private) &&
        <TagEditor tags={tags} field={editing === 'new' ? undefined : editing} close={() => setEditing(undefined)}
          saved={async (code, show, label) => {
            await saved(code, show, label);
            setGroup('全部');
            setQuery(label);
            setExpanded(code);
          }} />}
    </Drawer>
  );
}
