import { useMemo, useState } from 'react';
import { Alert, App, Button, Checkbox, Input, Modal, Select } from 'antd';
import { ArrowDownOutlined, ArrowUpOutlined, CloseOutlined, LockOutlined, SearchOutlined } from '@ant-design/icons';
import { config, errorText } from './api';
import { TagEditor } from './TagManager';
import { indexTags, searchTags, shortNames } from './tagSearch';

export type DirectoryField = {
  code: string;
  label: string;
  section_name: string;
  is_private: boolean;
  is_builtin: boolean;
  options: string[];
  aliases: string[];
  description: string;
};
export type Column = { code: string; label: string };
const defaults = ['M', 'N', 'O', 'G', 'H'];
const storageKey = 'research:directory-columns:v1:' + config.access.user_id;

function readColumns(): string[] {
  try {
    const value = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (Array.isArray(value) && value.every(k => typeof k === 'string')) return Array.from(new Set<string>(value));
  } catch { /* Use the original layout when browser storage is unavailable. */ }
  return defaults;
}

export function useColumns(tags: DirectoryField[]) {
  const { message } = App.useApp();
  const [preferred, setPreferred] = useState(readColumns);
  const choices = tags.filter(t => t.code !== 'B').map(t => ({
    ...t, label: shortNames[t.code] || t.label, original: t.label,
  }));
  // Keep the existing locked ethnicity placeholder on the default layout.
  if (!choices.some(t => t.code === 'N')) {
    choices.push({ code: 'N', label: '种族', original: '族裔', section_name: '基础信息',
      is_private: true, is_builtin: true, options: [], aliases: [], description: '' });
  }
  const byCode = new Map(choices.map(t => [t.code, t]));
  const columns = preferred.flatMap(code => byCode.get(code) || []);
  function saveColumns(codes: string[]) {
    setPreferred(codes);
    try {
      localStorage.setItem(storageKey, JSON.stringify(codes));
    } catch {
      void message.warning('浏览器禁止保存偏好，本次设置仅在当前工作台生效。');
    }
  }
  return { choices, columns, saveColumns };
}

export function ColumnSettings({ layout, close }: { layout: ReturnType<typeof useColumns>; close: () => void }) {
  const [picked, setPicked] = useState(layout.columns.map(t => t.code));
  const [search, setSearch] = useState('');
  const names = new Map(layout.choices.map(t => [t.code, t.label]));
  const groups = new Map<string, typeof layout.choices>();
  for (const t of layout.choices) {
    if (!(t.label + t.original + t.section_name).toLowerCase().includes(search.trim().toLowerCase())) continue;
    if (!groups.has(t.section_name)) groups.set(t.section_name, []);
    groups.get(t.section_name)!.push(t);
  }
  function remove(code: string) {
    setPicked(picked.filter(k => k !== code));
  }
  function move(i: number, step: number) {
    const next = [...picked];
    [next[i], next[i + step]] = [next[i + step], next[i]];
    setPicked(next);
  }
  return (
    <Modal open title="列设置" width={780} onCancel={close} centered
      footer={<div className="ud-column-footer">
        <Button type="link" onClick={() => { setPicked(defaults); setSearch(''); }}>恢复默认</Button>
        <Button onClick={close}>取消</Button>
        <Button type="primary" onClick={() => { layout.saveColumns(picked); close(); }}>保存为默认</Button>
      </div>}>
      <p className="ud-help">仅对当前浏览器中的本人账号生效。用户档案和头像固定在首列。</p>
      <div className="ud-columns">
        <section>
          <Input prefix={<SearchOutlined />} placeholder="搜索字段或标签" allowClear value={search}
            onChange={e => setSearch(e.target.value)} />
          <div className="ud-column-list">
            {!groups.size && <p className="ud-help">没有匹配的字段</p>}
            {Array.from(groups, ([name, items]) => (
              <div key={name}>
                <h4>{name}</h4>
                {items.map(t => (
                  <Checkbox key={t.code} checked={picked.includes(t.code)}
                    onChange={e => e.target.checked ? setPicked([...picked, t.code]) : remove(t.code)}>
                    {t.label} {t.is_private && <LockOutlined title="保密字段" />}
                  </Checkbox>
                ))}
              </div>
            ))}
          </div>
        </section>
        <section>
          <h4>展示顺序 · {picked.length + 1} 列</h4>
          <div className="ud-column-list">
            <div className="ud-column-fixed"><LockOutlined /> 用户档案</div>
            {picked.map((code, i) => {
              const name = names.get(code);
              return <div className="ud-picked" key={code}>
                <span title={name}>{name}</span>
                <Button size="small" type="text" aria-label={'上移' + name} icon={<ArrowUpOutlined />}
                  disabled={!i} onClick={() => move(i, -1)} />
                <Button size="small" type="text" aria-label={'下移' + name} icon={<ArrowDownOutlined />}
                  disabled={i === picked.length - 1} onClick={() => move(i, 1)} />
                <Button size="small" type="text" aria-label={'移除' + name} icon={<CloseOutlined />}
                  onClick={() => remove(code)} />
              </div>;
            })}
          </div>
        </section>
      </div>
    </Modal>
  );
}

export function AssignTag({ tags, fields, close, refresh, save }: {
  tags: DirectoryField[];
  fields: Record<string, string>;
  close: () => void;
  refresh: () => Promise<void>;
  save: (code: string, value: string) => Promise<void>;
}) {
  const [code, setCode] = useState<string>();
  const [value, setValue] = useState('');
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState('');
  const choices = useMemo(() => indexTags(tags.filter(t => !t.is_builtin && !t.is_private)), [tags]);
  const field = choices.find(t => t.tag.code === code)?.tag;
  const choose = (key: string) => { setSearch(''); setCode(key); setValue(fields[key] || ''); setError(''); };
  async function submit() {
    if (!field || busy || !value.trim()) return;
    setBusy(true);
    try {
      await save(field.code, value.trim());
      close();
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }
  return (
    <Modal open title="添加标签" okText="保存标签" cancelText="取消" onCancel={() => !busy && close()}
      onOk={() => void submit()} confirmLoading={busy}
      okButtonProps={{ disabled: !field || !value.trim() || value.trim() === fields[field.code] }}>
      <div className="ud-tag-form">
        <div className="ud-tag-choice">
          <Select value={code} placeholder="选择自定义标签" aria-label="选择自定义标签"
            showSearch={{ filterOption: false, searchValue: search, onSearch: setSearch }}
            onChange={choose}
            options={searchTags(choices, search).map(({ tag }) => ({ label: tag.label, value: tag.code }))}
            notFoundContent="暂无匹配标签，可在右侧新增" />
          <Button onClick={() => setCreating(true)}>新增标签</Button>
        </div>
        {field && (field.options.length ? (
          <Select aria-label="标签值" placeholder="选择标签值" value={value || undefined} onChange={setValue}
            options={field.options.map(v => ({ value: v, label: v }))} />
        ) : (
          <Input aria-label="标签值" placeholder="输入标签值" maxLength={2000}
            value={value} onChange={e => setValue(e.target.value)} />
        ))}
        {field && fields[field.code] && <p className="ud-help">保存后会更新原标签值，历史记录将保留。</p>}
        {error && <Alert type="error" showIcon title={error} />}
      </div>
      {creating && <TagEditor tags={tags} close={() => setCreating(false)}
        reuse={key => { setCreating(false); choose(key); }}
        saved={async key => { await refresh(); choose(key); }} />}
    </Modal>
  );
}
