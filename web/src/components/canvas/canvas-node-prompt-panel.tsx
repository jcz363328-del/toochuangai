import { LoadingRing } from "@/components/loading-ring";
import { getStarterSlots, POSTER_FUSION_ID, sellingFrameSize, WORKFLOW_START_ID } from "@/lib/canvas/workspace";
import { resolveMediaUrl } from "@/services/file-storage";
import { saveAs } from "file-saver";
import { useEffect, useRef, useState, type PointerEvent } from "react";
import { ArrowUp, PanelLeftClose, PanelLeftOpen, Settings2, Square } from "lucide-react";
import { AutoComplete, Button, Checkbox, InputNumber, Popover, Select, Slider } from "antd";

import { ModelPicker } from "@/components/model-picker";
import {
    DEFAULT_MODEL_HD_METHOD,
    DEFAULT_POSTER_FUSION_PRIMARY_REFERENCE_PERCENT,
    SELLING_POINT_ORDERS,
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
import { CanvasNodeType, type CanvasGenerationMode, type CanvasImageEditor, type CanvasModelHdMethod, type CanvasNodeData, type CanvasSeedreamSettings, type CanvasXiaohaImageFeature } from "@/types/canvas";
import type { CanvasResourceReference } from "@/lib/canvas/canvas-resource-references";

export type CanvasNodeGenerationMode = CanvasGenerationMode;

function materialIndexAt({ currentTarget, clientX, clientY }: PointerEvent<HTMLButtonElement>) {
    return Array.from(currentTarget.parentElement!.children).findIndex(item => {
        const rect = item.getBoundingClientRect();
        return clientX >= rect.left && clientX <= rect.right && clientY >= rect.top && clientY <= rect.bottom;
    });
}

type CanvasNodePromptPanelProps = {
    node: CanvasNodeData;
    availableHeight: number;
    starterMaxHeight?: number;
    editor?: CanvasImageEditor;
    inlineEditor?: { target: HTMLDivElement | null; scale: number; onFit: () => void; onClose: () => void };
    isRunning: boolean;
    onPromptChange: (nodeId: string, prompt: string) => void;
    onConfigChange: (nodeId: string, patch: Partial<CanvasNodeData["metadata"]>) => void;
    onGenerate: (nodeId: string, mode: CanvasNodeGenerationMode, prompt: string) => void;
    onStop: (nodeId: string) => void;
    onEditLayers: (nodeId: string) => void;
    mentionReferences?: CanvasResourceReference[];
    onRemoveSlotImage: (imageId: string, isBase: boolean) => void;
    onMoveMaterial: (ids: string[], from: number, to: number) => void;
    onSlotUpload: (role: "base" | "selling", files: File[]) => void;
    onImageSettingsOpenChange?: (open: boolean) => void;
};

export function CanvasNodePromptPanel({ node, availableHeight, starterMaxHeight, editor, inlineEditor, isRunning, onPromptChange, onConfigChange, onGenerate, onStop, onEditLayers, onSlotUpload, onRemoveSlotImage, onMoveMaterial, mentionReferences = [] }: CanvasNodePromptPanelProps) {
    const [selectedImage, setSelectedImage] = useState<string | null>(null);
    const dragStart = useRef({ x: 0, y: 0 });
    const [materialDrag, setMaterialDrag] = useState<{ source: string; over: number; x: number; y: number } | null>(null);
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
    const sellingPoints = isXiaohaImage && imageFeature === "a_plus_first_screen_selling_points";
    const embedded = Boolean(sellingFrameSize(node));
    const inputsExpanded = Boolean(node.metadata?.sellingInputsExpanded);
    const slots = getStarterSlots(node);
    const images = mentionReferences.filter(ref => ref.kind === "image" && ref.nodeId !== node.id);
    const markSource = hasImageContent ? { nodeId: node.id, previewUrl: node.metadata?.content, storageKey: node.metadata?.storageKey } : images[0];
    const seedreamSettings = seedreamSettingsForSource(node.metadata?.seedream, markSource?.nodeId || "", markSource?.storageKey);
    const isSeedreamTool = imageFeature === "seedream_layers" || imageFeature === "seedream_mark_edit";
    const isMarkEdit = imageFeature === "seedream_mark_edit";
    const markImages = isMarkEdit ? mentionReferences.filter(ref => ref.kind === "image") : [];
    const promptField = useRef<HTMLTextAreaElement>(null);
    const lastMarkField = useRef<HTMLInputElement | null>(null);
    const draft = editor ? node.metadata?.imageEdits?.[editor] : undefined;
    const saveDraft = (patch: { settings?: CanvasSeedreamSettings; prompt?: string }) => {
        if (editor) onConfigChange(node.id, { imageEdits: { ...node.metadata?.imageEdits, [editor]: { ...draft, ...patch } } });
    };
    const updateSeedreamSettings = (patch: Partial<CanvasSeedreamSettings>) => {
        const settings = { ...seedreamSettings, ...patch };
        if (editor) saveDraft({ settings });
        else onConfigChange(node.id, { seedream: settings });
    };
    const base = hasImageContent ? { nodeId: node.id, previewUrl: node.metadata?.content, title: "首屏底稿" }
        : node.metadata?.sellingBaseId === undefined ? images[0] : images.find(ref => ref.nodeId === node.metadata?.sellingBaseId);
    const materials = images.filter(ref => ref.nodeId !== base?.nodeId);
    const moveMaterial = (from: number, to: number) => {
        if (!isRunning && from !== to && materials[from] && materials[to]) onMoveMaterial(materials.map(ref => ref.nodeId), from, to);
        setMaterialDrag(null);
    };
    const hasRequiredReference = (!slots || !!base) && !aPlusInputError && (!imageFeatureOption.requiresReference || connectedImageCount >= (hasImageContent ? 1 : 2));
    const outpaintTotal =
        Number(node.metadata?.outpaintTop ?? 100) +
        Number(node.metadata?.outpaintBottom ?? 100) +
        Number(node.metadata?.outpaintLeft ?? 100) +
        Number(node.metadata?.outpaintRight ?? 100);
    const isEditingExistingContent = hasTextContent || hasImageContent;
    const [prompt, setPrompt] = useState(isEditingExistingContent ? draft?.prompt || "" : node.metadata?.prompt || "");
    const hasMarkInstructions = imageFeature !== "seedream_mark_edit" || hasSeedreamEditInstructions(prompt, seedreamSettings);

    useEffect(() => {
        setPrompt(isEditingExistingContent ? draft?.prompt || "" : node.metadata?.prompt || "");
    }, [isEditingExistingContent, node.id, draft?.prompt]);

    const updatePrompt = (value: string) => {
        setPrompt(value);
        if (editor) saveDraft({ prompt: value });
        else if (!isEditingExistingContent) onPromptChange(node.id, value);
    };

    const insertImageLabel = (label: string) => {
        const field = lastMarkField.current?.isConnected ? lastMarkField.current : promptField.current;
        if (!field) return;
        const start = field.selectionStart ?? field.value.length;
        const value = field.value.slice(0, start) + label + field.value.slice(field.selectionEnd ?? start);
        const index = field.dataset.markIndex;
        if (index === undefined) updatePrompt(value);
        else updateSeedreamSettings({ regionNotes: { ...seedreamSettings.regionNotes, [index]: value } });
        field.focus();
        requestAnimationFrame(() => field.setSelectionRange(start + label.length, start + label.length));
    };

    const canSubmit = isXiaohaImage
        ? !imageFeatureOption.unavailable && hasInputImage && hasRequiredReference && hasMarkInstructions && (!imageFeatureOption.promptRequired || Boolean(prompt.trim())) && (imageFeature !== "outpaint" || outpaintTotal > 0)
        : Boolean(prompt.trim());
    const submit = () => {
        const text = prompt.trim();
        if (isRunning || !canSubmit) return;
        onGenerate(node.id, mode, text);
        if (!embedded && !starterMaxHeight && !editor) setPrompt("");
    };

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
            className={embedded ? "flex h-full flex-col overflow-y-auto overscroll-contain px-3 pb-3 [&>*]:shrink-0"
                : `rounded-2xl border p-3 shadow-2xl backdrop-blur ${isSeedreamTool || starterMaxHeight ? "overflow-y-auto overscroll-contain" : ""}`}
            style={{ background: theme.toolbar.panel, borderColor: theme.toolbar.border, color: theme.node.text,
                maxHeight: embedded ? undefined : inlineEditor ? availableHeight : starterMaxHeight ?? (isMarkEdit || editor ? Math.max(260, availableHeight) : isSeedreamTool ? "75vh" : undefined),
                transform: !inlineEditor && isMarkEdit && availableHeight < 260 ? `translateY(${availableHeight - 260}px)` : undefined }}
            data-canvas-scroll={embedded || isSeedreamTool || Boolean(starterMaxHeight) || undefined}
            onFocusCapture={event => {
                if (event.target instanceof HTMLTextAreaElement) lastMarkField.current = null;
                if (event.target instanceof HTMLInputElement && event.target.dataset.markIndex !== undefined) lastMarkField.current = event.target;
            }}
            onMouseDown={(event) => event.stopPropagation()}
            onPointerDown={(event) => {
                if (!inlineEditor?.target?.contains(event.target as Node)) event.stopPropagation();
            }}
            onWheel={(event) => {
                // Only the drawing surface passes through to the canvas, including when a dropdown is open.
                if (!inlineEditor?.target?.contains(event.target as Node)) event.stopPropagation();
            }}
        >
            {isXiaohaImage ? (
                <div className="mb-2 flex min-w-0 items-center gap-2">
                    {editor || (hasImageContent && isSeedreamTool) || (posterSlot || fontSlot || imageFeature === "a_plus_style_model_replace") && node.id !== WORKFLOW_START_ID ? <span className="text-sm font-medium">{imageFeatureOption.label}</span> : <Select
                        className="min-w-0 flex-1"
                        value={imageFeatureOption.unavailable ? null : imageFeature}
                        placeholder="请选择图片功能"
                        options={workspaceImageFeatureOptions.filter((option) => option.value !== "seedream_coordinate_edit" && option.value !== "a_plus_style_model_replace" &&
                            (!hasImageContent || !["seedream_mark_edit", "seedream_layers"].includes(option.value)) &&
                            (node.id !== WORKFLOW_START_ID || option.value === "a_plus_first_screen_selling_points" || option.value === "reference_reverse")).map((option) => ({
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
                    {inlineEditor && <div className="ml-auto flex gap-1">
                        <Button size="small" type="text" onClick={inlineEditor.onFit}>适应原图</Button>
                        <Button size="small" type="text" onClick={inlineEditor.onClose}>退出编辑</Button>
                    </div>}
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
            {slots && <div className={`mb-3 grid gap-2 ${sellingPoints ? "grid-cols-[110px_minmax(0,1fr)]" : "grid-cols-2"}`}>
                {(["base", "selling"] as const).map(role => {
                    const isBase = role === "base";
                    const previews = isBase ? (base ? [base] : []) : materials;
                    const sortable = sellingPoints && !isBase && materials.length > 1 && !isRunning;
                    const slotName = isBase ? slots.base : slots.references;
                    const pickerId = `slot-${node.id}-${role}`;
                    return <div key={role} tabIndex={0} className={`rounded-xl border text-xs focus:ring-2 ${sellingPoints ? "min-w-0 p-2" : "cursor-pointer border-dashed p-3"}`}
                        style={sellingPoints ? { background: theme.node.panel, borderColor: theme.node.stroke } : undefined}
                        onDragOver={e => { e.preventDefault(); e.stopPropagation(); }}
                        onDrop={e => { e.preventDefault(); e.stopPropagation(); onSlotUpload(role, Array.from(e.dataTransfer.files)); }}
                        onPaste={e => { if (e.clipboardData.files.length) { e.preventDefault(); e.stopPropagation(); onSlotUpload(role, Array.from(e.clipboardData.files)); } }}>
                        <label className={sellingPoints ? "mb-2 flex cursor-pointer items-center gap-1" : "block cursor-pointer"}
                            title={sellingPoints ? "点击选图、拖入或粘贴图片" : undefined}>
                        <strong>{slotName}{!isBase && slots.max > 1 && ` · ${previews.length}/${slots.max}`}</strong>
                        <input id={pickerId} type="file" className="sr-only" accept="image/*" multiple={!isBase && slots.max > 1}
                            onChange={e => { onSlotUpload(role, Array.from(e.target.files || [])); e.target.value = ""; }} />
                        {sellingPoints ? <>
                            {sortable && <span className="ml-1 text-[11px] opacity-60">拖动排序</span>}
                            <span className="ml-auto font-medium opacity-80">{isBase && base ? "替换" : "＋添加"}</span>
                        </> : <span className="mt-1 block opacity-70">{isBase && base ? "点击替换" : "点击选图"} · 拖入或 Ctrl+V 粘贴</span>}</label>
                        <div className={sellingPoints ? `grid gap-1.5 ${materials.length > 5 ? "h-36" : "h-28"}` : "mt-1 flex flex-wrap gap-1"}
                            style={sellingPoints && !isBase && previews.length ? { gridTemplateColumns: `repeat(${Math.min(5, Math.max(3, previews.length))}, minmax(0, 1fr))`, gridAutoRows: "minmax(0,1fr)" } : undefined}>
                            {sellingPoints && !previews.length && <label htmlFor={pickerId} className="grid cursor-pointer place-items-center rounded-lg border border-dashed text-center opacity-70" style={{ borderColor: theme.node.muted }}>
                                点击或拖入{!isBase && "素材"}
                            </label>}
                            {previews.map((ref, index) => <button type="button" key={ref.nodeId}
                            aria-label={isBase ? `选择${slots.base}` : slots.max === 1 ? `选择${slots.references}` : `选择第 ${index + 1} 张${slots.references}`} aria-pressed={selectedImage === ref.nodeId}
                            className={`relative min-h-0 min-w-0 rounded-md ${sortable ? "touch-none cursor-grab active:cursor-grabbing" : ""} ${(materialDrag ? sortable && materialDrag.over === index : selectedImage === ref.nodeId) ? "ring-2 ring-blue-500" : ""}`}
                            style={sellingPoints ? { background: theme.node.fill } : undefined}
                            aria-keyshortcuts={sortable ? "Delete Alt+ArrowLeft Alt+ArrowRight" : "Delete"}
                            title={sortable ? `卖点素材 ${index + 1}，拖动或按 Alt + 左右键排序，选中后按 Delete 移除` : "选中后按 Delete 移除"}
                            onPointerDown={event => {
                                if (!sortable || !event.isPrimary || event.button !== 0) return;
                                dragStart.current = { x: event.clientX, y: event.clientY };
                                event.currentTarget.setPointerCapture(event.pointerId);
                            }}
                            onPointerMove={event => {
                                const button = event.currentTarget;
                                if (!sortable || !button.hasPointerCapture(event.pointerId)) return;
                                const dx = event.clientX - dragStart.current.x, dy = event.clientY - dragStart.current.y;
                                if (!materialDrag && Math.hypot(dx, dy) < 4) return;
                                const scale = button.getBoundingClientRect().width / button.offsetWidth;
                                setMaterialDrag({ source: ref.nodeId, over: materialIndexAt(event), x: dx / scale, y: dy / scale });
                            }}
                            onPointerUp={event => {
                                if (sortable && event.currentTarget.hasPointerCapture(event.pointerId)) moveMaterial(index, materialIndexAt(event));
                            }}
                            onLostPointerCapture={() => setMaterialDrag(null)}
                            onBlur={() => setSelectedImage(null)}
                            onClick={event => { event.currentTarget.focus(); setSelectedImage(ref.nodeId); }}
                            onKeyDown={event => {
                                if (sortable && event.altKey && (event.key === "ArrowLeft" || event.key === "ArrowRight")) {
                                    event.preventDefault();
                                    event.stopPropagation();
                                    moveMaterial(index, index + (event.key === "ArrowLeft" ? -1 : 1));
                                    return;
                                }
                                if (event.key !== "Delete") return;
                                event.preventDefault();
                                event.stopPropagation();
                                if (isRunning || event.repeat || selectedImage !== ref.nodeId) return;
                                onRemoveSlotImage(ref.nodeId, isBase);
                                setSelectedImage(null);
                            }}>
                            <img src={ref.previewUrl} draggable={false} alt={sellingPoints ? isBase ? slots.base : `卖点素材${index + 1}` : ref.title}
                                className={`pointer-events-none rounded-md object-contain ${sellingPoints ? "absolute inset-0 h-full w-full" : "h-12 w-12"}`}
                                style={materialDrag?.source === ref.nodeId ? { transform: `translate(${materialDrag.x}px,${materialDrag.y}px)`, zIndex: 2, opacity: 0.75 } : undefined} />
                            {sellingPoints && !isBase && <span className="pointer-events-none absolute left-0.5 top-0.5 grid size-5 place-items-center rounded-md text-xs font-semibold tabular-nums shadow-sm"
                                style={{ background: theme.node.activeStroke, color: theme.node.fill }}>{index + 1}</span>}
                        </button>)}</div>
                    </div>;
                })}
            </div>}
            {isXiaohaImage && isMarkEdit ? <div className="mb-3 space-y-1.5 text-xs">
                <div className="flex items-center justify-between gap-2">
                    <span>参考图 · {Math.max(0, markImages.length - 1)}/8 张</span>
                    <span className="opacity-70">{markImages.length > 1 ? "点击缩略图，将编号插入编辑要求" : "连接图片后可按编号引用"}</span>
                </div>
                {markImages.length > 0 && <div className="flex flex-wrap gap-1.5" aria-label="标记编辑图片">
                    {markImages.map((ref) => <button key={ref.nodeId} type="button" disabled={isRunning}
                        aria-label={`插入${ref.label}`} title={`${ref.label} · ${ref.title}`}
                        className="flex w-11 flex-col items-center gap-1 rounded-md hover:opacity-80 focus-visible:ring-2"
                        onMouseDown={event => event.preventDefault()} onClick={() => insertImageLabel(ref.label)}>
                        <img src={ref.previewUrl} alt="" className="size-11 rounded-md border object-contain"
                            style={{ background: theme.node.fill, borderColor: theme.node.stroke }} />
                        <span className="whitespace-nowrap font-medium">{ref.label}</span>
                    </button>)}
                </div>}
                {aPlusInputError && <p>{aPlusInputError}</p>}
            </div> : null}
            {!slots && !isMarkEdit && isXiaohaImage && isAPlusFeature(imageFeature) ? <p className="mb-2 text-xs" style={{ color: theme.node.text }}>
                {editor === "seedream_layers" ? "只拆分当前图片。可以留空自动识别，也可以指定需要分离的元素。" : aPlusRule?.hint}
                {!editor && aPlusRule && aPlusRule.max > 0 ? `已接入 ${inputImageCount} 张；可批量上传，素材会按选择顺序连入此节点。` : ""}
                {aPlusInputError ? <span className="mt-1 block">{aPlusInputError}</span> : null}
            </p> : null}
            {!editor && !slots && !isMarkEdit && isXiaohaImage && aPlusRule && aPlusRule.max > 0 && inputImageCount > 0 ? <div className="mb-2 flex max-h-32 flex-col gap-1 overflow-y-auto text-xs">
                {hasImageContent ? <span>1. 当前节点图片</span> : null}
                {mentionReferences.filter((reference) => reference.kind === "image" && reference.nodeId !== node.id).map((reference, index) => <span key={reference.nodeId} className="truncate" title={reference.title}>{index + 1 + Number(hasImageContent)}. {reference.title}</span>)}
            </div> : null}
            {sellingPoints && <div className="mb-2 space-y-1 text-xs">
                <div className="flex items-center gap-2">
                    <span>卖点顺序 · 从上到下</span>
                    <AutoComplete<string> aria-label="卖点展示顺序（从上到下）" className="min-w-0 flex-1" size="small"
                        disabled={isRunning} allowClear placeholder={SELLING_POINT_ORDERS[0]}
                        options={SELLING_POINT_ORDERS.map(value => ({ value }))}
                        value={node.metadata?.sellingPointOrder ?? SELLING_POINT_ORDERS[0]}
                        onChange={value => onConfigChange(node.id, { sellingPointOrder: (value || "").slice(0, 100) })} />
                </div>
                <p className="opacity-70">{embedded ? "选「按素材顺序」按编号排版，也可自定义，如尺寸 → 材质 → 佩戴效果。" : "可自定义，如“尺寸 → 材质 → 佩戴效果”。缺少依据的项目会跳过。"}</p>
            </div>}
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
                {isMarkEdit && markSource?.previewUrl ? <CanvasSeedreamMarkEditor key={seedreamSettings.markSource} dataUrl={markSource.previewUrl}
                    markTarget={inlineEditor?.target} scale={inlineEditor?.scale} stretch={node.metadata?.freeResize}
                    maxImageHeight={Math.max(150, Math.min(320, availableHeight * 0.65))}
                    settings={seedreamSettings} disabled={isRunning} onChange={updateSeedreamSettings} /> : null}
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
                ref={promptField}
                value={prompt}
                references={mentionReferences}
                onChange={updatePrompt}
                onSubmit={submit}
                containerClassName={embedded ? "min-h-16 flex-1" : undefined}
                className={`thin-scrollbar ${embedded ? "block h-full" : posterSlot || sellingPoints ? "h-14" : "h-24"} w-full resize-none rounded-xl border px-3 py-2 text-sm leading-5 outline-none`}
                style={{ background: theme.node.fill, borderColor: theme.node.stroke, color: theme.node.text }}
                placeholder={imageFeature === "seedream_layers" ? "拆分要求（选填）：例如将商品、标题和装饰分别拆成独立图层" : isMarkEdit ? (markImages.length > 1 ? "例如，将标记 1 里的商品换成参考图1中的款式。输入 @ 可选图。" : "填写整体编辑要求，已逐项填写时可留空") : promptPlaceholder(mode, hasInputImage, hasTextContent, imageFeature, imageFeatureOption.label, hasRequiredReference)}
            />

            <div className="mt-2 flex min-w-0 items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-2">
                    {!isXiaohaImage ? <CanvasPromptLibrary onSelect={updatePrompt} /> : embedded && connectedImageCount > 0 ? (
                        <button type="button" className="inline-flex h-8 items-center gap-1.5 rounded-lg px-2 text-xs font-medium hover:brightness-110"
                            style={{ background: theme.toolbar.activeBg, color: theme.toolbar.activeText }}
                            aria-expanded={inputsExpanded} aria-label={inputsExpanded ? "收起参考图" : "展开参考图"}
                            title={inputsExpanded ? "收起左侧参考图和输入连线，保留框内缩略图" : "在画布上显示参考图和输入连线"}
                            onClick={() => onConfigChange(node.id, { sellingInputsExpanded: !inputsExpanded })}>
                            {inputsExpanded ? <PanelLeftClose size={15} /> : <PanelLeftOpen size={15} />}
                            {inputsExpanded ? "收起参考图" : "展开参考图"}
                            <span className="tabular-nums opacity-70">· {connectedImageCount}</span>
                        </button>
                    ) : (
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
    if (mode === "image" && imageFeature === "a_plus_first_screen_selling_points") return "补充要求（选填），如将尺寸标在对应细节旁，沿用底稿配色";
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
