import { isAPlusWorkspace, POSTER_FUSION_ID } from "@/lib/canvas/workspace";
import { imageToDataUrl } from "@/services/image-storage";
import type { CanvasModelHdMethod, CanvasSeedreamSettings, CanvasXiaohaImageFeature, SeedreamLayer, SeedreamLayerDocument } from "@/types/canvas";
import type { ReferenceImage } from "@/types/image";

export const DEFAULT_MODEL_HD_METHOD: CanvasModelHdMethod = "nano-banana-3";
export const DEFAULT_POSTER_FUSION_PRIMARY_REFERENCE_PERCENT = 80;
export const SELLING_POINT_ORDERS = ["产品参数 → 主要卖点", "主要卖点 → 产品参数", "按素材顺序"];
export const MODEL_HD_METHOD_OPTIONS: Array<{ value: CanvasModelHdMethod; label: string }> = [
    { value: "nano-banana-3", label: "Nano Banana 3 · 模特高清" },
    { value: "seedream-5-5", label: "Seedream 5.5 · 模特高清" },
];
export const IMAGE_PROCESSING_MODEL_OPTIONS: Array<{ value: CanvasModelHdMethod; label: string }> = [
    { value: "nano-banana-3", label: "Nano Banana 3" },
    { value: "seedream-5-5", label: "Seedream 5.5" },
];

export type XiaohaImageFeatureOption = {
    value: CanvasXiaohaImageFeature;
    label: string;
    requiresReference?: boolean;
    promptRequired?: boolean;
    fixedEngine?: boolean;
    unavailable?: boolean;
};

export const A_PLUS_IMAGE_FEATURE_OPTIONS: XiaohaImageFeatureOption[] = [
    { value: "seedream_coordinate_edit", label: "精准字体替换", fixedEngine: true, requiresReference: true },
    { value: "seedream_layers", label: "图层分离", fixedEngine: true },
    { value: "seedream_mark_edit", label: "任意坐标编辑", fixedEngine: true },
    { value: "reference_reverse", label: "参考图反推", fixedEngine: true },
    { value: "reference_compose", label: "文案组合生图", fixedEngine: true },
    { value: "poster_fusion", label: "首屏定向参考", fixedEngine: true, requiresReference: true },
    { value: "a_plus_reference_lab", label: "A+版式参考实验室", fixedEngine: true },
    { value: "a_plus_style_model_replace", label: "A+首屏风格复刻—替换模特", fixedEngine: true, requiresReference: true },
    { value: "a_plus_first_screen_selling_points", label: "首屏+卖点融合", fixedEngine: false, requiresReference: true },
    { value: "amazon_to_walmart_a_plus", label: "亚马逊A+改沃尔玛A+", fixedEngine: true },
    { value: "a_plus_hero_style_reverse", label: "A+首屏风格反推", fixedEngine: true },
];
export const isAPlusFeature = (value: string) => A_PLUS_IMAGE_FEATURE_OPTIONS.some((item) => item.value === value);

export function getAPlusImageInputRule(feature: CanvasXiaohaImageFeature) {
    if (!isAPlusFeature(feature)) return undefined;
    if (feature === "seedream_layers") return { min: 1, max: 1, hint: "连接1张原图，拆分要求可留空；在同一个图层编辑器中调整层级、大小和显隐，保存合成图后连入下一节点。" };
    if (feature === "seedream_mark_edit") return { min: 1, max: 9, hint: "第1张为待编辑原图，可添加最多8张辅助参考；在原图上绘制标记并填写编辑要求，也可使用已有标记的图片。" };
    if (feature === "poster_fusion") return { min: 2, max: 4, hint: "第 1 张为底稿，逐图多选参考内容，留空自动参考。" };
    if (feature === "reference_compose") return { min: 0, max: 0, hint: "连接逆向文案节点，按已选文字组合生图，不上传图片。" };
    if (feature === "reference_reverse" || feature === "a_plus_hero_style_reverse" || feature === "amazon_to_walmart_a_plus") {
        return { min: 1, max: 1, hint: feature === "amazon_to_walmart_a_plus" ? "连接 1 张完整 A+，输出沃尔玛版本。" : "每个节点使用 1 张参考图；多图请分别创建反推节点。" };
    }
    if (feature === "seedream_coordinate_edit") return { min: 2, max: 2, hint: "上传待编辑原图和字体参考图，并框选文字。" };
    if (feature === "a_plus_style_model_replace") return { min: 2, max: 2, hint: "第 1 张为首屏风格参考，第 2 张为目标模特。" };
    if (feature === "a_plus_first_screen_selling_points") return { min: 2, max: 10, hint: "第 1 张为首屏底稿，第 2–10 张为卖点素材。" };
    return { min: 1, max: 8, hint: "第 1 张为核心商品，其余图片补充角度、细节或风格参考。" };
}

export function getAPlusImageInputError(feature: CanvasXiaohaImageFeature, count: number) {
    const rule = getAPlusImageInputRule(feature);
    if (!rule || (count >= rule.min && count <= rule.max)) return "";
    const quantity = rule.min === rule.max ? `${rule.min}` : `${rule.min}–${rule.max}`;
    return `${getXiaohaImageFeatureOption(feature).label}需要 ${quantity} 张图片，当前 ${count} 张。${rule.hint}`;
}

export const DEFAULT_XIAOHA_IMAGE_FEATURE: CanvasXiaohaImageFeature = isAPlusWorkspace ? "a_plus_reference_lab" : "modelHd";
export const XIAOHA_IMAGE_FEATURE_OPTIONS: XiaohaImageFeatureOption[] = [
    ...A_PLUS_IMAGE_FEATURE_OPTIONS,
    { value: "product_retouch", label: "产品图精修 · Nano Banana 3", fixedEngine: true, requiresReference: true },
    { value: "product_retouch_local", label: "局部瑕疵修复 · Nano Banana 3", fixedEngine: true, promptRequired: true },
    { value: "modelHd", label: "模特高清" },
    { value: "jimeng_hd_upscale", label: "即梦超清 8K", fixedEngine: true },
    { value: "background_cutout", label: "智能抠图", fixedEngine: true },
    { value: "remove_eyelashes", label: "批量去掉睫毛" },
    { value: "pose_change", label: "模特换姿势", requiresReference: true },
    { value: "scene_change", label: "模特换场景", requiresReference: true },
    { value: "outpaint", label: "模特扩图" },
    { value: "single_to_double", label: "单眼变双眼" },
    { value: "skin_tone", label: "模特换肤色", requiresReference: true },
    { value: "pupil_color_change", label: "换瞳孔颜色", requiresReference: true },
    { value: "eye_shape_change", label: "换眼型", requiresReference: true },
    { value: "three_view", label: "模特侧面图生成", requiresReference: true },
    { value: "ai_qa_image", label: "AI问答生图", promptRequired: true },
];

export const workspaceImageFeatureOptions = isAPlusWorkspace ? A_PLUS_IMAGE_FEATURE_OPTIONS : XIAOHA_IMAGE_FEATURE_OPTIONS;

export function getXiaohaImageFeatureOption(value: CanvasXiaohaImageFeature, nodeId?: string): XiaohaImageFeatureOption {
    const option = XIAOHA_IMAGE_FEATURE_OPTIONS.find((option) => option.value === value);
    if (!option) return { value, label: "该功能已下线，请重新选择", fixedEngine: true, unavailable: true };
    return nodeId && nodeId === POSTER_FUSION_ID ? { ...option, label: "海报融合" } : option;
}

type ModelHdResponse = {
    success?: boolean;
    hdNotice?: string;
    image?: string;
    images?: string[];
    layers?: SeedreamLayer[];
    layerDocument?: SeedreamLayerDocument;
    psdUrl?: string;
    message?: string;
    featureName?: string;
    channel?: string;
};

export type XiaohaOutpaintSettings = { top: number; bottom: number; left: number; right: number };

export const mobileSizeOptions = Array.from({ length: 7 }, (_, i) => ({
    value: i + 1,
    label: `${i + 1} 屏 · 600 × ${450 * (i + 1)} px`,
}));

export async function requestMobileImage(source: string, count: number, signal?: AbortSignal) {
    if (!mobileSizeOptions.some(option => option.value === count)) throw new Error("手机版尺寸请选择 1–7 屏");
    const image = await imageToDataUrl({ dataUrl: source });
    if (!image) throw new Error("未能读取原图");
    const response = await fetch(xiaohaApiUrl("image-feature"), {
        method: "POST", credentials: "include", signal,
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ feature: "mobile_adaptation", mobileScreenCount: count, images: [image] }),
    });
    const payload = (await response.json().catch(() => ({}))) as ModelHdResponse;
    if (!response.ok || !payload.success || !payload.image) throw new Error(payload.message || "手机版生成失败，请重试");
    return payload.image;
}

export async function requestPublicFigureDetection(images: string[], signal?: AbortSignal) {
    if (!images.length) return { detected: false, names: [] as string[] };
    const response = await fetch(xiaohaApiUrl("detect-public-figures"), {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ images }),
        signal,
    });
    const payload = (await response.json().catch(() => ({}))) as { success?: boolean; message?: string; detected?: boolean; names?: string[] };
    if (!response.ok || !payload.success) {
        throw new Error(payload.message || `公众人物检测失败（HTTP ${response.status}）`);
    }
    return { detected: Boolean(payload.detected), names: Array.isArray(payload.names) ? payload.names : [] };
}

export async function requestXiaohaModelHd(reference: ReferenceImage, prompt = "", signal?: AbortSignal, method: CanvasModelHdMethod = DEFAULT_MODEL_HD_METHOD) {
    const image = await imageToDataUrl({ dataUrl: reference.dataUrl, storageKey: reference.storageKey });
    if (!image) throw new Error("无法读取模特高清原图");

    const response = await fetch(xiaohaApiUrl("model-hd"), {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ image, prompt: prompt.trim(), method }),
        signal,
    });
    const payload = (await response.json().catch(() => ({}))) as ModelHdResponse;
    if (!response.ok || !payload.success || !payload.image) {
        throw new Error(payload.message || `模特高清请求失败（HTTP ${response.status}）`);
    }
    return { image: payload.image, hdNotice: payload.hdNotice };
}

export async function requestXiaohaImageFeature(
    references: ReferenceImage[],
    feature: CanvasXiaohaImageFeature,
    prompt = "",
    signal?: AbortSignal,
    method: CanvasModelHdMethod = DEFAULT_MODEL_HD_METHOD,
    outpaint?: XiaohaOutpaintSettings,
) {
    const source = references[0];
    if (!source) throw new Error("请先提供 1 张待处理原图");
    if (feature === "modelHd") return requestXiaohaModelHd(source, prompt, signal, method);

    const images = await Promise.all(
        (feature === "jimeng_hd_upscale" ? [source] : references).map(async (reference) => {
            const image = await imageToDataUrl({ dataUrl: reference.dataUrl, storageKey: reference.storageKey });
            if (!image) throw new Error(`无法读取图片：${reference.name || reference.id}`);
            return image;
        }),
    );
    const response = await fetch(xiaohaApiUrl("image-feature"), {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ feature, images, prompt: prompt.trim(), method, outpaint }),
        signal,
    });
    const payload = (await response.json().catch(() => ({}))) as ModelHdResponse;
    if (!response.ok || !payload.success || !payload.image) {
        throw new Error(payload.message || `图片功能请求失败（HTTP ${response.status}）`);
    }
    return { image: payload.image, hdNotice: payload.hdNotice };
}

export async function requestXiaohaAPlusFeature(references: ReferenceImage[], feature: CanvasXiaohaImageFeature, prompt: string, signal?: AbortSignal,
    method?: CanvasModelHdMethod, fontBoxes?: number[][], posterFusionPrimaryReferencePercent = DEFAULT_POSTER_FUSION_PRIMARY_REFERENCE_PERCENT,
    seedream?: CanvasSeedreamSettings, posterFusionSelections?: string[][], sellingPointOrder?: string) {
    const inputError = getAPlusImageInputError(feature, references.length);
    if (inputError) throw new Error(inputError);
    const images = await Promise.all(references.map((reference) => imageToDataUrl({ dataUrl: reference.dataUrl, storageKey: reference.storageKey })));
    if (!images.length || images.some((image) => !image)) throw new Error("请连接可读取的A+素材图片");
    // The first image in the request is the base and has no material number.
    const requestPrompt = feature === "a_plus_first_screen_selling_points"
        ? prompt.replace(/卖点素材\s*([1-9])(?!\d)/g, (label, n) => Number(n) < images.length ? `${label}（第${Number(n) + 1}张图）` : label)
        : prompt;
    const response = await fetch(xiaohaApiUrl("image-feature"), {
        method: "POST", credentials: "include", headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ feature, images, prompt: requestPrompt.trim(), method, fontBoxes,
            ...(feature === "a_plus_first_screen_selling_points" ? { sellingPointOrder: sellingPointOrder?.trim() || SELLING_POINT_ORDERS[0] } : {}),
            ...(feature === "poster_fusion" ? { posterFusionPrimaryReferencePercent, posterFusionSelections } : {}),
            ...(feature === "seedream_layers" || feature === "seedream_mark_edit" ? { seedream } : {}),
        }), signal,
    });
    const payload = (await response.json().catch(() => ({}))) as ModelHdResponse;
    if (!response.ok || !payload.success || !payload.images?.length) throw new Error(payload.message || `A+处理失败（HTTP ${response.status}）`);
    return { images: payload.images, psdUrl: payload.psdUrl, layers: payload.layers, layerDocument: payload.layerDocument };
}

export async function requestXiaohaReferenceNode(action: "analyze" | "generate", references: ReferenceImage[], prompt: string, signal?: AbortSignal) {
    const images = await Promise.all(references.map((ref) => imageToDataUrl({ dataUrl: ref.dataUrl, storageKey: ref.storageKey })));
    if (images.some((image) => !image)) throw new Error("无法读取参考图");
    const response = await fetch(xiaohaApiUrl("reference-node"), {
        method: "POST", credentials: "include", headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ action, images, prompt }), signal,
    });
    const payload = await response.json() as { success?: boolean; message?: string; text?: string; analysis?: Record<string, string>; images?: string[] };
    if (!response.ok || !payload.success) throw new Error(payload.message || `参考节点处理失败（HTTP ${response.status}）`);
    if (action === "analyze" && (!payload.text || !payload.analysis)) throw new Error("未返回完整逆向文案");
    if (action === "generate" && !payload.images?.length) throw new Error("未返回生成结果");
    return payload;
}

export async function recordCanvasImageUsage(action: "image_generation" | "image_edit" | "image_generation_retry" | "image_edit_retry", model: string, imageCount: number) {
    try {
        const response = await fetch(xiaohaApiUrl("usage-record"), {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ action, model: model.trim(), imageCount }),
        });
        if (!response.ok) console.warn(`无限画布使用记录写入失败（HTTP ${response.status}）`);
    } catch (error) {
        console.warn("无限画布使用记录写入失败", error);
    }
}

function xiaohaApiUrl(endpoint: string) {
    const basePath = import.meta.env.BASE_URL.endsWith("/") ? import.meta.env.BASE_URL : `${import.meta.env.BASE_URL}/`;
    const pageParams = new URLSearchParams(window.location.search);
    const authParams = new URLSearchParams();
    const authUser = pageParams.get("auth_user");
    const authToken = pageParams.get("auth_token");
    if (authUser) authParams.set("auth_user", authUser);
    if (authToken) authParams.set("auth_token", authToken);
    return `${basePath}api/${endpoint}${authParams.size ? `?${authParams.toString()}` : ""}`;
}
