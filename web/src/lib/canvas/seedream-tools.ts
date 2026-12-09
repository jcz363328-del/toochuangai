import { nanoid } from "nanoid";
import { createZip } from "@/lib/zip";
import { fitNodeSize } from "@/lib/canvas/canvas-node-size";
import { uploadImage } from "@/services/image-storage";
import { uploadMediaFile } from "@/services/file-storage";
import type { CanvasNodeData, CanvasSeedreamSettings, SeedreamLayer } from "@/types/canvas";

export function seedreamSettingsForSource(settings: CanvasSeedreamSettings | undefined, id: string, storageKey?: string): CanvasSeedreamSettings {
    const markSource = `${id}:${storageKey || ""}`;
    const matches = settings?.markSource === markSource;
    return { ...settings, markSource, marks: matches ? settings?.marks || [] : [], regionNotes: matches ? settings?.regionNotes || {} : {} };
}

export function hasSeedreamEditInstructions(prompt: string, settings: CanvasSeedreamSettings) {
    return Boolean(prompt.trim() || settings.marks?.length && settings.marks.every((_, index) => settings.regionNotes?.[String(index)]?.trim()));
}

export async function storeSeedreamLayerNodes(result: { images: string[]; layers?: SeedreamLayer[] }, template: CanvasNodeData, signal?: AbortSignal) {
    if (!result.layers?.length || result.layers.length !== result.images.length) throw new Error("图层信息不完整，请重新拆分");
    const nodes: CanvasNodeData[] = [];
    const files: { name: string; data: BlobPart }[] = [];
    const manifest: SeedreamLayer[] = [];
    for (const [index, layer] of result.layers.entries()) {
        signal?.throwIfAborted();
        const blob = await (await fetch(result.images[index], { signal })).blob();
        const image = await uploadImage(blob);
        const size = fitNodeSize(image.width, image.height, template.width, template.height);
        const name = `layers/${String(layer.z_index).padStart(2, "0")}.${image.mimeType.includes("jpeg") ? "jpg" : "png"}`;
        files.push({ name, data: blob });
        manifest.push({ ...layer, file_name: name });
        nodes.push({
            ...template, id: index === 0 ? template.id : nanoid(),
            title: layer.z_index === 0 ? "底图 · 图层分离" : `图层 ${layer.z_index} · ${layer.name || "透明素材"}`,
            position: { x: template.position.x + index % 3 * (template.width + 64), y: template.position.y + Math.floor(index / 3) * (template.height + 72) },
            ...size,
            metadata: { ...template.metadata, content: image.url, storageKey: image.storageKey, mimeType: image.mimeType, bytes: image.bytes,
                naturalWidth: image.width, naturalHeight: image.height, status: "success", errorDetails: undefined, seedreamLayer: layer },
        });
    }
    const archive = await uploadMediaFile(await createZip([{ name: "manifest.json", data: JSON.stringify({ layers: manifest }, null, 2) }, ...files]), "seedream-layers");
    signal?.throwIfAborted();
    return nodes.map((node) => ({ ...node, metadata: { ...node.metadata, seedreamLayerArchive: { storageKey: archive.storageKey } } }));
}
