import { LoadingRing } from "@/components/loading-ring";
import { getStarterSlots, POSTER_FUSION_ID, WORKFLOW_START_ID } from "@/lib/canvas/workspace";
import { resolveMediaUrl } from "@/services/file-storage";
import { saveAs } from "file-saver";
import { useEffect, useState } from "react";
import { ArrowUp, Settings2, Square } from "lucide-react";
import { Button, Checkbox, InputNumber, Popover, Select, Slider } from "antd";

import { ModelPicker } from "@/components/model-picker";
import {
    DEFAULT_MODEL_HD_METHOD,
    DEFAULT_POSTER_FUSION_PRIMARY_REFERENCE_PERCENT,
    DEFAULT_XIAOHA_IMAGE_FEATURE,
    getXiaohaImageFeatureOption,
    IMAGE_PROCESSING_MODEL_OPTIONS,
    MODEL_HD_METHOD_OPTIONS,
    workspaceImageFeatureOptions,
    isAPlusFeature,
    getAPlusImageInputRule,
    getAPlusImageInputError,
} from "@/services/api/xiaoha";
import { defaultConfig, modelAvailableForCapability, useConfigStore, useEffectiveConfig, type AiConfig } from "@/stores/use-config-store";
import { canvasThemes } from "@/lib/canvas-theme";
import { useThemeStore } from "@/stores/use-theme-store";
import { CanvasPromptLibrary } from "./canvas-prompt-library";
import { CanvasSeedreamMarkEditor } from "./canvas-seedream-mark-editor";
import { hasSeedreamEditInstructions, seedreamSettingsForSource } from "@/lib/canvas/seedream-tools";
import { CanvasAudioSettingsPopover, type CanvasAudioSettingKey } from "./canvas-audio-settings-popover";
import { CanvasResourceMentionTextarea } from "./canvas-resource-mention-textarea";
import { CanvasVideoSettingsPopover } from "./canvas-video-settings-popover";
import { CanvasNodeType, type CanvasGenerationMode, type CanvasModelHdMethod, type CanvasNodeData, type CanvasSeedreamSettings, type CanvasXiaohaImageFeature } from "@/types/canvas";
import type { CanvasResourceReference } from "@/lib/canvas/canvas-resource-references";

export type CanvasNodeGenerationMode = CanvasGenerationMode;

type CanvasNodePromptPanelProps = {
    node: CanvasNodeData;
    isRunning: boolean;
    onPromptChange: (nodeId: string, prompt: string) => void;
    onConfigChange: (nodeId: string, patch: Partial<CanvasNodeData["metadata"]>) => void;
    onGenerate: (nodeId: string, mode: CanvasNodeGenerationMode, prompt: string) => void;
    onStop: (nodeId: string) => void;
    onEditLayers: (nodeId: string) => void;
    mentionReferences?: CanvasResourceReference[];
    onRemoveSlotImage: (imageId: string, isBase: boolean) => void;
    onSlotUpload: (role: "base" | "selling", files: File[]) => void;
    onImageSettingsOpenChange?: (open: boolean) => void;
};

export function CanvasNodePromptPanel({ node, isRunning, onPromptChange, onConfigChange, onGenerate, onStop, onEditLayers, onSlotUpload, onRemoveSlotImage, mentionReferences = [] }: CanvasNodePromptPanelProps) {
    const [selectedImage, setSelectedImage] = useState<string | null>(null);
    const globalConfig = useEffectiveConfig();
    const openConfigDialog = useConfigStore((state) => state.openConfigDialog);
    const theme = canvasThemes[useThemeStore((state) => state.theme)];
    const mode = defaultMode(node.type);
    const config = buildNodeConfig(globalConfig, node, mode);
    const hasTextContent = node.type === CanvasNodeType.Text && Boolean(node.metadata?.content?.trim());
    const hasImageContent = node.type === CanvasNodeType.Image && Boolean(node.metadata?.content);
    const isXiaohaImage = mode === "image";
    const imageFeature: CanvasXiaohaImageFeature =
        node.metadata?.imageFunction && node.metadata.imageFunction !== "generate"
            ? node.metadata.imageFunction
            : DEFAULT_XIAOHA_IMAGE_FEATURE;
    const imageFeatureOption = getXiaohaImageFeatureOption(imageFeature, node.id);
    const isModelHd = imageFeature === "modelHd";
    const primaryReferencePercent = node.metadata?.posterFusionPrimaryReferencePercent ?? DEFAULT_POSTER_FUSION_PRIMARY_REFERENCE_PERCENT;
    const modelHdMethod = node.metadata?.modelHdMethod || DEFAULT_MODEL_HD_METHOD;
    const connectedImageCount = mentionReferences.filter((reference) => reference.kind === "image" && reference.nodeId !== node.id).length;
    const inputImageCount = connectedImageCount + Number(hasImageContent);
    const aPlusRule = getAPlusImageInputRule(imageFeature);
    const aPlusInputError = getAPlusImageInputError(imageFeature, inputImageCount);
    const isReferenceCompose = imageFeature === "reference_compose";
    const isReferenceReverse = imageFeature === "reference_reverse";
    const hasTextInputs = mentionReferences.some((reference) => reference.kind === "text" && reference.nodeId !== node.id);
    const hasInputImage = isReferenceCompose ? hasTextInputs : isReferenceReverse ? connectedImageCount + Number(hasImageContent) === 1 : hasImageContent || (isAPlusFeature(imageFeature) && connectedImageCount > 0);
    const fontSlot = node.id === "fixed-font-editor";
    const [drag,setDrag] = useState<number[] | null>(null);
    const boxes = node.metadata?.fontBoxes || [];
    const posterSlot = node.id === POSTER_FUSION_ID;
    const slots = getStarterSlots(node);
    const images = mentionReferences.filter(ref => ref.kind === "image" && ref.nodeId !== node.id);
    const markSource = hasImageContent ? { nodeId: node.id, previewUrl: node.metadata?.content, storageKey: node.metadata?.storageKey } : images[0];
    const seedreamSettings = seedreamSettingsForSource(node.metadata?.seedream, markSource?.nodeId || "", markSource?.storageKey);
    const isSeedreamTool = imageFeature === "seedream_layers" || imageFeature === "seedream_mark_edit";
    const updateSeedreamSettings = (patch: Partial<CanvasSeedreamSettings>) => onConfigChange(node.id, { seedream: { ...seedreamSettings, ...patch } });
    const base = hasImageContent ? { nodeId: node.id, previewUrl: node.metadata?.content, title: "首屏底稿" }
        : node.metadata?.sellingBaseId === undefined ? images[0] : images.find(ref => ref.nodeId === node.metadata?.sellingBaseId);
    const materials = images.filter(ref => ref.nodeId !== base?.nodeId);
    const hasRequiredReference = (!slots || !!base) && !aPlusInputError && (!imageFeatureOption.requiresReference || connectedImageCount >= (hasImageContent ? 1 : 2));
    const outpaintTotal =
        Number(node.metadata?.outpaintTop ?? 100) +
        Number(node.metadata?.outpaintBottom ?? 100) +
        Number(node.metadata?.outpaintLeft ?? 100) +
        Number(node.metadata?.outpaintRight ?? 100);
    const isEditingExistingContent = hasTextContent || hasImageContent;
    const [prompt, setPrompt] = useState(isEditingExistingContent ? "" : node.metadata?.prompt || "");
    const hasMarkInstructions = imageFeature !== "seedream_mark_edit" || hasSeedreamEditInstructions(prompt, seedreamSettings);

    useEffect(() => {
        setPrompt(isEditingExistingContent ? "" : node.metadata?.prompt || "");
    }, [isEditingExistingContent, node.id]);

    const updatePrompt = (value: string) => {
        setPrompt(value);
        if (!isEditingExistingContent) onPromptChange(node.id, value);
    };

    const submit = () => {
        const text = prompt.trim();
        if (
            isRunning ||
            !hasMarkInstructions ||
            (isXiaohaImage && (!hasInputImage || !hasRequiredReference || (imageFeatureOption.promptRequired && !text) || (imageFeature === "outpaint" && outpaintTotal <= 0))) ||
            (!isXiaohaImage && !text)
        ) return;
        onGenerate(node.id, mode, text);
        setPrompt("");
    };
    const canSubmit = isXiaohaImage
        ? hasInputImage && hasRequiredReference && hasMarkInstructions && (!imageFeatureOption.promptRequired || Boolean(prompt.trim())) && (imageFeature !== "outpaint" || outpaintTotal > 0)
        : Boolean(prompt.trim());

    if (node.metadata?.referenceAnalysis && node.type === CanvasNodeType.Text) {
        const analysis = node.metadata.referenceAnalysis;
        const fields = node.metadata.referenceFields || ["prompt"];
        const options = [["prompt", "完整文案"], ["background", "背景"], ["subject", "主体"], ["supporting_elements", "辅助元素"], ["decoration", "装饰"], ["typography", "字体"], ["texture", "质感"]];
        return <div className="rounded-2xl border p-3" style={{ background: theme.toolbar.panel, borderColor: theme.toolbar.border, color: theme.node.text }}
            onPointerDown={(event) => event.stopPropagation()} onMouseDown={(event) => event.stopPropagation()} onWheel={(event) => event.stopPropagation()}>
            <p className="mb-2 text-xs">选择输出内容，再将此文案节点连入“文案组合生图”。可双击节点或在下方编辑。</p>
            <div className="mb-3 flex flex-wrap gap-3">{options.map(([key, label]) => <label key={key} className="flex items-center gap-1 text-xs">
                <input type="checkbox" checked={fields.includes(key)} disabled={!analysis[key]} onChange={(event) => {
                    const selected = event.target.checked ? key === "prompt" ? ["prompt"] : [...fields.filter((field) => field !== "prompt"), key] : fields.filter((field) => field !== key);
                    const content = options.filter(([field]) => selected.includes(field)).map(([field, title]) => field === "prompt" ? analysis[field] : `${title}：${analysis[field]}`).join("\n\n");
                    onConfigChange(node.id, { referenceFields: selected, content });
                }} />{label}
            </label>)}</div>
            <textarea aria-label="输出到下游的逆向文案" className="h-40 w-full resize-y rounded-lg border p-2 text-sm" style={{ background: theme.node.fill, borderColor: theme.node.stroke, color: theme.node.text }} value={node.metadata.content || ""} onChange={(event) => onConfigChange(node.id, { content: event.target.value })} />
        </div>;
    }

    return (
        <div
            className={`rounded-2xl border p-3 shadow-2xl backdrop-blur ${isSeedreamTool ? "max-h-[75vh] overflow-y-auto" : ""}`}
            style={{ background: theme.toolbar.panel, borderColor: theme.toolbar.border, color: theme.node.text }}
            onMouseDown={(event) => event.stopPropagation()}
            onPointerDown={(event) => event.stopPropagation()}
            onWheel={(event) => event.stopPropagation()}
        >
            {isXiaohaImage ? (
                <div className="mb-2 flex min-w-0 items-center gap-2">
                    {(posterSlot || fontSlot || imageFeature === "a_plus_style_model_replace") && node.id !== WORKFLOW_START_ID ? <span className="text-sm font-medium">{imageFeatureOption.label}</span> : <Select
                        className="min-w-0 flex-1"
                        value={imageFeature}
                        options={workspaceImageFeatureOptions.filter((option) => option.value !== "seedream_coordinate_edit" && option.value !== "a_plus_style_model_replace" && (node.id !== WORKFLOW_START_ID || option.value === "a_plus_first_screen_selling_points" || option.value === "reference_reverse")).map((option) => ({
                            value: option.value,
                            label: `${option.label}${option.requiresReference ? " · 需参考图" : ""}`,
                        }))}
                        popupMatchSelectWidth={240}
                        onChange={(value) => onConfigChange(node.id, { imageFunction: value as CanvasXiaohaImageFeature,
                            ...(value === "seedream_mark_edit" && node.metadata?.seedream?.size === "auto" ? { seedream: { ...node.metadata.seedream, size: "2K" } } : {}),
                        })}
                    />}
                    {!imageFeatureOption.fixedEngine ? (
                        <ModelPicker
                            className="min-w-0 flex-1"
                            config={config}
                            value={modelHdMethod}
                            models={IMAGE_PROCESSING_MODEL_OPTIONS.map((option) => option.value)}
                            modelLabels={Object.fromEntries(
                                (isModelHd ? MODEL_HD_METHOD_OPTIONS : IMAGE_PROCESSING_MODEL_OPTIONS).map((option) => [option.value, option.label]),
                            )}
                            onChange={(method) => onConfigChange(node.id, { modelHdMethod: method as CanvasModelHdMethod })}
                        />
                    ) : null}
                    {imageFeature === "outpaint" ? <OutpaintSettingsButton node={node} onConfigChange={onConfigChange} /> : null}
                </div>
            ) : null}

            {node.metadata?.psdFile ? <Button className="mb-2" onClick={async () => {
                const url = await resolveMediaUrl(node.metadata?.psdFile?.storageKey);
                if (url) saveAs(await (await fetch(url)).blob(), `${node.title || "A-plus"}.psd`);
            }}>下载分层PSD</Button> : null}
            {node.metadata?.seedreamLayerProject ? <div className="mb-3">
                <Button type="primary" disabled={isRunning} onClick={() => onEditLayers(node.id)}>编辑图层 · {node.metadata.seedreamLayerProject.assets.length} 层</Button>
                <p className="mt-2 text-xs opacity-70">调整层级、位置、大小和显隐，保存合成图后连入下一节点。</p>
            </div> : null}
            {slots && <div className={node.id === WORKFLOW_START_ID ? "mb-3 grid gap-2" : "mb-3 grid grid-cols-2 gap-2"}>
                {(["base", "selling"] as const).map(role => {
                    const isBase = role === "base";
                    const previews = isBase ? (base ? [base] : []) : materials;
                    return <div key={role} tabIndex={0} className="cursor-pointer rounded-lg border border-dashed p-3 text-xs focus:ring-2"
                        onDragOver={e => { e.preventDefault(); e.stopPropagation(); }}
                        onDrop={e => { e.preventDefault(); e.stopPropagation(); onSlotUpload(role, Array.from(e.dataTransfer.files)); }}
                        onPaste={e => { if (e.clipboardData.files.length) { e.preventDefault(); e.stopPropagation(); onSlotUpload(role, Array.from(e.clipboardData.files)); } }}>
                        <label className="block cursor-pointer"><strong>{isBase ? slots.base : slots.references}
                            {slots.max > 1 && (isBase ? " · 1 张" : ` · ${materials.length}/${slots.max} 张`)}</strong>
                        <input type="file" className="sr-only" accept="image/*" multiple={!isBase && slots.max > 1}
                            onChange={e => { onSlotUpload(role, Array.from(e.target.files || [])); e.target.value = ""; }} />
                        <span className="mt-1 block opacity-70">{isBase && base ? "点击替换" : "点击选图"} · 拖入或 Ctrl+V 粘贴</span></label>
                        <div className="mt-1 flex flex-wrap gap-1">{previews.map((ref, index) => <button type="button" key={ref.nodeId}
                            aria-label={isBase ? `选择${slots.base}` : slots.max === 1 ? `选择${slots.references}` : `选择第 ${index + 1} 张${slots.references}`} aria-pressed={selectedImage === ref.nodeId}
                            className={selectedImage === ref.nodeId ? "rounded ring-2 ring-blue-500" : "rounded"}
                            aria-keyshortcuts="Delete" title="选中后按 Delete 删除"
                            onBlur={() => setSelectedImage(null)}
                            onClick={event => { event.currentTarget.focus(); setSelectedImage(ref.nodeId); }}
                            onKeyDown={event => {
                                if (event.key !== "Delete") return;
                                event.preventDefault();
                                event.stopPropagation();
                                if (isRunning || event.repeat || selectedImage !== ref.nodeId) return;
                                onRemoveSlotImage(ref.nodeId, isBase);
                                setSelectedImage(null);
                            }}>
                            <img src={ref.previewUrl} alt={ref.title} className="h-12 w-12 rounded object-contain" />
                        </button>)}</div>
                    </div>;
                })}
            </div>}
            {!slots && isXiaohaImage && isAPlusFeature(imageFeature) ? <p className="mb-2 text-xs" style={{ color: theme.node.text }}>
                {aPlusRule?.hint} {aPlusRule && aPlusRule.max > 0 ? `已接入 ${inputImageCount} 张；可批量上传，素材会按选择顺序连入此节点。` : ""}
                {aPlusInputError ? <span className="mt-1 block">{aPlusInputError}</span> : null}
            </p> : null}
            {!slots && isXiaohaImage && aPlusRule && aPlusRule.max > 0 && inputImageCount > 0 ? <div className="mb-2 flex max-h-32 flex-col gap-1 overflow-y-auto text-xs">
                {hasImageContent ? <span>1. 当前节点图片</span> : null}
                {mentionReferences.filter((reference) => reference.kind === "image" && reference.nodeId !== node.id).map((reference, index) => <span key={reference.nodeId} className="truncate" title={reference.title}>{index + 1 + Number(hasImageContent)}. {reference.title}</span>)}
            </div> : null}
            {isXiaohaImage && isSeedreamTool ? <div className="mb-3 space-y-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                    <span>分辨率</span>
                    <Select size="small" aria-label="Seedream 分辨率" disabled={isRunning} className="min-w-28"
                        value={seedreamSettings.size || (imageFeature === "seedream_layers" ? "auto" : "2K")}
                        options={(imageFeature === "seedream_layers" ? ["auto", "1K", "1.5K", "2K"] : ["1K", "1.5K", "2K"]).map(value => ({ value, label: value === "auto" ? "自动" : value }))}
                        onChange={(size) => updateSeedreamSettings({ size: size as CanvasSeedreamSettings["size"] })} />
                    {imageFeature === "seedream_layers" ? <>
                        <span>最多图片数（含底图）</span>
                        <InputNumber size="small" aria-label="最多图片数（含底图）" min={2} max={100} step={1} precision={0} value={seedreamSettings.maxImages ?? 30} disabled={isRunning}
                            onChange={(value) => updateSeedreamSettings({ maxImages: value ?? 30 })} />
                        <Checkbox checked={seedreamSettings.textRecognition ?? false} disabled={isRunning} onChange={(event) => updateSeedreamSettings({ textRecognition: event.target.checked })}>识别图层文字</Checkbox>
                    </> : <Select size="small" aria-label="编辑结果背景" className="min-w-28" disabled={isRunning} value={seedreamSettings.background || "opaque"}
                        options={[{ value: "opaque", label: "不透明背景" }, { value: "auto", label: "自动背景" }, { value: "transparent", label: "透明 PNG" }]}
                        onChange={(background) => updateSeedreamSettings({ background: background as CanvasSeedreamSettings["background"] })} />}
                </div>
                {imageFeature === "seedream_mark_edit" && markSource?.previewUrl ? <CanvasSeedreamMarkEditor key={seedreamSettings.markSource} dataUrl={markSource.previewUrl}
                    settings={seedreamSettings} disabled={isRunning} onChange={(seedream) => onConfigChange(node.id, { seedream })} /> : null}
            </div> : null}
            {isXiaohaImage && imageFeature === "poster_fusion" ? <div className={`mb-3 text-xs ${posterSlot ? "thin-scrollbar max-h-[170px] overflow-y-auto pr-1" : ""}`}>
                <div className="flex flex-wrap justify-between gap-1">
                    <span>第1张图参考 {primaryReferencePercent}%</span>
                    <span>其余参考图合计 {100 - primaryReferencePercent}%</span>
                </div>
                <Slider min={0} max={100} step={1} value={primaryReferencePercent} disabled={isRunning}
                    ariaLabelForHandle="第1张图参考程度" tooltip={{ formatter: (value) => `${value}%` }}
                    onChange={(value) => onConfigChange(node.id, { posterFusionPrimaryReferencePercent: value })} />
                <p className="mb-2 opacity-65">比例只影响未指定项，已选内容逐项参考。</p>
                {[...(base ? [base] : []), ...materials].map((ref, i) => {
                    const selected = node.metadata?.posterChoices?.[ref.nodeId] || [];
                    return <details key={ref.nodeId} className="mb-2">
                        <summary className="cursor-pointer break-words">{posterSlot && !base ? `参考图 ${i + 1}` : i + 1} · {ref.nodeId === node.id ? node.title : ref.title} · {selected.join("、") || "自动参考"}</summary>
                        <div className="grid grid-cols-3 gap-2 py-2">{["文案", "文字风格", "模特", "姿势", "产品", "品牌标识", "背景", "构图", "配色", "光影", "材质", "装饰"].map(item =>
                            <label key={item}><input type="checkbox" disabled={isRunning} checked={selected.includes(item)}
                                onChange={e => onConfigChange(node.id, { posterChoices: { ...node.metadata?.posterChoices,
                                    [ref.nodeId]: e.target.checked ? [...selected, item] : selected.filter(v => v !== item) } })} /> {item}</label>
                        )}</div>
                    </details>;
                })}
                <details>
                    <summary className="cursor-pointer">固定设计要求（每次生成自动应用）</summary>
                    <ol className="mt-2 list-decimal space-y-1 pl-4 leading-5 opacity-75">
                        <li>仅一个主标题，字号最大，其余为副标题、小字或花体装饰。</li>
                        <li>有模特时仅一个主模特作为焦点，其他模特只作装饰或填充。</li>
                        <li>减少冗余文字；字体不超过3种，装饰不超过3类，不遮挡主标题和主模特。</li>
                        <li>主色：辅助色：点缀色约为6:3:1。</li>
                        <li>禁止滥用光效、光晕、炫光和闪光点。</li>
                    </ol>
                </details>
            </div> : null}
            {fontSlot && base?.previewUrl && <div className="mb-2 max-h-80 overflow-auto">
                <p>在原图上拖动框选文字，可多选</p>
                <div className="relative touch-none select-none" onPointerDown={e=>{
                    e.stopPropagation(); e.currentTarget.setPointerCapture(e.pointerId);
                    const r=e.currentTarget.getBoundingClientRect();
                    const x=(e.clientX-r.left)*999/r.width,y=(e.clientY-r.top)*999/r.height;
                    setDrag([x,y,x,y]);
                }} onPointerMove={e=>{
                    if (!drag) return;
                    const r=e.currentTarget.getBoundingClientRect();
                    setDrag([drag[0],drag[1],Math.max(0,Math.min(999,(e.clientX-r.left)*999/r.width)),Math.max(0,Math.min(999,(e.clientY-r.top)*999/r.height))]);
                }} onPointerCancel={()=>setDrag(null)} onPointerUp={()=>{
                    if(drag && boxes.length<40 && Math.abs(drag[0]-drag[2])>1 && Math.abs(drag[1]-drag[3])>1) onConfigChange(node.id,{fontBoxes:[...boxes,drag.map(Math.round)]});
                    setDrag(null);
                }}>
                    <img draggable={false} src={base.previewUrl} className="block w-full" alt="框选文字" />
                    {[...boxes,...(drag?[drag]:[])].map(([x,y,u,v],i)=><div key={i} className="pointer-events-none absolute border-2 border-blue-500" style={{left:Math.min(x,u)/9.99+"%",top:Math.min(y,v)/9.99+"%",width:Math.abs(x-u)/9.99+"%",height:Math.abs(y-v)/9.99+"%"}} />)}
                </div>
                {!!boxes.length && <button onClick={()=>onConfigChange(node.id,{fontBoxes:boxes.slice(0,-1)})}>撤销最后一个选框</button>}
            </div>}
            <CanvasResourceMentionTextarea
                value={prompt}
                references={mentionReferences}
                onChange={updatePrompt}
                onSubmit={submit}
                className={`thin-scrollbar ${posterSlot ? "h-14" : "h-24"} w-full resize-none rounded-xl border px-3 py-2 text-sm leading-5 outline-none`}
                style={{ background: theme.node.fill, borderColor: theme.node.stroke, color: theme.node.text }}
                placeholder={imageFeature === "seedream_layers" ? "拆分要求（选填）：例如将商品、标题和装饰分别拆成独立图层" : imageFeature === "seedream_mark_edit" ? "编辑要求：例如将箭头指向的商品改为蓝色；已逐项填写时可留空" : promptPlaceholder(mode, hasInputImage, hasTextContent, imageFeature, imageFeatureOption.label, hasRequiredReference)}
            />

            <div className="mt-2 flex min-w-0 items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                    {!isXiaohaImage ? <CanvasPromptLibrary onSelect={updatePrompt} /> : (
                        <span className="truncate text-xs opacity-60">{hasRequiredReference ? imageFeatureOption.label : "请先连接参考图"}</span>
                    )}
                    {isXiaohaImage && isAPlusFeature(imageFeature) ? imageFeature === "a_plus_first_screen_selling_points" ? null : <span className="text-xs opacity-60">{fontSlot || isSeedreamTool ? "Seedream 5.5" : isReferenceReverse ? "视觉反推" : "Nano Banana 3"}</span> : mode === "video" ? (
                        <>
                            <ModelPicker config={config} value={config.model} onChange={(model) => onConfigChange(node.id, { model })} capability="video" onMissingConfig={() => openConfigDialog(true)} />
                            <CanvasVideoSettingsPopover config={config} buttonClassName="!h-10 !max-w-[170px] !justify-start !rounded-full !px-3" onConfigChange={(key, value) => onConfigChange(node.id, videoConfigPatch(key, value))} />
                        </>
                    ) : mode === "audio" ? (
                        <>
                            <ModelPicker config={config} value={config.model} onChange={(model) => onConfigChange(node.id, { model })} capability="audio" onMissingConfig={() => openConfigDialog(true)} />
                            <CanvasAudioSettingsPopover config={config} buttonClassName="!h-10 !max-w-[170px] !justify-start !rounded-full !px-3" onConfigChange={(key, value) => onConfigChange(node.id, audioConfigPatch(key, value))} />
                        </>
                    ) : (
                        <ModelPicker config={config} value={config.model} onChange={(model) => onConfigChange(node.id, { model })} capability="text" onMissingConfig={() => openConfigDialog(true)} />
                    )}
                </div>
                <Button
                    type="primary"
                    className="!h-10 !min-w-16 shrink-0 !rounded-full !px-3"
                    danger={isRunning}
                    disabled={!isRunning && (!canSubmit || fontSlot && !boxes.length)}
                    onClick={() => (isRunning ? onStop(node.id) : submit())}
                    aria-label={isRunning ? "停止生成" : isReferenceReverse ? "反推文案" : isReferenceCompose ? "组合生图" : "生成"}
                >
                    <span className="flex items-center gap-1.5">
                        {isRunning ? (
                            <>
                                <LoadingRing size={16} />
                                <Square className="size-3.5 fill-current" />
                                <span className="text-xs font-medium">停止</span>
                            </>
                        ) : (
                            <ArrowUp className="size-4" />
                        )}
                    </span>
                </Button>
            </div>
        </div>
    );
}

function defaultMode(type: CanvasNodeData["type"]): CanvasNodeGenerationMode {
    return type === CanvasNodeType.Text ? "text" : type === CanvasNodeType.Video ? "video" : type === CanvasNodeType.Audio ? "audio" : "image";
}

function buildNodeConfig(globalConfig: AiConfig, node: CanvasNodeData, mode: CanvasNodeGenerationMode): AiConfig {
    const defaultModel = mode === "image" ? globalConfig.imageModel : mode === "video" ? globalConfig.videoModel : mode === "audio" ? globalConfig.audioModel : globalConfig.textModel;
    const fallbackModel = mode === "image" ? defaultConfig.imageModel : mode === "video" ? defaultConfig.videoModel : mode === "audio" ? defaultConfig.audioModel : defaultConfig.textModel;
    const currentModel = node.metadata?.model;
    const model = currentModel && modelAvailableForCapability(globalConfig, currentModel, mode)
        ? currentModel
        : defaultModel && modelAvailableForCapability(globalConfig, defaultModel, mode)
            ? defaultModel
            : fallbackModel;
    return {
        ...globalConfig,
        model,
        quality: node.metadata?.quality || globalConfig.quality || defaultConfig.quality,
        size: node.metadata?.size || globalConfig.size || defaultConfig.size,
        videoSeconds: node.metadata?.seconds || globalConfig.videoSeconds || defaultConfig.videoSeconds,
        vquality: node.metadata?.vquality || globalConfig.vquality || defaultConfig.vquality,
        videoGenerateAudio: node.metadata?.generateAudio || globalConfig.videoGenerateAudio || defaultConfig.videoGenerateAudio,
        videoWatermark: node.metadata?.watermark || globalConfig.videoWatermark || defaultConfig.videoWatermark,
        audioVoice: node.metadata?.audioVoice || globalConfig.audioVoice || defaultConfig.audioVoice,
        audioFormat: node.metadata?.audioFormat || globalConfig.audioFormat || defaultConfig.audioFormat,
        audioSpeed: node.metadata?.audioSpeed || globalConfig.audioSpeed || defaultConfig.audioSpeed,
        audioInstructions: node.metadata?.audioInstructions || globalConfig.audioInstructions || defaultConfig.audioInstructions,
        count: String(node.metadata?.count || (mode === "image" ? globalConfig.canvasImageCount || globalConfig.count : globalConfig.count) || defaultConfig.count),
    };
}

function promptPlaceholder(
    mode: CanvasNodeGenerationMode,
    hasImageContent: boolean,
    hasTextContent: boolean,
    imageFeature: CanvasXiaohaImageFeature,
    featureLabel: string,
    hasRequiredReference: boolean,
) {
    if (mode === "video") return "描述要生成的视频内容";
    if (mode === "audio") return "描述要生成的音频内容";
    if (mode === "image" && imageFeature === "reference_compose") return "可选：补充构图、风格或画面文案要求；连入的文本会一起参与生成";
    if (mode === "image" && imageFeature === "reference_reverse") return "可选：填写这张图的分析侧重点";
    if (mode === "image" && imageFeature === "poster_fusion") return "可选：补充海报融合要求，例如沿用主体海报文案，参考第二张图的配色";
    if (mode === "image" && !hasImageContent) return "请先上传或生成一张待处理原图";
    if (mode === "image" && !hasRequiredReference) return `${featureLabel}需要把至少 1 张参考图连接到当前图片节点`;
    if (imageFeature === "modelHd") return "可选：补充模特高清要求；人物、肤色、色调和构图会保持不变";
    if (imageFeature === "ai_qa_image") return "请输入你希望 AI 结合图片完成的生图要求";
    if (mode === "image") return `可选：补充${featureLabel}要求`;
    return hasTextContent ? "请输入你想要将本段文本修改成什么" : "请输入你想要生成的文本内容";
}

function OutpaintSettingsButton({ node, onConfigChange }: Pick<CanvasNodePromptPanelProps, "node" | "onConfigChange">) {
    const values = {
        top: Number(node.metadata?.outpaintTop ?? 100),
        bottom: Number(node.metadata?.outpaintBottom ?? 100),
        left: Number(node.metadata?.outpaintLeft ?? 100),
        right: Number(node.metadata?.outpaintRight ?? 100),
    };
    const field = (label: string, key: "outpaintTop" | "outpaintBottom" | "outpaintLeft" | "outpaintRight", value: number) => (
        <label className="grid grid-cols-[34px_1fr] items-center gap-2 text-xs">
            <span>{label}</span>
            <InputNumber
                min={0}
                max={30000}
                step={50}
                value={value}
                onChange={(nextValue) => onConfigChange(node.id, { [key]: Number(nextValue || 0) })}
            />
        </label>
    );
    return (
        <Popover
            trigger="click"
            placement="topRight"
            content={(
                <div className="grid w-44 gap-2" onMouseDown={(event) => event.stopPropagation()}>
                    <div className="text-xs font-medium">扩图像素</div>
                    {field("上", "outpaintTop", values.top)}
                    {field("下", "outpaintBottom", values.bottom)}
                    {field("左", "outpaintLeft", values.left)}
                    {field("右", "outpaintRight", values.right)}
                </div>
            )}
        >
            <Button className="!size-8 !min-w-8 !rounded-lg !p-0" aria-label="扩图设置" icon={<Settings2 className="size-4" />} />
        </Popover>
    );
}

function videoConfigPatch(key: keyof AiConfig, value: string) {
    if (key === "videoSeconds") return { seconds: value };
    if (key === "videoGenerateAudio") return { generateAudio: value };
    if (key === "videoWatermark") return { watermark: value };
    return { [key]: value };
}

function audioConfigPatch(key: CanvasAudioSettingKey, value: string) {
    if (key === "audioVoice") return { audioVoice: value };
    if (key === "audioFormat") return { audioFormat: value };
    if (key === "audioSpeed") return { audioSpeed: value };
    return { audioInstructions: value };
}
