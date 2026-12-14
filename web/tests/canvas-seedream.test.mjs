import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import test from "node:test";
import ts from "typescript";

const require = createRequire(import.meta.url);
function load(path, mocks = {}, globals = {}) {
    const source = readFileSync(new URL(path, import.meta.url), "utf8").replaceAll("import.meta.env.BASE_URL", JSON.stringify("/infinite-canvas/"));
    const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } });
    const exports = {};
    runInNewContext(outputText, { exports, require: (name) => mocks[name] || require(name), Blob, Uint8Array, URLSearchParams, fetch, ...globals });
    return exports;
}
const zip = load("../src/lib/zip.ts");
const sizes = load("../src/lib/canvas/canvas-node-size.ts");
function setup() {
    const images = [], draws = [], canvases = [];
    const storage = { uploadImage: async (blob) => {
        images.push(blob);
        return { url: `blob:${images.length}`, storageKey: `image:${images.length}`, width: 800, height: 600, mimeType: blob.type, bytes: blob.size };
    }, getImageBlob: async (key) => images[Number(key.split(":")[1]) - 1] };
    const tools = { ...load("../src/lib/canvas/seedream-tools.ts"), ...load("../src/lib/canvas/seedream-layer-project.ts", {
        "@/lib/zip": zip,
        "@/lib/canvas/canvas-node-size": sizes,
        "@/services/image-storage": storage,
    }, {
        createImageBitmap: async (blob) => ({ blob, close() {} }),
        document: { createElement: () => {
            const canvas = { getContext: () => ({ drawImage: (bitmap, ...geometry) => draws.push([images.indexOf(bitmap.blob), ...geometry]) }),
                toBlob: (callback) => callback(new Blob([JSON.stringify(draws)], { type: "image/png" })) };
            canvases.push(canvas); return canvas;
        } },
    }) };
    return { tools, images, draws, canvases, storage };
}

const encoded = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttAAAAABJRU5ErkJggg==";
const layerResult = () => ({ images: [encoded, encoded], layers: [{ z_index: 0 }, { z_index: 1, name: "商品", bounding_box: { absolute: [10, 20, 30, 40] }, text_recognition: { text: "新品" } }],
    layerDocument: { version: 1, width: 800, height: 600, layers: [
        { id: "layer-0", x: 0, y: 0, width: 800, height: 600, visible: true, locked: true },
        { id: "layer-1", x: 10, y: 20, width: 20, height: 20, visible: true, locked: false },
    ] } });
const template = { id: "pending", type: "image", position: { x: 500, y: 100 }, width: 300, height: 300,
    metadata: { imageFunction: "seedream_layers", references: ["image:original"], seedream: { maxImages: 30 }, status: "loading" } };

test("marks survive reload and are excluded when the first image is replaced or reordered", () => {
    const { tools } = setup();
    const saved = { markSource: "first:image:original", marks: [{ type: "arrow", points: [[100, 100], [700, 700]] }], regionNotes: { 0: "改为蓝色" }, size: "2K" };
    const restored = tools.seedreamSettingsForSource(JSON.parse(JSON.stringify(saved)), "first", "image:original");
    assert.equal(restored.marks.length, 1);
    assert.equal(tools.hasSeedreamEditInstructions("", restored), true);
    assert.equal(tools.hasSeedreamEditInstructions("", { ...restored, regionNotes: {} }), false);
    for (const [id, key] of [["second", "image:original"], ["first", "image:replacement"]]) {
        const next = tools.seedreamSettingsForSource(saved, id, key);
        assert.equal(next.marks.length, 0);
        assert.equal(Object.keys(next.regionNotes).length, 0);
        assert.equal(next.size, "2K");
    }
    assert.equal(saved.marks.length, 1);
    assert.equal(tools.hasSeedreamEditInstructions("修改已有红框", {}), true);
});

test("one editable composite node and ZIP retain original layers, geometry and retry settings", async () => {
    const { tools, images } = setup();
    const output = await tools.storeSeedreamLayerNode(layerResult(), template);
    assert.equal(output.id, "pending");
    assert.equal(output.metadata.status, "success");
    assert.equal(output.metadata.seedream.maxImages, 30);
    assert.equal(output.metadata.references[0], "image:original");
    assert.equal(output.position, template.position);
    assert.equal(output.metadata.storageKey, "image:3");
    const project = output.metadata.seedreamLayerProject;
    assert.equal(project.assets.length, 2);
    assert.equal(project.assets[1].name, "商品");
    const restored = JSON.parse(JSON.stringify(project));
    restored.document.layers[1].visible = false;
    const entries = await zip.readZip(await tools.exportSeedreamLayers(restored));
    const manifest = JSON.parse(await entries.get("canvas-layout.json").text());
    assert.deepEqual(manifest.assets[1].bounding_box.absolute, [10, 20, 30, 40]);
    assert.equal(manifest.assets[1].text_recognition.text, "新品");
    assert.equal(manifest.layers[1].visible, false);
    assert.ok(entries.has("edited.png"));
    assert.deepEqual(new Uint8Array(await entries.get("layers/01.png").arrayBuffer()), new Uint8Array(await images[1].arrayBuffer()));
    assert.equal(template.metadata.status, "loading");
    assert.equal(project.original.layers[1].visible, true);
});

test("compositing applies layer order, position, size and visibility at original canvas resolution", async () => {
    const { tools, draws, canvases } = setup();
    const output = await tools.storeSeedreamLayerNode(layerResult(), template);
    const project = JSON.parse(JSON.stringify(output.metadata.seedreamLayerProject));
    const moved = project.document.layers.pop();
    Object.assign(moved, { x: 35, y: -10, width: 40, height: 40 });
    project.document.layers.unshift(moved);
    draws.length = 0;
    await tools.composeSeedreamLayers(project);
    assert.deepEqual(draws, [[1, 35, -10, 40, 40], [0, 0, 0, 800, 600]]);
    project.document.layers[1].visible = false;
    draws.length = 0;
    await tools.composeSeedreamLayers(project);
    assert.deepEqual(draws, [[1, 35, -10, 40, 40]]);
    assert.equal(canvases.at(-1).width, 800);
    assert.equal(canvases.at(-1).height, 600);
});

test("saved composite is the downstream image while original layer assets remain independently editable", async () => {
    const { tools, storage } = setup();
    const node = await tools.storeSeedreamLayerNode(layerResult(), template);
    const project = JSON.parse(JSON.stringify(node.metadata.seedreamLayerProject));
    project.document.layers[1].visible = false;
    const saved = await storage.uploadImage(await tools.composeSeedreamLayers(project));
    node.metadata = { ...node.metadata, content: saved.url, storageKey: saved.storageKey, seedreamLayerProject: project };
    const mocks = { "@/types/canvas": load("../src/types/canvas.ts"), "@/lib/image-reference-prompt": {}, "@/lib/seedance-video": {}, "@/services/api/xiaoha": {} };
    mocks["@/lib/canvas/canvas-resource-references"] = load("../src/lib/canvas/canvas-resource-references.ts", mocks);
    const { buildNodeGenerationInputs } = load("../src/components/canvas/canvas-node-generation.ts", mocks);
    const inputs = buildNodeGenerationInputs("next", [node, { id: "next", type: "image" }], [{ fromNodeId: node.id, toNodeId: "next" }]);
    assert.equal(inputs.length, 1);
    assert.equal(inputs[0].image.storageKey, saved.storageKey);
    assert.equal(inputs[0].image.dataUrl, saved.url);
    assert.equal(project.assets[1].storageKey, "image:2");
    assert.equal(project.original.layers[1].visible, true);
});

test("canceled or incomplete layer results do not become successful nodes", async () => {
    const { tools, images } = setup();
    await assert.rejects(tools.storeSeedreamLayerNode({ images: ["one"] }, {}), /图层信息不完整/);
    const controller = new AbortController();
    controller.abort();
    await assert.rejects(tools.storeSeedreamLayerNode(layerResult(), template, controller.signal), /abort/i);
    assert.equal(images.length, 0);
    const output = await tools.storeSeedreamLayerNode(layerResult(), template);
    const project = output.metadata.seedreamLayerProject;
    for (const change of [doc => doc.layers[1].width = 0, doc => doc.layers[1].id = "layer-0", doc => doc.width = 10000, doc => doc.layers[1].visible = "false"]) {
        const doc = JSON.parse(JSON.stringify(project.document)); change(doc);
        await assert.rejects(tools.composeSeedreamLayers(project, doc), /无效/);
    }
});

test("A+ poster starter keeps its own slots without changing ordinary poster or result nodes", () => {
    const workspace = load("../src/lib/canvas/workspace.ts", {}, { window: { location: { search: "?workspace=a_plus" } } });
    const api = load("../src/services/api/xiaoha.ts", { "@/lib/canvas/workspace": workspace, "@/services/image-storage": {} });
    const node = { id: workspace.POSTER_FUSION_ID, metadata: { imageFunction: "poster_fusion" } };
    const slots = workspace.getStarterSlots(node);
    assert.equal(slots.base, "主体海报");
    assert.equal(slots.references, "参考图");
    assert.equal(slots.max, api.getAPlusImageInputRule("poster_fusion").max - 1);
    assert.equal(api.getXiaohaImageFeatureOption("poster_fusion", node.id).label, "海报融合");
    assert.equal(api.getXiaohaImageFeatureOption("poster_fusion").label, "首屏定向参考");
    assert.equal(workspace.getStarterSlots({ ...node, id: "normal" }), undefined);
    assert.equal(workspace.getStarterSlots({ id: "result", metadata: { ...node.metadata, generationType: "edit" } }), undefined);
});

test("A+ requests include mark and layer settings and reject invalid image counts before fetch", async () => {
    const calls = [];
    const api = load("../src/services/api/xiaoha.ts", {
        "@/lib/canvas/workspace": { isAPlusWorkspace: true },
        "@/services/image-storage": { imageToDataUrl: async (image) => image.dataUrl },
    }, {
        window: { location: { search: "?auth_user=tester&auth_token=test-token" } },
        fetch: async (url, options) => { calls.push({ url, ...JSON.parse(options.body) }); return { ok: true, json: async () => ({ success: true, images: ["output"], layers: [{ z_index: 0 }] }) }; },
    });
    const references = [{ id: "first", dataUrl: "source" }];
    const settings = { marks: [{ type: "point", points: [[100, 100]] }], regionNotes: { 0: "替换商品" }, size: "1K" };
    await api.requestXiaohaAPlusFeature(references, "seedream_mark_edit", "", undefined, "seedream-5-5", undefined, undefined, settings);
    assert.deepEqual(calls[0].seedream, settings);
    assert.equal(calls[0].images[0], "source");
    assert.match(calls[0].url, /auth_user=tester/);
    const layers = await api.requestXiaohaAPlusFeature(references, "seedream_layers", "", undefined, undefined, undefined, undefined, { maxImages: 100 });
    assert.equal(layers.layers[0].z_index, 0);
    assert.equal(calls[1].seedream.maxImages, 100);
    await assert.rejects(api.requestXiaohaAPlusFeature([...references, ...references], "seedream_layers", ""), /需要 1 张/);
    await assert.rejects(api.requestXiaohaAPlusFeature(Array(10).fill(references[0]), "seedream_mark_edit", "edit"), /需要 1–9 张/);
    assert.equal(calls.length, 2);
    const selections = [["产品"], ["文案", "模特"], ["模特", "文字风格"]];
    const inputs = [...references, { id: "second", dataUrl: "copy" }, { id: "third", dataUrl: "style" }];
    await api.requestXiaohaAPlusFeature(inputs, "poster_fusion", "", undefined, api.DEFAULT_MODEL_HD_METHOD,
        undefined, 100, undefined, selections);
    assert.equal(calls[2].method, "nano-banana-3");
    assert.deepEqual(calls[2].posterFusionSelections, selections);
    assert.deepEqual(calls[2].images, ["source", "copy", "style"]);
});
