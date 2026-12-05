# Seedream 5.5 接入说明

小哈所有 Seedream 生图、编辑、扩图、模特高清、A+ 卖点融合和字体替换入口统一使用 `doubao-seedream-5-5-261028`，继续通过火山方舟官方图片接口和 `ARK_API_KEY` 调用。其他模型的默认选择不变。

## 参数与图层

- 生成模式固定为 `standard`，已保存任务中的 `fast` 自动按标准模式执行。
- 默认输出 PNG；普通编辑明确指定不透明背景，用户可选择自动或透明背景。透明输出必须使用 PNG，支持无参考图以及最多 10 张普通参考图，不再要求输入自带 Alpha 通道。
- 生成尺寸支持 1K、1.5K、2K，以及总像素 921600–8294400、宽高比 1:16–16:1 的自定义宽高。4K UHD 使用 `3840x2160`，不发送不受支持的 `4K` 档位。
- 图层拆分仍只接收一张原图，支持 auto、1K、1.5K、2K，默认 auto，不接受自定义宽高或背景参数。
- 最大输出图片数包含底图，可设为 2–100，默认 30；底图加透明图层最多 100 张。官方会按该上限预占 IPM 额度，完成后按实际生成张数返还多占部分。
- 可选文字识别默认关闭；开启后保留完整 `text_recognition` 内容、位置与近似样式，随 `manifest.json` 和图层 ZIP 一起保存，并在结果页展示。OCR 字体和样式为近似识别，不等于已经恢复可直接编辑的画布文字节点。
- 固定无水印输出，移除水印开关；图层分离、坐标编辑和标记编辑会忽略历史任务中开启水印的旧设置。连接中断、超时、5xx 等结果不明的请求仍不自动重新提交，避免重复生成。

## 页面参数栏

小哈工具页的模型、分辨率、数量、比例、尺寸与输出格式统一放在页面底部的参数栏，生成按钮位于右侧；侧栏收起时底栏自动铺满。参数较多时自动换行，正文和结果区为底栏预留空间。版式和手动坐标等复杂设置从底栏弹出，问答生图的输入与参数也沿用相同底栏。上传素材、创作要求及结果预览仍在工作区操作。

## 画布

模型选择、处理结果标签与调用参数同步使用 Seedream 5.5。画布高质量输出使用明确像素尺寸，默认方图为 2880×2880，16:9 为 3840×2160；宽高比和像素校验与后端一致。

画布配置版本同步更新，刷新时重新加载模型列表；主站备用入口也通过签名代理调用 Seedream，按用户区分配置版本，浏览器不接收方舟密钥。Vite 开发入口支持同一代理路径。

## 验证

后端通过以下测试组验证模型路由、旧模型别名、尺寸边界、透明 PNG、图层数量与富文本 OCR 保存、画布处理及用量记录、扩图和请求限流：

```powershell
.venv-xiaoha/Scripts/python.exe -m unittest tests.test_seedream_tools tests.test_seedream_official_routing tests.test_generation_settings tests.test_a_plus_first_screen_workflow tests.test_outpaint_natural_blend tests.test_canvas_api_proxy tests.test_canvas_a_plus_nodes tests.test_xiaoha_provider_limits -q
```

画布使用 `npm run test:seedream`、`npm run typecheck` 和 `npm run build` 验证尺寸换算、类型及生产构建。模型请求采用模拟响应；实际出图效果、账号模型开通状态与可用额度需以真实调用为准。

参数依据：[火山引擎 Seedream 5.5 官方文档](https://docs.volcengine.com/docs/ark/seedream-5-5?lang=zh)。
