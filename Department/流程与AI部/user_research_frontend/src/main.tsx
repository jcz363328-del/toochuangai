import { Component, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { App, ConfigProvider } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { XProvider } from '@ant-design/x';
import xZhCN from '@ant-design/x/locale/zh_CN';
import ResearchApp from './App';
import './styles.css';

class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (this.state.failed) return <div className="startup-error"><h2>页面加载遇到问题</h2><p>已保存的历史会话不受影响，请刷新后重试。</p><button onClick={() => location.reload()}>重新加载</button></div>;
    return this.props.children;
  }
}
createRoot(document.getElementById('research-root')!).render(
  <ErrorBoundary><ConfigProvider locale={zhCN} theme={{ token: {
    colorPrimary: '#3569ed', colorLink: '#245bdb', colorLinkHover: '#1743b5', colorText: '#202735',
    colorTextSecondary: '#7c8698', colorBorder: '#e2e7ef', borderRadius: 10,
    fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
  } }}><XProvider locale={{ ...zhCN, ...xZhCN }}><App><ResearchApp /></App></XProvider></ConfigProvider></ErrorBoundary>,
);
