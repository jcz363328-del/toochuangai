import { useCallback, useEffect, useRef, useState } from "react";
import { App, Button, Modal } from "antd";
import { saveAs } from "file-saver";
import { LoadingRing } from "@/components/loading-ring";
import { canvasThemes } from "@/lib/canvas-theme";
import { composeSeedreamLayers, exportSeedreamLayers, validateLayerDocument } from "@/lib/canvas/seedream-layer-project";
import { resolveImageUrl, uploadImage, type UploadedImage } from "@/services/image-storage";
import { useThemeStore } from "@/stores/use-theme-store";
import type { SeedreamLayerDocument, SeedreamLayerProject } from "@/types/canvas";

type Props = {
    nodeId: string;
    project: SeedreamLayerProject;
    onSave: (image: UploadedImage, project: SeedreamLayerProject) => void;
    onClose: () => void;
};

export function CanvasSeedreamLayerEditor({ nodeId, project, onSave, onClose }: Props) {
    const { message } = App.useApp();
    const theme = canvasThemes[useThemeStore((state) => state.theme)];
    const frame = useRef<HTMLIFrameElement>(null);
    const [assets, setAssets] = useState<{ id: string; name: string; image: string }[]>([]);
    const [draft, setDraft] = useState(project.document);
    const [ready, setReady] = useState(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const initialize = useCallback(() => {
        if (!assets.length) return;
        frame.current?.contentWindow?.postMessage({ type: "xiaoha-layer:render", disabled: busy, args: {
            signature: nodeId, document: project.document, original: project.original, assets,
            theme: { background: theme.canvas.background, panel: theme.node.panel, text: theme.node.text,
                muted: theme.node.muted, border: theme.toolbar.border, hover: theme.toolbar.itemHover,
                selected: theme.toolbar.activeBg, accent: theme.node.activeStroke },
        } }, window.location.origin);
    }, [assets, busy, nodeId, project, theme]);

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
    }, [initialize, nodeId, project.original, busy]);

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
    const download = async () => {
        setBusy(true);
        try { saveAs(await exportSeedreamLayers(project, draft), "图层画布.zip"); }
        catch (reason) { message.error(reason instanceof Error ? reason.message : "导出失败，请重试"); }
        finally { setBusy(false); }
    };

    return <Modal open title="图层画布" width="min(1280px, 96vw)" centered
        mask={{ closable: false }} keyboard={!busy} closable={!busy} onCancel={onClose}
        styles={{ body: { padding: 0 }, container: { background: theme.node.panel }, header: { background: theme.node.panel } }}
        footer={<div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs" style={{ color: theme.node.muted }}>保存后更新此节点的合成图，可连入下一节点；图层仍可再次编辑。</span>
            <div className="flex gap-2">
                <Button disabled={busy} onClick={onClose}>取消</Button>
                <Button disabled={!ready || !!error || busy} onClick={() => void download()}>导出图层 ZIP</Button>
                <Button type="primary" disabled={!ready || !!error || busy} icon={busy ? <LoadingRing size={14} /> : undefined} onClick={() => void save()}>保存到画布</Button>
            </div>
        </div>}>
        {error ? <p role="alert" className="py-3" style={{ color: theme.node.text }}>{error}</p> : null}
        <iframe ref={frame} title="图层编辑器" src={`${import.meta.env.BASE_URL}api/layer-editor/index.html?host=canvas`}
            className="block w-full border-0" style={{ height: "min(72vh, 780px)" }} onLoad={initialize} />
    </Modal>;
}
