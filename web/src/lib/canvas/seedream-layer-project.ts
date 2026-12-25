import { createZip } from "@/lib/zip";
import { fitNodeSize } from "@/lib/canvas/canvas-node-size";
import { getImageBlob, uploadImage } from "@/services/image-storage";
import type { CanvasNodeData, SeedreamLayer, SeedreamLayerDocument, SeedreamLayerProject } from "@/types/canvas";

export function validateLayerDocument(layout: SeedreamLayerDocument, original: SeedreamLayerDocument) {
    const ids = new Set(original.layers.map((item) => item.id));
    if (!layout || layout.version !== 1 || layout.width !== original.width || layout.height !== original.height ||
        !Number.isInteger(layout.width) || !Number.isInteger(layout.height) || layout.width < 1 || layout.height < 1 || layout.width * layout.height > 36000000 ||
        !Array.isArray(layout.layers) || layout.layers.length !== ids.size || new Set(layout.layers.map((item) => item?.id)).size !== ids.size ||
        layout.layers.some((item) => !item || !ids.has(item.id) || typeof item.visible !== "boolean" || typeof item.locked !== "boolean" ||
            ![item.x, item.y, item.width, item.height].every(Number.isFinite) || Math.abs(item.x) > 32000 || Math.abs(item.y) > 32000 ||
            item.width < 1 || item.height < 1 || item.width > 16000 || item.height > 16000 || item.width * item.height > 36000000)) {
        throw new Error("图层位置、尺寸或层级信息无效");
    }
    return layout;
}

async function layerBlob(storageKey: string) {
    const blob = await getImageBlob(storageKey);
    if (!blob) throw new Error("图层素材无法读取，请重新打开画布");
    return blob;
}

export async function composeSeedreamLayers(project: SeedreamLayerProject, layout = project.document, signal?: AbortSignal) {
    validateLayerDocument(layout, project.original);
    return renderLayerPng(project, layout, signal);
}

export async function exportSeedreamLayer(project: SeedreamLayerProject, layout: SeedreamLayerDocument, id: string) {
    validateLayerDocument(layout, project.original);
    const item = layout.layers.find(layer => layer.id === id);
    const asset = project.assets.find(layer => layer.id === id);
    if (!item || !asset) throw new Error("找不到要导出的图层");
    // A single layer owns its full bounds, including pixels outside the composite.
    const width = Math.round(item.width), height = Math.round(item.height);
    const blob = await renderLayerPng(project, {
        ...layout, width, height,
        layers: [{ ...item, x: 0, y: 0, width, height, visible: true }],
    });
    const name = Array.from(asset.name.replace(/[\\/:*?"<>|\x00-\x1f]/g, "_").trim()).slice(0, 48).join("");
    return { blob, filename: `图层${asset.layer.z_index}${name ? "-" + name : ""}.png` };
}

async function renderLayerPng(project: SeedreamLayerProject, layout: SeedreamLayerDocument, signal?: AbortSignal) {
    const canvas = document.createElement("canvas");
    canvas.width = layout.width; canvas.height = layout.height;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("当前浏览器无法合成图层");
    context.imageSmoothingQuality = "high";
    const assets = new Map(project.assets.map((asset) => [asset.id, asset]));
    for (const item of layout.layers) {
        signal?.throwIfAborted();
        if (!item.visible) continue;
        const asset = assets.get(item.id);
        if (!asset) throw new Error("图层素材缺失");
        const image = await createImageBitmap(await layerBlob(asset.storageKey));
        try { context.drawImage(image, item.x, item.y, item.width, item.height); }
        finally { image.close(); }
    }
    signal?.throwIfAborted();
    return new Promise<Blob>((resolve, reject) => canvas.toBlob((blob) => blob ? resolve(blob) : reject(new Error("合成图片失败")), "image/png"));
}

export async function storeSeedreamLayerNode(result: { images: string[]; layers?: SeedreamLayer[]; layerDocument?: SeedreamLayerDocument }, template: CanvasNodeData, signal?: AbortSignal): Promise<CanvasNodeData> {
    const original = result.layerDocument;
    if (!original || !result.layers?.length || result.layers.length !== result.images.length ||
        new Set(result.layers.map((layer) => layer.z_index)).size !== result.layers.length ||
        original.layers.length !== result.layers.length || original.layers.some((item) => !result.layers!.some((layer) => item.id === `layer-${layer.z_index}`))) {
        throw new Error("图层信息不完整，请重新拆分");
    }
    validateLayerDocument(original, original);
    const assets: SeedreamLayerProject["assets"] = [];
    for (const [index, layer] of result.layers.entries()) {
        signal?.throwIfAborted();
        const image = await uploadImage(await (await fetch(result.images[index], { signal })).blob());
        assets.push({ id: `layer-${layer.z_index}`, name: layer.name || (layer.z_index === 0 ? "底图" : `图层 ${layer.z_index}`), storageKey: image.storageKey, layer });
    }
    const project = { assets, original, document: original };
    const image = await uploadImage(await composeSeedreamLayers(project, original, signal));
    signal?.throwIfAborted();
    return { ...template, title: "图层画布", ...fitNodeSize(image.width, image.height, template.width, template.height),
        metadata: { ...template.metadata, content: image.url, storageKey: image.storageKey, mimeType: image.mimeType, bytes: image.bytes,
            naturalWidth: image.width, naturalHeight: image.height, status: "success", errorDetails: undefined, seedreamLayerProject: project } };
}

export async function exportSeedreamLayers(project: SeedreamLayerProject, layout = project.document) {
    const files: { name: string; data: BlobPart }[] = [];
    const assets = [];
    for (const asset of project.assets) {
        const blob = await layerBlob(asset.storageKey);
        const file = `layers/${String(asset.layer.z_index).padStart(2, "0")}.${blob.type.includes("jpeg") ? "jpg" : "png"}`;
        files.push({ name: file, data: blob });
        assets.push({ ...asset.layer, id: asset.id, name: asset.name, file });
    }
    files.push({ name: "canvas-layout.json", data: JSON.stringify({ ...layout, assets }, null, 2) },
        { name: "edited.png", data: await composeSeedreamLayers(project, layout) });
    return createZip(files);
}
