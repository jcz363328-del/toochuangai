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

test("single PNG uses the edited layer's full bounds even when locked, hidden or outside the frame", async () => {
    const { tools, draws, canvases } = setup();
    const output = await tools.storeSeedreamLayerNode(layerResult(), template);
    const project = output.metadata.seedreamLayerProject;
    project.assets[1].name = "商品/细节:" + "很长的说明".repeat(50);
    const draft = structuredClone(project.document);
    const item = draft.layers.pop();
    Object.assign(item, { x: -50, y: 600, width: 83.6, height: 70.3, visible: false, locked: true });
    draft.layers.unshift(item);
    const before = structuredClone(draft);
    draws.length = 0;
    const { blob, filename } = await tools.exportSeedreamLayer(project, draft, item.id);
    assert.equal(blob.type, "image/png");
    assert.match(filename, /^图层1-商品_细节_.*\.png$/);
    assert.ok(Buffer.byteLength(filename) < 255);
    assert.deepEqual([canvases.at(-1).width, canvases.at(-1).height], [84, 70]);
    assert.deepEqual(draws, [[1, 0, 0, 84, 70]]);
    assert.deepEqual(draft, before);
    await assert.rejects(tools.exportSeedreamLayer(project, draft, "missing"), /找不到/);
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

test("mark edit numbers both directions in connection order and excludes derived images", () => {
    const resources = load("../src/lib/canvas/canvas-resource-references.ts", {
        "@/types/canvas": load("../src/types/canvas.ts"),
        "@/lib/image-reference-prompt": load("../src/lib/image-reference-prompt.ts"), "@/lib/seedance-video": {},
    });
    const nodes = ["edit", "a", "b", "result", "crop"].map(id => ({ id, type: "image", metadata: { content: id } }));
    nodes[0].metadata.imageFunction = "seedream_mark_edit";
    nodes[3].metadata.generationType = "edit";
    const links = [
        { fromNodeId: "edit", toNodeId: "b" },
        { fromNodeId: "a", toNodeId: "edit" },
        { fromNodeId: "b", toNodeId: "edit" },
        { fromNodeId: "edit", toNodeId: "result" },
        { fromNodeId: "edit", toNodeId: "crop", isOutput: true },
    ];
    const labels = () => Array.from(resources.buildNodeMentionReferences(nodes[0], nodes, links), item => [item.id, item.label]);
    const inputs = () => Array.from(resources.getGenerationResourceNodes("edit", nodes, links), item => item.id);
    assert.deepEqual(labels(), [["edit", "原图"], ["b", "参考图1"], ["a", "参考图2"]]);
    assert.deepEqual(inputs(), ["b", "a"]);
    links[3].isOutput = false;
    assert.deepEqual(inputs(), ["b", "a", "result"]);
    links[3].isOutput = true;
    delete nodes[0].metadata.content;
    assert.deepEqual(labels(), [["b", "原图"], ["a", "参考图1"]]);
    links.splice(0, 1);
    assert.deepEqual(labels(), [["a", "原图"], ["b", "参考图1"]]);
    nodes[0].metadata.imageFunction = "a_plus_reference_lab";
    links.splice(1, 1);
    assert.deepEqual(inputs(), ["a"]);
    assert.deepEqual(labels(), [["a", "图片1"]]);
});

test("retired tools cannot be selected in either workspace or silently run another feature", () => {
    for (const isAPlusWorkspace of [true, false]) {
        const api = load("../src/services/api/xiaoha.ts", {
            "@/lib/canvas/workspace": { isAPlusWorkspace }, "@/services/image-storage": {},
        });
        const options = api.workspaceImageFeatureOptions.map(item => item.value);
        assert.equal(api.DEFAULT_XIAOHA_IMAGE_FEATURE, isAPlusWorkspace ? "a_plus_reference_lab" : "modelHd");
        assert.ok(options.includes(api.DEFAULT_XIAOHA_IMAGE_FEATURE));
        assert.ok(options.includes("a_plus_first_screen_selling_points"));
        for (const key of ["hero_free_fusion", "main_image_a_plus", "amazon_a_plus"]) {
            assert.equal(options.includes(key), false);
            assert.equal(api.isAPlusFeature(key), false);
            assert.equal(api.getXiaohaImageFeatureOption(key).unavailable, true);
        }
    }
});

test("coordinate editing accepts points and opposite corners in the model's 0–999 coordinate space", () => {
    const {coordinateMark} = load("../src/lib/canvas/seedream-tools.ts");
    assert.equal(JSON.stringify(coordinateMark("0，999")), '{"type":"point","points":[[0,999]]}');
    assert.equal(JSON.stringify(coordinateMark("480 301 65 90")), '{"type":"rect","points":[[65,90],[480,301]]}');
    for (const bad of ["", "-1,0", "998,1000", "1.5,2", "3,4,5", "10,20,10,40", "1,,2"]) assert.equal(coordinateMark(bad), undefined);
});

test("A+ cards reserve room for each other's controls, saved positions and generated images", () => {
    const layout = load("../src/lib/canvas/workspace.ts", {}, { window: { location: { search: "?workspace=a_plus" } } });
    const legacy = [0, 1, 2, 3].map(i => ({ id: String(i), width: 340, height: 240, position: { x: 50 - 32 * i, y: 90 + i * 360 } }));
    const moved = layout.separateStackedStarters(legacy, []);
    assert.equal(moved.size, 3);
    const tools = legacy.map(item => moved.get(item.id) ?? item);
    assert.equal(layout.separateStackedStarters(tools, []).size, 0);
    for (const [i, tool] of tools.entries()) {
        for (const before of tools.slice(0, i)) {
            assert.ok(Math.abs(tool.position.x - before.position.x) > layout.STARTER_PANEL_WIDTH ||
                tool.position.y > before.position.y + before.height + layout.STARTER_PANEL_HEIGHT);
        }
    }
    const generated = { width: 340, height: 240, position: { x: 486, y: 90 } };
    const free = layout.freeRowPosition(generated, tools, tools);
    assert.ok(free.x > tools[1].position.x + tools[1].width);
    const manual = legacy.map((item, i) => ({ ...item, position: { x: i * 510, y: i * 50 } }));
    assert.equal(layout.separateStackedStarters(manual, []).size, 0);
});

test("overview keeps distant nodes and A+ tool forms inside the visible area", () => {
    const layout = load("../src/lib/canvas/workspace.ts", {}, { window: { location: { search: "?workspace=a_plus" } } });
    const tool = { position: { x: -1180, y: 1050 }, width: 300, height: 200 };
    const image = { position: { x: 3200, y: -1800 }, width: 480, height: 180 };
    const view = layout.overviewViewport([tool, image], [tool], 1024, 768);
    assert.ok(view.k > 0.05 && view.k < 1);
    assert.ok(view.x + (tool.position.x - 52) * view.k >= 87);
    assert.ok(view.y + (tool.position.y + tool.height + layout.STARTER_PANEL_HEIGHT) * view.k <= 673);
    assert.ok(view.x + (image.position.x + image.width) * view.k <= 1001);
    assert.ok(view.y + image.position.y * view.k >= 107);
    const empty = layout.overviewViewport([], [], 1024, 768);
    assert.equal(empty.k, 1);
    assert.equal(empty.x, 512);
    assert.equal(empty.y, 384);
});

test("selling forms fit the node once, and their output images keep their original bounds", () => {
    const layout = load("../src/lib/canvas/workspace.ts", {}, { window: { location: { search: "?workspace=a_plus" } } });
    const node = { id: "copy", type: "image", width: 340, height: 140, position: { x: 100, y: 20 },
        metadata: { imageFunction: "a_plus_first_screen_selling_points", prompt: "蓝色", sellingPointOrder: "按素材顺序" } };
    const copy = layout.fitSellingFrame(node);
    assert.equal(copy.position.x + copy.width / 2, node.position.x + node.width / 2);
    assert.equal(copy.position.y, node.position.y);
    assert.equal(copy.metadata, node.metadata);
    assert.ok(copy.height > node.height && copy.width > node.width);
    assert.equal(layout.fitSellingFrame(copy), copy);
    assert.equal(layout.getStarterSlots(copy).references, "卖点素材");
    const tool = layout.fitSellingFrame({ ...node, id: layout.WORKFLOW_START_ID });
    assert.equal(layout.getStarterSlots(tool).base, "首屏底稿");
    const below = { ...node, position: { x: 100, y: tool.position.y + tool.height + 64 } };
    assert.equal(layout.freeRowPosition(below, [tool], [tool]).x, below.position.x);
    for (const data of [{ generationType: "edit", status: "loading" }, { generationType: "edit", status: "error" },
        { content: "blob:result" }, { storageKey: "stored" }, { imageFunction: "poster_fusion" }]) {
        const other = { ...node, metadata: { ...node.metadata, ...data } };
        assert.equal(layout.fitSellingFrame(other), other);
    }
});

test("folding reference images is local to each selling frame and leaves generation inputs intact", () => {
    const layout = load("../src/lib/canvas/workspace.ts", {}, { window: { location: { search: "?workspace=a_plus" } } });
    const resources = load("../src/lib/canvas/canvas-resource-references.ts", {
        "@/types/canvas": load("../src/types/canvas.ts"),
        "@/lib/image-reference-prompt": load("../src/lib/image-reference-prompt.ts"), "@/lib/seedance-video": {},
    });
    const tool = { id: layout.WORKFLOW_START_ID, type: "image", metadata: { imageFunction: "a_plus_first_screen_selling_points" } };
    const copy = { ...tool, id: "copy", metadata: { ...tool.metadata } };
    const nodes = [tool, copy, ...["base", "material", "shared", "result"].map(id => ({ id, type: "image", metadata: { content: id } }))];
    const edges = [["base",copy.id], ["material",copy.id], ["shared",copy.id], ["shared",tool.id], [copy.id,"result"]]
        .map(([fromNodeId,toNodeId],i) => ({ id: String(i), fromNodeId, toNodeId, isOutput: i === 4 }));
    const visibility = () => layout.canvasInputVisibility(nodes, edges, new Set([tool.id]));
    const inputs = () => Array.from(resources.getGenerationResourceNodes(copy.id, nodes, edges), node => node.id);
    const before = JSON.stringify(edges);
    let view = visibility();
    assert.deepEqual([...view.hiddenInputs], ["base","material","shared"]);
    assert.equal(view.internalInputs.has("material"), false);
    assert.equal(view.hiddenLinks.has(edges[4]), false);
    assert.deepEqual(inputs(), ["base", "material", "shared"]);
    tool.metadata.sellingInputsExpanded = true;
    view = visibility();
    assert.deepEqual([...view.hiddenInputs], ["base","material"]);
    assert.equal(view.hiddenLinks.has(edges[2]), true);
    assert.equal(view.hiddenLinks.has(edges[3]), false);
    copy.metadata.sellingInputsExpanded = true;
    view = visibility();
    assert.equal(view.hiddenInputs.size + view.hiddenLinks.size, 0);
    assert.deepEqual(inputs(), ["base", "material", "shared"]);
    assert.equal(JSON.stringify(edges), before);
});

test("folding keeps other workflows, upstream results, grouped sources and text visible", () => {
    const layout = load("../src/lib/canvas/workspace.ts", {}, { window: { location: { search: "?workspace=a_plus" } } });
    const nodes = ["origin","result","shared","grouped","posterInput","other","poster"].map(id => ({
        id, type: "image", metadata: { content: id, groupId: id === "grouped" ? "g" : undefined }
    }));
    nodes.push({ id: "copy", type: "image", metadata: { imageFunction: "a_plus_first_screen_selling_points" } }, { id: "text", type: "text" });
    const edges = [["origin","result"], ["result","copy"], ["shared","other"], ["shared","copy"],
        ["grouped","copy"], ["posterInput","poster"], ["text","copy"]].map(([fromNodeId,toNodeId]) => ({fromNodeId,toNodeId}));
    const view = layout.canvasInputVisibility(nodes, edges, new Set(["poster"]));
    assert.deepEqual([...view.hiddenInputs], ["posterInput"]);
    assert.deepEqual([...view.hiddenLinks], [edges[1],edges[3],edges[4]]);
});

test("selling drag sorts only the materials and keeps previews, labels and request images in sync", async () => {
    const feature = "a_plus_first_screen_selling_points";
    const mocks = { "@/types/canvas": load("../src/types/canvas.ts"), "@/lib/image-reference-prompt": load("../src/lib/image-reference-prompt.ts"),
        "@/lib/seedance-video": {}, "@/services/api/xiaoha": {} };
    const resources = load("../src/lib/canvas/canvas-resource-references.ts", mocks);
    mocks["@/lib/canvas/canvas-resource-references"] = resources;
    const { buildNodeGenerationInputs } = load("../src/components/canvas/canvas-node-generation.ts", mocks);
    const tool = { id: "copy", type: "image", metadata: { imageFunction: feature, sellingBaseId: "base" } };
    const nodes = [tool, ...["a", "b", "c", "base", "result"].map(id => ({ id, type: "image", metadata: { content: id } }))];
    const links = [["a","copy"], ["copy","result"], ["base","copy"], ["b","copy"], ["b","other"], ["c","copy"]]
        .map(([fromNodeId, toNodeId], id) => ({ id, fromNodeId, toNodeId }));
    const moved = resources.moveSellingMaterial(links, "copy", ["a","b","c"], 2, 0);
    assert.deepEqual(moved.map(edge => edge.id), [5,1,2,0,4,3]);
    assert.deepEqual(links.map(edge => edge.id), [0,1,2,3,4,5]);
    const restored = JSON.parse(JSON.stringify(moved));
    assert.deepEqual(Array.from(resources.buildNodeMentionReferences(tool, nodes, restored), ref => [ref.nodeId, ref.label]),
        [["base","首屏底稿"], ["c","卖点素材1"], ["a","卖点素材2"], ["b","卖点素材3"]]);
    assert.deepEqual(resources.moveSellingMaterial(restored, "copy", ["c","a","b"], 0, 2), links);
    assert.equal(resources.moveSellingMaterial(restored, "copy", ["c","a","b"], 0, -1), restored);
    const inputs = buildNodeGenerationInputs("copy", nodes, restored).map(input => input.image);
    let request;
    const api = load("../src/services/api/xiaoha.ts", {
        "@/lib/canvas/workspace": { isAPlusWorkspace: true }, "@/services/image-storage": { imageToDataUrl: async image => image.dataUrl },
    }, { window: { location: { search: "" } }, fetch: async (_, options) => {
        request = JSON.parse(options.body);
        return { ok: true, json: async () => ({ success: true, images: ["output"] }) };
    } });
    await api.requestXiaohaAPlusFeature(inputs, feature, "保留卖点素材1和卖点素材3", undefined, undefined, undefined, undefined, undefined, undefined, "按素材顺序");
    assert.deepEqual(request.images, ["base","c","a","b"]);
    assert.equal(request.sellingPointOrder, "按素材顺序");
    assert.equal(request.prompt, "保留卖点素材1（第2张图）和卖点素材3（第4张图）");
    delete tool.metadata.sellingBaseId;
    assert.equal(resources.buildNodeMentionReferences(tool, nodes, links)[0].label, "首屏底稿");
    tool.metadata.sellingBaseId = null;
    assert.equal(resources.buildNodeMentionReferences(tool, nodes, links)[0].label, "卖点素材1");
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

test("HD uses only the original and forwards the alignment warning with the corrected image", async () => {
    const calls = [];
    const api = load("../src/services/api/xiaoha.ts", {
        "@/lib/canvas/workspace": { isAPlusWorkspace: false },
        "@/services/image-storage": { imageToDataUrl: async image => image.dataUrl },
    }, {
        window: { location: { search: "?auth_user=tester&auth_token=test-token" } },
        fetch: async (_, options) => {
            calls.push(JSON.parse(options.body));
            return { ok: true, json: async () => ({ success: true, image: "corrected", hdNotice: "画面错位" }) };
        },
    });
    const references = [{ dataUrl: "original" }, { dataUrl: "other" }];
    for (const feature of ["modelHd", "jimeng_hd_upscale"]) {
        const result = await api.requestXiaohaImageFeature(references, feature);
        assert.equal(result.image, "corrected");
        assert.equal(result.hdNotice, "画面错位");
    }
    assert.equal(calls[0].image, "original");
    assert.deepEqual(calls[1].images, ["original"]);
});

test("mobile reflow uses one original and only permits seven fixed sizes", async () => {
    const calls = [];
    const api = load("../src/services/api/xiaoha.ts", {
        "@/lib/canvas/workspace": { isAPlusWorkspace: false },
        "@/services/image-storage": { imageToDataUrl: async image => image.dataUrl },
    }, {
        window: { location: { search: "?auth_user=tester&auth_token=test-token" } },
        fetch: async (url, options) => { calls.push(JSON.parse(options.body)); return { ok: true, json: async () => ({ success: true, image: "mobile" }) }; },
    });
    for (const bad of [0, 8, true, 2.5, "3", undefined]) await assert.rejects(api.requestMobileImage("original", bad), /1–7/);
    assert.equal(calls.length, 0);
    for (let count = 1; count <= 7; count++) {
        assert.equal(await api.requestMobileImage("original", count), "mobile");
        assert.deepEqual(calls[count-1], { feature: "mobile_adaptation", mobileScreenCount: count, images: ["original"] });
    }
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
