import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { App, Button, InputNumber } from "antd";
import { saveAs } from "file-saver";
import { Download, Minus, Plus } from "lucide-react";
import { LoadingRing } from "@/components/loading-ring";
import { canvasThemes } from "@/lib/canvas-theme";
import { composeSeedreamLayers, exportSeedreamLayer, exportSeedreamLayers, validateLayerDocument } from "@/lib/canvas/seedream-layer-project";
import { resolveImageUrl, uploadImage, type UploadedImage } from "@/services/image-storage";
import { useThemeStore } from "@/stores/use-theme-store";
import type { SeedreamLayerDocument, SeedreamLayerProject } from "@/types/canvas";

type Props = {
    nodeId: string;
    target?: HTMLDivElement | null;
    scale: number;
    stretch?: boolean;
    panelHeight: number;
    onFit: () => void;
    onZoom: (scale: number) => void;
    onNavigate: (view: { x: number; y: number; delta: number; dx: number; dy: number }) => void;
    project: SeedreamLayerProject;
    onSave: (image: UploadedImage, project: SeedreamLayerProject) => void;
    onClose: () => void;
};

export function CanvasSeedreamLayerEditor({ nodeId, target, scale, stretch, panelHeight, onFit, onZoom, onNavigate, project, onSave, onClose }: Props) {
    const { message } = App.useApp();
    const theme = canvasThemes[useThemeStore((state) => state.theme)];
    const frame = useRef<HTMLIFrameElement>(null);
    const [assets, setAssets] = useState<{ id: string; name: string; image: string }[]>([]);
    const [draft, setDraft] = useState(project.document);
    const [ready, setReady] = useState(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [tools, setTools] = useState<{ selected: string | null; canUndo: boolean; canRedo: boolean }>({ selected: null, canUndo: false, canRedo: false });
    const [browse, setBrowse] = useState(false);
    const [dimensions, setDimensions] = useState(false);
    const navigate = useRef(onNavigate);
    useEffect(() => { navigate.current = onNavigate; }, [onNavigate]);
    useEffect(() => { setDimensions(false); }, [tools.selected]);
    const command = (action: string, id = tools.selected, value?: number) => {
        frame.current?.contentWindow?.postMessage({ type: "xiaoha-layer:command", signature: nodeId, action, id, value }, window.location.origin);
    };
    const initialize = useCallback(() => {
        if (!assets.length) return;
        frame.current?.contentWindow?.postMessage({ type: "xiaoha-layer:render", disabled: busy, args: {
            signature: nodeId, document: project.document, original: project.original, assets, stretch,
            theme: { background: theme.canvas.background, panel: theme.node.panel, text: theme.node.text,
                muted: theme.node.muted, border: theme.toolbar.border, hover: theme.toolbar.itemHover,
                selected: theme.toolbar.activeBg, accent: theme.node.activeStroke },
        } }, window.location.origin);
    }, [assets, busy, nodeId, project, theme, stretch]);

    useEffect(() => {
        let active = true;
        Promise.all(project.assets.map(async (asset) => {
            const image = await resolveImageUrl(asset.storageKey);
            if (!image) throw new Error("图层素材无法读取，请重新打开画布");
            return { id: asset.id, name: asset.name, image };
        })).then((items) => { if (active) setAssets(items); })
            .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : "图层加载失败"); });
        return () => { active = false; };
    }, [project]);

    useEffect(() => {
        const receive = (event: MessageEvent) => {
            if (event.origin !== window.location.origin || event.source !== frame.current?.contentWindow || !event.data) return;
            if (event.data.type === "xiaoha-layer:ready") { initialize(); return; }
            if (event.data.signature !== nodeId) return;
            if (event.data.type === "xiaoha-layer:navigate" && frame.current) {
                const { x, y, delta, dx, dy } = event.data;
                const rect = frame.current.getBoundingClientRect();
                if ([x, y, delta, dx, dy].every(Number.isFinite)) navigate.current({ x: rect.left + x, y: rect.top + y, delta, dx, dy });
            }
            if (event.data.type === "xiaoha-layer:selection") {
                const { selected, canUndo, canRedo } = event.data;
                setTools({ selected, canUndo, canRedo });
            }
            if (event.data.type === "xiaoha-layer:notice") message.warning(event.data.message);
            if (event.data.type === "xiaoha-layer:loaded") setReady(true);
            if (event.data.type === "xiaoha-layer:error") { setReady(false); setError(event.data.message); }
            if (event.data.type === "xiaoha-layer:change" && !busy) {
                try { setDraft(validateLayerDocument(event.data.document as SeedreamLayerDocument, project.original)); }
                catch (reason) { setError(reason instanceof Error ? reason.message : "图层编辑无效"); }
            }
        };
        window.addEventListener("message", receive);
        initialize();
        return () => window.removeEventListener("message", receive);
    }, [initialize, nodeId, project.original, busy, message]);

    const save = async () => {
        setBusy(true);
        try {
            const image = await uploadImage(await composeSeedreamLayers(project, draft));
            onSave(image, { ...project, document: draft });
            message.success("已保存合成图，可将此节点连接到下一节点");
            onClose();
        } catch (reason) { message.error(reason instanceof Error ? reason.message : "保存失败，请重试"); }
        finally { setBusy(false); }
    };
    const download = async (format: "png" | "zip" | { id: string }) => {
        setBusy(true);
        try {
            if (typeof format === "object") {
                const { blob, filename } = await exportSeedreamLayer(project, draft, format.id);
                saveAs(blob, filename);
            } else if (format === "png") saveAs(await composeSeedreamLayers(project, draft), "图层画布.png");
            else saveAs(await exportSeedreamLayers(project, draft), "图层画布.zip");
        }
        catch (reason) { message.error(reason instanceof Error ? reason.message : "导出失败，请重试"); }
        finally { setBusy(false); }
    };

    const unavailable = !ready || !!error || busy;
    const selectedIndex = draft.layers.findIndex(item => item.id === tools.selected);
    const selected = draft.layers[selectedIndex];
    const assetById = new Map(assets.map(asset => [asset.id, asset]));
    const fixed = unavailable || selected?.locked;
    return <section role="region" aria-label="图层画布" data-canvas-no-zoom data-canvas-scroll
        className="space-y-3 overflow-y-auto overscroll-contain rounded-2xl border p-3 text-xs shadow-2xl"
        style={{ maxHeight: panelHeight, background: theme.toolbar.panel, borderColor: theme.toolbar.border, color: theme.node.text }}
        onMouseDown={e => e.stopPropagation()} onPointerDown={e => e.stopPropagation()} onWheel={e => e.stopPropagation()}>
        {target && createPortal(
            // Match the image box in screen pixels. Only the four resize handles extend outside it.
            <iframe ref={frame} title="图层编辑器" src={`${import.meta.env.BASE_URL}api/layer-editor/index.html?host=canvas&view=node`}
                className="absolute left-1/2 top-1/2 block max-w-none origin-top-left border-0"
                style={{ colorScheme: "normal", width: `calc(${scale * 100}% + 40px)`, height: `calc(${scale * 100}% + 40px)`,
                    transform: `scale(${1 / scale}) translate(-50%, -50%)` }} onLoad={initialize} />, target)}
        <div className="flex flex-wrap items-center gap-2">
            <strong className="text-sm">图层编辑</strong>
            <span style={{ color: theme.node.muted }}>{draft.width} × {draft.height} px</span>
            <div role="group" aria-label="整框缩放" className="ml-auto flex items-center gap-1">
                <Button size="small" aria-label="缩小画框" title="缩小画框" icon={<Minus size={14} />}
                    disabled={scale <= 0.05} onClick={() => onZoom(scale / 1.25)} />
                <span className="min-w-10 text-center tabular-nums" title="画布显示比例">{Math.round(scale * 100)}%</span>
                <Button size="small" aria-label="放大画框" title="放大画框" icon={<Plus size={14} />}
                    disabled={scale >= 5} onClick={() => onZoom(scale * 1.25)} />
                <Button size="small" type="text" style={{ color: theme.node.text }} onClick={onFit}>适应原图</Button>
            </div>
        </div>
        {error ? <p role="alert">{error}</p> : <p style={{ color: theme.node.muted }}>
            {ready ? "拖动蓝色外角缩放整框，紫色角点缩放单层。滚轮缩放，中键平移。" : "正在加载图层…"}
        </p>}
        <div className="flex flex-wrap gap-1.5">
            <Button size="small" aria-expanded={browse} disabled={unavailable} onClick={() => setBrowse(value => !value)}>图层列表 · {draft.layers.length}</Button>
            <Button size="small" disabled={unavailable || !tools.canUndo} onClick={() => command("undo")}>撤销</Button>
            <Button size="small" disabled={unavailable || !tools.canRedo} onClick={() => command("redo")}>重做</Button>
            <Button size="small" disabled={unavailable} onClick={() => command("reset")}>恢复原始排列</Button>
        </div>
        {browse && <div role="list" aria-label="图层列表" className="max-h-48 space-y-1 overflow-auto rounded-lg p-1" style={{ background: theme.node.fill }}>
            {[...draft.layers].reverse().map(item => {
                const asset = assetById.get(item.id);
                return <div key={item.id} role="listitem" data-layer-id={item.id} className="flex items-center gap-1 rounded-md p-1"
                    style={{ background: item === selected ? theme.toolbar.activeBg : undefined }}>
                    <button className="flex min-w-0 flex-1 cursor-pointer items-center gap-2" disabled={unavailable}
                        aria-label={`选择图层：${asset?.name}`} onClick={() => { command("select", item.id); setBrowse(false); }}>
                        <img className="size-8 shrink-0 rounded object-contain" src={asset?.image} alt="" />
                        <span className="truncate" style={{ opacity: item.visible ? 1 : 0.55 }}>{asset?.name}</span>
                    </button>
                    <Button size="small" type="text" style={{ color: theme.node.text }} disabled={unavailable} aria-label={`${item.visible ? "隐藏" : "显示"}图层：${asset?.name}`}
                        onClick={() => command("visible", item.id)}>{item.visible ? "隐藏" : "显示"}</Button>
                    <Button size="small" type="text" style={{ color: theme.node.text }} disabled={unavailable} aria-label={`${item.locked ? "解锁" : "锁定"}图层：${asset?.name}`}
                        onClick={() => command("locked", item.id)}>{item.locked ? "解锁" : "锁定"}</Button>
                    <Button size="small" type="text" style={{ color: theme.node.text }} disabled={unavailable} aria-label={`导出图层：${asset?.name}`}
                        title="导出单层 PNG" icon={<Download size={14} />} onClick={() => void download(item)}>导出</Button>
                </div>;
            })}
        </div>}
        {selected && <div role="group" aria-label="元素操作" className="space-y-2 rounded-xl border p-2"
            style={{ background: theme.node.fill, borderColor: theme.toolbar.border }}>
            <div className="truncate font-medium">{assetById.get(selected.id)?.name}{selected.locked && "（已锁定）"}</div>
            <div className="grid grid-cols-2 gap-1.5 min-[460px]:grid-cols-4">
                {([["up", "上移一层"], ["down", "下移一层"], ["front", "置顶"], ["back", "置底"]] as const).map(([action, label]) =>
                    <Button key={action} size="small" aria-label={label} onClick={() => command(action)}
                        disabled={fixed || (action === "up" || action === "front" ? selectedIndex === draft.layers.length - 1 : selectedIndex === 0)}>{label}</Button>)}
                <Button size="small" disabled={unavailable} onClick={() => command("visible")}>{selected.visible ? "隐藏" : "显示"}</Button>
                <Button size="small" disabled={unavailable} onClick={() => command("locked")}>{selected.locked ? "解锁" : "锁定"}</Button>
                <Button size="small" disabled={unavailable} aria-expanded={dimensions} onClick={() => setDimensions(value => !value)}>位置尺寸</Button>
                <Button size="small" type="primary" disabled={unavailable} title="仅导出当前图层，保留 PNG 透明背景"
                    onClick={() => void download(selected)}>导出单层</Button>
            </div>
            {dimensions && <div className="grid grid-cols-2 gap-2">
                {([["x", "X", "图层 X 坐标"], ["y", "Y", "图层 Y 坐标"], ["width", "宽", "图层宽度"], ["height", "高", "图层高度"]] as const).map(([key, label, name]) =>
                    <label key={key} className="flex items-center gap-2">{label}
                        <InputNumber size="small" className="min-w-0 flex-1" aria-label={name} disabled={fixed}
                            value={Number(selected[key].toFixed(2))} onChange={value => { if (value != null) command(key, selected.id, value); }} />
                    </label>)}
            </div>}
        </div>}
        <div className="flex flex-wrap justify-end gap-1.5 border-t pt-3" style={{ borderColor: theme.toolbar.border }}>
            <Button size="small" disabled={busy} onClick={onClose}>取消</Button>
            <Button size="small" disabled={unavailable} onClick={() => void download("zip")}>导出图层 ZIP</Button>
            <Button size="small" disabled={unavailable} onClick={() => void download("png")}>导出整图 PNG</Button>
            <Button size="small" type="primary" disabled={unavailable} icon={busy ? <LoadingRing size={14} /> : undefined} onClick={() => void save()}>保存到画布</Button>
        </div>
    </section>;
}
