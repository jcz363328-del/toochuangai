import { useState } from 'react';
import { Alert, Button, Checkbox, Modal, Upload } from 'antd';
import { CloudUploadOutlined, DownloadOutlined, FileExcelOutlined } from '@ant-design/icons';
import { api, errorText } from './api';

type Plan = {
  total: number;
  mapped: number;
  ignored: string[];
  counts: { created?: number; skipped?: number; conflict?: number };
  reasons: Record<string, number[]>;
  digest: string;
  saved: boolean;
};

function downloadIssues(reasons: Plan['reasons']) {
  const lines = Object.entries(reasons)
    .flatMap(([reason, rows]) => rows.map((row) => ({ row, reason })))
    .sort((a, b) => a.row - b.row)
    .map(({ row, reason }) => row + ',"' + reason.replaceAll('"', '""') + '"');
  const url = URL.createObjectURL(
    new Blob(['\ufeff原文件行号,待核对原因\r\n', lines.join('\r\n')], { type: 'text/csv;charset=utf-8' }),
  );
  const link = document.createElement('a');
  link.href = url;
  link.download = '用户信息待核对.csv';
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function UserImport({ close, refresh }: { close: () => void; refresh: () => Promise<void> }) {
  const [file, setFile] = useState<File>();
  const [plan, setPlan] = useState<Plan>();
  const [skip, setSkip] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const { created = 0, skipped = 0, conflict = 0 } = plan?.counts ?? {};
  const done = plan && (plan.saved || !created);
  const needsAck = !done && !!plan?.ignored.length && !skip;

  function select(next: File) {
    setPlan(undefined);
    setSkip(false);
    const problem = !/\.(xlsx|csv)$/i.test(next.name)
      ? '请选择 XLSX 文件或 UTF-8 编码的 CSV 文件'
      : !next.size || next.size > 12 * 1024 * 1024
        ? '文件为空或超过 12 MB，请检查后重新选择'
        : '';
    setError(problem);
    setFile(problem ? undefined : next);
    return Upload.LIST_IGNORE;
  }

  async function submit() {
    if (busy || !file || needsAck) return;
    if (done) return close();
    setBusy(true);
    setError('');
    try {
      const body = new FormData();
      body.set('file', file);
      if (plan) body.set('confirm', plan.digest);
      if (skip) body.set('ignore_unmapped', '1');
      const result = await api<Plan>('/workbench/import-users', { method: 'POST', body });
      setPlan(result);
      if (result.saved) {
        try {
          await refresh();
        } catch {
          setError('已导入，但列表刷新失败。请关闭窗口并刷新页面，无需重复上传。');
        }
      }
    } catch (e) {
      setError(errorText(e));
      setPlan(undefined);
      setSkip(false);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      width={600}
      title="上传用户信息"
      onCancel={() => !busy && close()}
      closable={!busy}
      keyboard={!busy}
      confirmLoading={busy}
      onOk={submit}
      okButtonProps={{ disabled: !file || needsAck }}
      okText={done ? '完成' : plan ? '确认导入 ' + created + ' 条' : '预览并查重'}
      cancelText="取消"
      cancelButtonProps={{ disabled: busy, hidden: !!done }}
    >
      <div className="ud-import">
        {!plan?.saved && (
          <>
            <div className="ud-import-line">
              <strong>选择用户信息表</strong>
              <Button type="link" icon={<DownloadOutlined />} href="/api/ai/user-research/workbench/user-template">
                下载 Excel 模板
              </Button>
            </div>
            <Upload.Dragger
              accept=".xlsx,.csv"
              showUploadList={false}
              disabled={busy}
              beforeUpload={select}
              maxCount={1}
            >
              {file ? <FileExcelOutlined /> : <CloudUploadOutlined />}
              <strong>{file?.name || '点击选择文件，或拖到这里'}</strong>
              <small>
                {file ? '点击更换文件' : 'XLSX 或 UTF-8 CSV · 最多 12 MB、10,000 条 · 仅读取第一张表'}
              </small>
            </Upload.Dragger>
            {!plan && (
              <p>每行一位用户。用户记录ID、Instagram、TikTok、WhatsApp 或邮箱至少填一项。先查重再确认，已有档案不会被覆盖。</p>
            )}
          </>
        )}
        {error && <Alert type="error" showIcon title={error} />}
        {plan && (
          <>
            <div className="ud-import-line">
              <strong>{plan.saved ? '导入完成' : '预览结果'}</strong>
              <span>共 {plan.total} 条 · 识别 {plan.mapped} 列</span>
            </div>
            <div className="ud-import-summary" role="status">
              <div>{plan.saved ? '已新增' : '可新增'}<b>{created}</b></div>
              <div>已存在<b>{skipped}</b></div>
              <div>待核对<b>{conflict}</b></div>
            </div>
            {!!plan.ignored.length && (
              <div className="ud-import-notes">
                <details>
                  <summary>有 {plan.ignored.length} 列无法安全匹配，将跳过这些列</summary>
                  <p>{plan.ignored.join('、')}</p>
                </details>
                {!done && (
                  <Checkbox checked={skip} onChange={(e) => setSkip(e.target.checked)} disabled={busy}>
                    仅导入已识别的列
                  </Checkbox>
                )}
              </div>
            )}
            {!!conflict && (
              <div>
                <div className="ud-import-line">
                  <strong>待核对的行不会写入</strong>
                  <Button type="link" icon={<DownloadOutlined />} onClick={() => downloadIssues(plan.reasons)}>
                    下载核对清单
                  </Button>
                </div>
                <div className="ud-import-issues">
                  {Object.entries(plan.reasons).map(([reason, rows]) => (
                    <div key={reason}>
                      <span>{reason} · {rows.length} 条</span>
                      <small>原表第 {rows.slice(0, 12).join('、')}{rows.length > 12 ? ' 等' : ''} 行</small>
                    </div>
                  ))}
                </div>
              </div>
            )}
            <p>
              {plan.saved
                ? '已有档案保持不变。保密字段仅对有查看权限的账号可见。'
                : created
                  ? '尚未写入。确认后只新增通过校验的用户，不覆盖已有档案。'
                  : '没有可新增的用户，本次未写入数据。'}
            </p>
          </>
        )}
      </div>
    </Modal>
  );
}
