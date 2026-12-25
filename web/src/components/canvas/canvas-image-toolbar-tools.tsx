import type { ReactNode } from "react";
import { Camera, Copy, Crosshair, FileText, Grid2x2, Layers, Lock, LockOpen, Maximize2, ScanFace, Scissors, Smartphone, Sparkles, Upload, ZoomIn } from "lucide-react";

import type { CanvasImageEditor, CanvasNodeData } from "@/types/canvas";
import { isAPlusWorkspace } from "@/lib/canvas/workspace";
import { isAPlusFeature } from "@/services/api/xiaoha";

export type ImageNodeActionToolId = "copyPrompt" | "reversePrompt" | "publicFigure" | "replace" | "resize" | "coordinateEdit" | "layers" | "mobile" | "crop" | "split" | "upscale" | "superResolve" | "angle" | "view";
export type ImageQuickToolId = "info" | "delete" | "saveAsset" | "download" | "edit" | ImageNodeActionToolId;

export type ImageToolHandlers = {
    onUpload: (node: CanvasNodeData) => void;
    onToggleFreeResize: (node: CanvasNodeData) => void;
    onImageEditor: (node: CanvasNodeData, feature: CanvasImageEditor) => void;
    onCrop: (node: CanvasNodeData) => void;
    onMobile: (node: CanvasNodeData) => void;
    onSplit: (node: CanvasNodeData) => void;
    onUpscale: (node: CanvasNodeData) => void;
    onSuperResolve: (node: CanvasNodeData) => void;
    onAngle: (node: CanvasNodeData) => void;
    onViewImage: (node: CanvasNodeData) => void;
    onCopyPrompt: (node: CanvasNodeData) => void;
    onReversePrompt: (node: CanvasNodeData) => void;
    onIdentifyPublicFigure: (node: CanvasNodeData) => void;
};

export type ImageToolDefinition = {
    id: ImageNodeActionToolId;
    defaultVisible: boolean;
    panelLabel: string;
    label: string | ((node: CanvasNodeData) => string);
    title: string | ((node: CanvasNodeData) => string);
    icon: (node: CanvasNodeData) => ReactNode;
    active?: (node: CanvasNodeData) => boolean;
    run: (node: CanvasNodeData, handlers: ImageToolHandlers) => void;
};

export type ImageQuickToolsConfig = {
    ids: ImageQuickToolId[];
    showLabels: boolean;
};

export const IMAGE_QUICK_TOOLS_STORAGE_KEY = "canvas-image-quick-tools-v7";

const defaultBaseToolIds: ImageQuickToolId[] = ["info", "delete", "saveAsset", "download", "edit"];

export const imageToolDefinitions: ImageToolDefinition[] = [
    {
        id: "coordinateEdit",
        defaultVisible: true,
        panelLabel: "任意坐标编辑",
        label: "任意坐标编辑",
        title: "任意坐标编辑",
        icon: () => <Crosshair className="size-4" />,
        run: (node, handlers) => handlers.onImageEditor(node, "seedream_mark_edit"),
    },
    {
        id: "layers",
        defaultVisible: true,
        panelLabel: "图层分离",
        label: "图层分离",
        title: "图层分离",
        icon: () => <Layers className="size-4" />,
        run: (node, handlers) => handlers.onImageEditor(node, "seedream_layers"),
    },
    {
        id: "mobile",
        defaultVisible: true,
        panelLabel: "生成手机版",
        label: "手机版",
        title: "生成手机版",
        icon: () => <Smartphone className="size-4" />,
        run: (node, handlers) => handlers.onMobile(node),
    },
    {
        id: "copyPrompt",
        defaultVisible: true,
        panelLabel: "复制提示词",
        label: "复制提示词",
        title: "复制生成该图片的提示词",
        icon: () => <Copy className="size-4" />,
        run: (node, handlers) => handlers.onCopyPrompt(node),
    },
    {
        id: "reversePrompt",
        defaultVisible: true,
        panelLabel: "反推提示词",
        label: "反推提示词",
        title: "创建反推提示词的文本和配置节点",
        icon: () => <FileText className="size-4" />,
        run: (node, handlers) => handlers.onReversePrompt(node),
    },
    {
        id: "publicFigure",
        defaultVisible: true,
        panelLabel: "公众人物识别",
        label: "人物识别",
        title: "识别图片中的公众人物",
        icon: () => <ScanFace className="size-4" />,
        run: (node, handlers) => handlers.onIdentifyPublicFigure(node),
    },
    {
        id: "replace",
        defaultVisible: true,
        panelLabel: isAPlusWorkspace ? "图片素材" : "替换图片",
        label: (node) => node.metadata?.imageFunction === "seedream_mark_edit" ? "添加参考图" :
            isAPlusWorkspace ? isAPlusFeature(node.metadata?.imageFunction || "") ? "添加素材" : "替换 / 加参考" : "替换图片",
        title: (node) => node.metadata?.imageFunction === "seedream_mark_edit" ? "添加参考图" :
            isAPlusWorkspace ? isAPlusFeature(node.metadata?.imageFunction || "") ? "批量上传并按顺序连入当前功能，保留已有图片" : "单图替换当前图片，多图作为参考素材连入" : "替换图片",
        icon: () => <Upload className="size-4" />,
        run: (node, handlers) => handlers.onUpload(node),
    },
    {
        id: "resize",
        defaultVisible: false,
        panelLabel: "锁比例",
        label: (node) => (node.metadata?.freeResize ? "自由比例" : "锁比例"),
        title: (node) => (node.metadata?.freeResize ? "切换为等比缩放" : "切换为自由比例"),
        icon: (node) => (node.metadata?.freeResize ? <LockOpen className="size-4" /> : <Lock className="size-4" />),
        active: (node) => Boolean(node.metadata?.freeResize),
        run: (node, handlers) => handlers.onToggleFreeResize(node),
    },
    {
        id: "crop",
        defaultVisible: true,
        panelLabel: "裁剪",
        label: "裁剪",
        title: "裁剪并生成新节点",
        icon: () => <Scissors className="size-4" />,
        run: (node, handlers) => handlers.onCrop(node),
    },
    {
        id: "split",
        defaultVisible: true,
        panelLabel: "切图",
        label: "切图",
        title: "按行列切分图片",
        icon: () => <Grid2x2 className="size-4" />,
        run: (node, handlers) => handlers.onSplit(node),
    },
    {
        id: "upscale",
        defaultVisible: true,
        panelLabel: "放大",
        label: "放大",
        title: "放大图片分辨率",
        icon: () => <ZoomIn className="size-4" />,
        run: (node, handlers) => handlers.onUpscale(node),
    },
    {
        id: "superResolve",
        defaultVisible: false,
        panelLabel: "超分",
        label: "超分",
        title: "AI 超分",
        icon: () => <Sparkles className="size-4" />,
        run: (node, handlers) => handlers.onSuperResolve(node),
    },
    {
        id: "angle",
        defaultVisible: false,
        panelLabel: "多角度",
        label: "多角度",
        title: "生成角度",
        icon: () => <Camera className="size-4" />,
        run: (node, handlers) => handlers.onAngle(node),
    },
    {
        id: "view",
        defaultVisible: true,
        panelLabel: "查看大图",
        label: "查看大图",
        title: "查看图片详情",
        icon: () => <Maximize2 className="size-4" />,
        run: (node, handlers) => handlers.onViewImage(node),
    },
];

export const defaultImageQuickToolIds: ImageQuickToolId[] = [...defaultBaseToolIds, ...imageToolDefinitions.filter((tool) => tool.defaultVisible).map((tool) => tool.id)];

export function buildImageToolbarTools(node: CanvasNodeData, handlers: ImageToolHandlers) {
    return imageToolDefinitions.map((tool) => ({
        id: tool.id,
        label: resolveToolText(tool.label, node),
        title: resolveToolText(tool.title, node),
        icon: tool.icon(node),
        active: tool.active?.(node),
        onClick: () => tool.run(node, handlers),
    }));
}

export function normalizeImageQuickToolIds(value: unknown[]) {
    const allIds: ImageQuickToolId[] = [...defaultBaseToolIds, ...imageToolDefinitions.map((tool) => tool.id)];
    return allIds.filter((id) => value.includes(id));
}

export function readImageQuickToolsConfig(value: unknown): ImageQuickToolsConfig {
    if (Array.isArray(value)) return { ids: normalizeImageQuickToolIds(value), showLabels: true };
    if (!value || typeof value !== "object") return { ids: defaultImageQuickToolIds, showLabels: true };
    const data = value as Partial<ImageQuickToolsConfig>;
    return {
        ids: Array.isArray(data.ids) ? normalizeImageQuickToolIds(data.ids) : defaultImageQuickToolIds,
        showLabels: data.showLabels !== false,
    };
}

function resolveToolText(value: string | ((node: CanvasNodeData) => string), node: CanvasNodeData) {
    return typeof value === "function" ? value(node) : value;
}
