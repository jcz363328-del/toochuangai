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
    const images = [], archives = [];
    const tools = load("../src/lib/canvas/seedream-tools.ts", {
        nanoid: { nanoid: () => `node-${images.length}` },
        "@/lib/zip": zip,
        "@/lib/canvas/canvas-node-size": sizes,
        "@/services/image-storage": { uploadImage: async (blob) => {
            images.push(blob);
            return { url: `blob:${images.length}`, storageKey: `image:${images.length}`, width: 800, height: 600, mimeType: blob.type, bytes: blob.size };
        } },
        "@/services/file-storage": { uploadMediaFile: async (blob) => { archives.push(blob); return { storageKey: "seedream-layers:archive" }; } },
    });
    return { tools, images, archives };
}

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

test("all layer nodes and downloaded ZIP preserve original bytes, metadata and retry settings", async () => {
    const { tools, images, archives } = setup();
    const encoded = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttAAAAABJRU5ErkJggg==";
    const layers = [{ z_index: 0 }, { z_index: 1, name: "商品", bounding_box: { absolute: [10, 20, 30, 40] }, text_recognition: { text: "新品" } }];
    const template = { id: "pending", type: "image", position: { x: 500, y: 100 }, width: 300, height: 300,
        metadata: { imageFunction: "seedream_layers", references: ["image:original"], seedream: { maxImages: 30 }, status: "loading" } };
    const outputs = await tools.storeSeedreamLayerNodes({ images: [encoded, encoded], layers }, template);
    assert.equal(outputs.length, 2);
    assert.equal(outputs[0].id, "pending");
    assert.notEqual(outputs[1].id, "pending");
    assert.equal(outputs[1].metadata.seedreamLayer.name, "商品");
    assert.equal(outputs[1].metadata.status, "success");
    assert.equal(outputs[1].metadata.seedream.maxImages, 30);
    assert.equal(outputs[1].metadata.references[0], "image:original");
    assert.equal(outputs[1].metadata.seedreamLayerArchive.storageKey, "seedream-layers:archive");
    assert.ok(outputs[1].position.x > outputs[0].position.x + outputs[0].width);
    const entries = await zip.readZip(archives[0]);
    const manifest = JSON.parse(await entries.get("manifest.json").text());
    assert.deepEqual(manifest.layers[1].bounding_box.absolute, [10, 20, 30, 40]);
    assert.equal(manifest.layers[1].text_recognition.text, "新品");
    assert.deepEqual(new Uint8Array(await entries.get("layers/01.png").arrayBuffer()), new Uint8Array(await images[1].arrayBuffer()));
    assert.equal(template.metadata.status, "loading");
});

test("canceled or incomplete layer results do not become successful nodes", async () => {
    const { tools, images } = setup();
    await assert.rejects(tools.storeSeedreamLayerNodes({ images: ["one"] }, {}), /图层信息不完整/);
    const controller = new AbortController();
    controller.abort();
    await assert.rejects(tools.storeSeedreamLayerNodes({ images: ["one"], layers: [{ z_index: 0 }] }, {}, controller.signal), /abort/i);
    assert.equal(images.length, 0);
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
});
