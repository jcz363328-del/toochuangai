import type { CanvasConnection, CanvasNodeData } from "@/types/canvas";

export const isAPlusWorkspace = new URLSearchParams(window.location.search).get("workspace") === "a_plus";
export const canvasWorkspaceTitle = isAPlusWorkspace ? "A+画布" : "无限画布";
export const WORKFLOW_START_ID = "a-plus-workflow-start";
export const POSTER_FUSION_ID = "fixed-poster-fusion";
export const STARTER_PANEL_WIDTH = 404;
export const STARTER_PANEL_HEIGHT = 492;

const sellingToolSize = { width: STARTER_PANEL_WIDTH, height: 492 };
const sellingCopySize = { width: 500, height: 460 };

// Output images carry the same feature name, including while they are loading.
export function sellingFrameSize(node: CanvasNodeData) {
    const meta = node.metadata;
    if (node.type !== "image" || meta?.imageFunction !== "a_plus_first_screen_selling_points" || meta.generationType) return;
    if (node.id === WORKFLOW_START_ID) return sellingToolSize;
    if (!meta.content && !meta.storageKey) return sellingCopySize;
}

export function fitSellingFrame(node: CanvasNodeData) {
    const size = sellingFrameSize(node);
    if (!size || (node.width >= size.width && node.height >= size.height)) return node;
    const width = Math.max(node.width, size.width);
    return { ...node, width, height: Math.max(node.height, size.height),
        position: { x: node.position.x + (node.width - width) / 2, y: node.position.y } };
}

export function canvasInputVisibility(nodes: CanvasNodeData[], connections: CanvasConnection[], starterIds: ReadonlySet<string>) {
    const slotTargets = new Set(starterIds);
    const selling = new Set<string>();
    const collapsed = new Set<string>();
    const images = new Set<string>();
    for (const node of nodes) {
        if (node.metadata?.imageFunction === "a_plus_style_model_replace" && !node.metadata.generationType) slotTargets.add(node.id);
        if (sellingFrameSize(node)) {
            selling.add(node.id);
            if (!node.metadata?.sellingInputsExpanded) collapsed.add(node.id);
        }
        if (node.type === "image" && (node.metadata?.content || node.metadata?.storageKey)) images.add(node.id);
    }

    // Keep shared images visible if any other link needs them, including an upstream output.
    function exclusiveInputs(matches: (edge: CanvasConnection) => boolean) {
        const ids = new Set(connections.filter(matches).map(edge => edge.fromNodeId));
        for (const edge of connections) {
            ids.delete(edge.toNodeId);
            if (!matches(edge)) ids.delete(edge.fromNodeId);
        }
        for (const node of nodes) {
            if (node.type !== "image" || node.metadata?.groupId || node.metadata?.batchRootId ||
                node.metadata?.isBatchRoot || slotTargets.has(node.id) || selling.has(node.id)) ids.delete(node.id);
        }
        return ids;
    }

    // Hiding an external reference must never make it an upload owned by the tool.
    const internalInputs = exclusiveInputs(edge => slotTargets.has(edge.toNodeId));
    const hiddenLinks = new Set(connections.filter(edge =>
        collapsed.has(edge.toNodeId) && images.has(edge.fromNodeId) && !edge.isOutput));
    const hiddenInputs = exclusiveInputs(edge => hiddenLinks.has(edge) ||
        (slotTargets.has(edge.toNodeId) && !selling.has(edge.toNodeId)));
    return { internalInputs, hiddenInputs, hiddenLinks };
}

// Reserve space for the form below each tool, including when it isn't selected.
function bounds(node: CanvasNodeData, starter: boolean) {
    const below = starter && !sellingFrameSize(node);
    const inset = below ? Math.max(0, (STARTER_PANEL_WIDTH - node.width) / 2) : 0;
    return {
        left: node.position.x - inset, right: node.position.x + node.width + inset,
        top: node.position.y, bottom: node.position.y + node.height + (below ? STARTER_PANEL_HEIGHT : 0),
    };
}

export function overviewViewport(nodes: CanvasNodeData[], starters: CanvasNodeData[], width: number, height: number) {
    if (!nodes.length) return { x: width / 2, y: height / 2, k: 1 };
    const boxes = nodes.map(node => bounds(node, starters.includes(node)));
    const left = Math.min(...boxes.map(box => box.left)), right = Math.max(...boxes.map(box => box.right));
    const top = Math.min(...boxes.map(box => box.top)), bottom = Math.max(...boxes.map(box => box.bottom));
    const marginLeft = isAPlusWorkspace ? 88 : 24;
    const marginTop = 108, marginBottom = 96;
    const k = Math.max(0.05, Math.min(1, (width - marginLeft - 24) / (right - left), (height - marginTop - marginBottom) / (bottom - top)));
    return { x: (width + marginLeft - 24 - (left + right) * k) / 2, y: (height + marginTop - marginBottom - (top + bottom) * k) / 2, k };
}

export function freeRowPosition(node: CanvasNodeData, occupied: CanvasNodeData[], starters: CanvasNodeData[]) {
    const box = bounds(node, starters.includes(node));
    const row = occupied.map(item => bounds(item, starters.includes(item)))
        .filter(item => item.bottom + 48 > box.top && item.top < box.bottom + 48)
        .sort((a, b) => a.left - b.left);
    let shift = 0;
    for (const item of row) {
        if (box.right + shift + 40 <= item.left) break;
        shift = Math.max(shift, item.right + 40 - box.left);
    }
    return { x: node.position.x + shift, y: node.position.y };
}

export function starterPosition(node: CanvasNodeData, occupied: CanvasNodeData[], starters: CanvasNodeData[], twoRows: boolean) {
    const others = starters.filter(item => item !== node);
    if (!others.length) return freeRowPosition(node, occupied, starters);
    const origin = others.reduce((first, item) => item.position.y < first.position.y ||
        (item.position.y === first.position.y && item.position.x < first.position.x) ? item : first);
    node.position = origin.position;
    const firstRow = freeRowPosition(node, occupied, starters);
    // With a side panel open two rows leave more space for the controls.
    if (!twoRows || firstRow.x - origin.position.x < 2 * STARTER_PANEL_WIDTH) return firstRow;
    node.position = { x: origin.position.x, y: bounds(origin, true).bottom + 64 };
    return freeRowPosition(node, occupied, starters);
}

export function starterViewport(starters: CanvasNodeData[], focus: CanvasNodeData, width: number, height: number) {
    const boxes = starters.map(node => bounds(node, true));
    const target = bounds(focus, starters.includes(focus));
    const left = Math.min(target.left, ...boxes.map(box => box.left));
    const right = Math.max(target.right, ...boxes.map(box => box.right));
    const top = Math.min(target.top, ...boxes.map(box => box.top));
    const bottom = Math.max(target.bottom, ...boxes.map(box => box.bottom));
    const k = Math.max(0.35, Math.min(1, (width - 116) / (right - left), (height - 154) / (bottom - top)));
    // When users drag tools far apart keep their positions, centring on the requested tool.
    const center = (right - left) * k > width - 115 ? (target.left + target.right) / 2 : (left + right) / 2;
    const start = (bottom - top) * k > height - 153 ? target.top : top;
    return { x: (width + 64) / 2 - center * k, y: 68 - start * k, k };
}

// Previously only one panel was visible and automatic placement reserved a 120px gap.
// Move only overlapping tools on that old grid. Leave manually arranged projects alone.
export function separateStackedStarters(starters: CanvasNodeData[], occupied: CanvasNodeData[]) {
    const moved = new Map<string, CanvasNodeData>();
    const placed: CanvasNodeData[] = [];
    for (const node of starters) {
        const stacked = starters.some(other => other !== node && other.height === 240 && node.height === 240 &&
            Math.abs(other.position.x - node.position.x) < 120 &&
            (node.position.y === other.position.y || node.position.y === other.position.y + other.height + 120));
        if (stacked && placed.length) {
            const copy = { ...node, height: 140 };
            copy.position = starterPosition(copy, [...occupied, ...placed], [...placed, copy], true);
            moved.set(node.id, copy);
            placed.push(copy);
        } else placed.push(node);
    }
    return moved;
}

export function getStarterSlots(node: CanvasNodeData) {
    if (node.id === POSTER_FUSION_ID) return { base: "主体海报", references: "参考图", max: 3 };
    if (node.id === "fixed-font-editor") return { base: "待编辑原图", references: "字体参考图", max: 1 };
    if (node.metadata?.imageFunction === "a_plus_style_model_replace" && !node.metadata.generationType)
        return { base: "首屏风格参考", references: "目标模特", max: 1 };
    if (sellingFrameSize(node))
        return { base: "首屏底稿", references: "卖点素材", max: 9 };
}
