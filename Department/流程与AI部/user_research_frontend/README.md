# 用研智能体前端

React + TypeScript + Ant Design X 2.10.0，入口仍为 Flask 的 `/ai/user-research`。

使用官方 `Conversations`、`Welcome`、`Prompts`、`Bubble`、`Sender`、`Sources` 和 `Attachments`。历史会话与分析仍由原有 Flask/SQLite 接口保存；每个问题独立分析。蓝色引用和悬浮信息均来自后端实际返回的证据，直接打开对应版本的本地全文。

回答中的「数据支撑」使用后端核对的完整题目统计，展示有效回答、未回答和全表记录数，以及各选项计数、占比和比例条；可展开所有选项并查看对应版本原文。小样本、多选分母和记录数不等于去重人数均明确提示。没有完整统计时只作定性参考，旧历史兼容缺少统计的回答。

研究资料卡片显示问卷提交数量、结果表名称及同步时间，随「同步飞书」更新。数量按结果表记录统计，未知时显示待补充，多表分别展示，更新失败注明保留上次数量；不把评论表、中奖表计入问卷提交量。

研究资料按 LKK / TK / 普通组展示当前可见范围。LKK 资料管理员点击右上角独立的「权限控制台」按钮（手机为盾牌图标）管理人员、部门、资料分组，预览指定账号权限并查看变更记录。控制台按需加载，所有数据过滤和授权判断均由后端执行；浏览器检查权限修订及管理资格并刷新旧页面。三个点保留目录和导出操作，无可用选项时隐藏。符合系统本机安全条件的本地管理员临时拥有完整研究管理权限，人员预览不继承该特权。

## 构建

需要 Node.js 22.12+。在本目录执行：

```powershell
npm ci
npm run build
```

构建前运行 TypeScript 检查，输出到仓库根目录的 `static/user-research/`。Flask 从 `.vite/manifest.json` 获取带内容哈希的入口和样式，浏览器按需加载资料管理与上传组件；无需外部 CDN 或独立前端服务。

源码、依赖锁文件、manifest 和当前构建产物均随 Git 发布，常规 Python 服务器更新不需要安装 Node；修改前端代码后须重新构建并一起提交。构建不会清空输出目录，避免影响正在打开的旧页面。发布时可仅包含 manifest 引用的最新文件，运行中的服务器应保留上一版本资源到旧页面退出。

## 验证

从仓库根目录执行（Python 环境需已有 Flask、Playwright 等项目依赖，Chrome 已安装）：

```powershell
$env:TC_BACKGROUND_JOBS='0'
.venv/Scripts/python.exe Department/流程与AI部/user_research_frontend/tests/browser_qa.py
.venv/Scripts/python.exe Department/流程与AI部/user_research_frontend/tests/access_browser_qa.py
```

测试使用临时数据库、临时本地服务和测试模型，不访问飞书、不调用真实 AI、不写入实际研究库。覆盖历史创建/切换/搜索/重命名/删除、刷新及分析中恢复、资料筛选、引用版本与悬浮预览、附件导入、手机会话抽屉、只读权限，以及统计计数/占比/选项展开、历史保存和问卷提交数量/待补充状态。截图仅保存在被 Git 忽略的 `outputs/`。

权限控制台联调另外覆盖个人账号绑定、预览可见资料、修改资料分组、审计记录、桌面与手机布局，以及普通阅读账号无法访问控制台、导出或受限原文。

## 依赖说明

锁定实际安装版本见 `package-lock.json`。UI 依赖 [Ant Design X](https://github.com/ant-design/x)、[Ant Design](https://github.com/ant-design/ant-design) 和 [React](https://github.com/facebook/react)，遵循各上游开源许可。没有启用 Markdown、Mermaid、公式渲染或模型 SDK；模型调用凭证仍只在后端。
