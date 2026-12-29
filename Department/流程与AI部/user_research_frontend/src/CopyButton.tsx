import { CopyOutlined } from '@ant-design/icons';
import { App, Button } from 'antd';
import copy from 'antd/es/_util/copy';

export function CopyButton({ label, getText }: { label: '复制问题' | '复制回答'; getText: () => string }) {
  const { message } = App.useApp();
  async function copyText() {
    const text = getText();
    if (text && await copy(text)) {
      void message.success({ key: 'research-copy', content: label === '复制问题' ? '问题已复制' : '回答已复制', duration: 1.5 });
    } else {
      void message.warning({ key: 'research-copy', content: '复制失败，请选中文字手动复制。' });
    }
  }
  return <Button type="text" size="small" icon={<CopyOutlined />} aria-label={label} onClick={copyText}>{label}</Button>;
}
