import { imageReferenceLabel } from "@/lib/image-reference-prompt";
import { seedanceReferenceLabel } from "@/lib/seedance-video";
import { CanvasNodeType, type CanvasConnection, type CanvasNodeData } from "@/types/canvas";

export type CanvasResourceKind = "image" | "video" | "audio" | "text";

export type CanvasResourceReference = {
    id: string;
    nodeId: string;
    kind: CanvasResourceKind;
    label: string;
    title: string;
    previewUrl?: string;
    storageKey?: string;
    text?: string;
    active: boolean;
};

export function buildCanvasResourceReferences(nodes: CanvasNodeData[], connections: CanvasConnection[], contextNodeId?: string | null) {
    const context = contextNodeId && nodes.find(node => node.id === contextNodeId);
    const globalReferences = labelResourceNodes(nodes.filter(isResourceNode), false);
    const active = context ? buildNodeMentionReferences(context, nodes, connections) : [];
    const activeByNodeId = new Map(active.map((reference) => [reference.nodeId, reference]));
    return globalReferences.map((reference) => activeByNodeId.get(reference.nodeId) || reference);
}

export function buildNodeMentionReferences(node: CanvasNodeData, nodes: CanvasNodeData[], connections: CanvasConnection[]) {
    const inputs = getMentionResourceNodes(node.id, nodes, connections);
    const refs = labelResourceNodes(inputs, true, node.metadata?.imageFunction === "seedream_mark_edit");
    if (node.metadata?.imageFunction === "a_plus_first_screen_selling_points" && !node.metadata.generationType && !node.metadata.content) {
        const baseId = node.metadata.sellingBaseId === undefined ? refs.find(ref => ref.kind === "image")?.nodeId : node.metadata.sellingBaseId;
        let index = 0;
        for (const ref of refs) {
            if (ref.kind === "image") ref.label = ref.nodeId === baseId ? "首屏底稿" : `卖点素材${++index}`;
        }
    }
    return refs;
}

// Only permute the material edges. This preserves the base, output and other nodes' links.
export function moveSellingMaterial(connections: CanvasConnection[], nodeId: string, materialIds: string[], from: number, to: number) {
    if (from === to || !materialIds[from] || !materialIds[to]) return connections;
    const ids = new Set(materialIds);
    const indices = connections.flatMap((edge, index) => edge.toNodeId === nodeId && ids.has(edge.fromNodeId) ? [index] : []);
    if (indices.length !== materialIds.length || indices.some((index, i) => connections[index].fromNodeId !== materialIds[i])) return connections;
    const edges = indices.map(index => connections[index]);
    edges.splice(to, 0, ...edges.splice(from, 1));
    const next = connections.slice();
    indices.forEach((index, i) => { next[index] = edges[i]; });
    return next;
}

export function getMentionResourceNodes(nodeId: string, nodes: CanvasNodeData[], connections: CanvasConnection[]) {
    const inputs = getGenerationResourceNodes(nodeId, nodes, connections);
    const node = nodes.find((item) => item.id === nodeId);
    if (node?.metadata?.imageFunction === "seedream_mark_edit" && node.metadata.content) return [node, ...inputs];
    if (inputs.length) return inputs;
    return node && isResourceNode(node) ? [node] : [];
}

export function getGenerationResourceNodes(nodeId: string, nodes: CanvasNodeData[], connections: CanvasConnection[]) {
    const configInputs = getConnectedConfigResourceNodes(nodeId, nodes, connections);
    const node = nodes.find(item => item.id === nodeId);
    if (node?.metadata?.imageFunction === "seedream_layers" && node.metadata.content) return [];
    if (node?.metadata?.imageFunction === "a_plus_first_screen_selling_points" && !node.metadata.generationType && !node.metadata.content) {
        const inputs = getContextResourceNodes(nodeId, nodes, connections);
        const base = inputs.findIndex(input => input.id === node.metadata?.sellingBaseId);
        if (base > 0) inputs.unshift(...inputs.splice(base, 1));
        return inputs;
    }
    if (node?.metadata?.imageFunction !== "seedream_mark_edit") {
        return configInputs.length ? configInputs : getContextResourceNodes(nodeId, nodes, connections);
    }

    // Keep one stable connection order for badges, thumbnails, @ and generation.
    const linked = new Map(configInputs.map(input => [input.id, input]));
    for (const edge of connections) {
        const incoming = edge.toNodeId === nodeId;
        if (!incoming && edge.fromNodeId !== nodeId) continue;
        if (incoming && node.metadata.content && (edge.isOutput ?? Boolean(node.metadata.generationType))) continue;
        const id = incoming ? edge.fromNodeId : edge.toNodeId;
        if (id === nodeId || linked.has(id)) continue;
        const other = nodes.find(item => item.id === id);
        if (!other || !isResourceNode(other)) continue;
        // A user can explicitly link a previous result, but an automatically
        // created result must not become a reference for its own source.
        const isOutput = edge.isOutput ?? Boolean(other.metadata?.generationType || other.metadata?.batchRootId);
        if (!incoming && (other.type !== CanvasNodeType.Image || isOutput)) continue;
        linked.set(id, other);
    }
    return [...linked.values()];
}

function getContextResourceNodes(nodeId: string, nodes: CanvasNodeData[], connections: CanvasConnection[]) {
    return connections
        .filter((connection) => connection.toNodeId === nodeId)
        .map((connection) => nodes.find((node) => node.id === connection.fromNodeId))
        .filter((node): node is CanvasNodeData => Boolean(node && isResourceNode(node)));
}

function getConnectedConfigResourceNodes(nodeId: string, nodes: CanvasNodeData[], connections: CanvasConnection[]) {
    const configConnection = connections.find((connection) => connection.fromNodeId === nodeId && nodes.find((node) => node.id === connection.toNodeId)?.type === CanvasNodeType.Config);
    if (!configConnection) return [];
    return getContextResourceNodes(configConnection.toNodeId, nodes, connections).filter((node) => node.id !== nodeId);
}

function labelResourceNodes(nodes: CanvasNodeData[], active: boolean, markEdit = false) {
    const counts: Record<CanvasResourceKind, number> = { image: 0, video: 0, audio: 0, text: 0 };
    return nodes.flatMap((node): CanvasResourceReference[] => {
        const kind = resourceKind(node);
        if (!kind) return [];
        const index = counts[kind]++;
        const label = markEdit && kind === "image" ? (index === 0 ? "原图" : `参考图${index}`) : labelForKind(kind, index);
        return [
            {
                id: node.id,
                nodeId: node.id,
                kind,
                label,
                title: node.title || label,
                previewUrl: node.metadata?.content,
                storageKey: node.metadata?.storageKey,
                text: node.type === CanvasNodeType.Text ? node.metadata?.content || node.metadata?.prompt : undefined,
                active,
            },
        ];
    });
}

function labelForKind(kind: CanvasResourceKind, index: number) {
    if (kind === "image") return imageReferenceLabel(index);
    if (kind === "video") return seedanceReferenceLabel("video", index);
    if (kind === "audio") return seedanceReferenceLabel("audio", index);
    return `文本${index + 1}`;
}

function isResourceNode(node: CanvasNodeData) {
    return Boolean(resourceKind(node));
}

function resourceKind(node: CanvasNodeData): CanvasResourceKind | null {
    if (node.type === CanvasNodeType.Image && node.metadata?.content) return "image";
    if (node.type === CanvasNodeType.Video && node.metadata?.content) return "video";
    if (node.type === CanvasNodeType.Audio && node.metadata?.content) return "audio";
    if (node.type === CanvasNodeType.Text && (node.metadata?.referenceAnalysis ? node.metadata.content : node.metadata?.content || node.metadata?.prompt)) return "text";
    return null;
}
