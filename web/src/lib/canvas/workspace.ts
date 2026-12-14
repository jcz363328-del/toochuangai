import type { CanvasNodeData } from "@/types/canvas";

export const isAPlusWorkspace = new URLSearchParams(window.location.search).get("workspace") === "a_plus";
export const canvasWorkspaceTitle = isAPlusWorkspace ? "A+画布" : "无限画布";
export const WORKFLOW_START_ID = "a-plus-workflow-start";
export const POSTER_FUSION_ID = "fixed-poster-fusion";

export function getStarterSlots(node: CanvasNodeData) {
    if (node.id === POSTER_FUSION_ID) return { base: "主体海报", references: "参考图", max: 3 };
    if (node.id === "fixed-font-editor") return { base: "待编辑原图", references: "字体参考图", max: 1 };
    if (node.metadata?.imageFunction === "a_plus_style_model_replace" && !node.metadata.generationType)
        return { base: "首屏风格参考", references: "目标模特", max: 1 };
    if (node.id === WORKFLOW_START_ID && node.metadata?.imageFunction === "a_plus_first_screen_selling_points")
        return { base: "首屏底稿", references: "卖点素材", max: 9 };
}
