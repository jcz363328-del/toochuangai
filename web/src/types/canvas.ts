export type Position = {
    x: number;
    y: number;
};

export type ViewportTransform = {
    x: number;
    y: number;
    k: number;
};

export enum CanvasNodeType {
    Image = "image",
    Text = "text",
    Config = "config",
    Video = "video",
    Audio = "audio",
    Group = "group",
}

export type CanvasNodeStatus = "idle" | "success" | "loading" | "error";
export type CanvasGenerationMode = "text" | "image" | "video" | "audio";
export type CanvasImageGenerationType = "generation" | "edit";
export type CanvasBusinessModule = "modelHd";
export type CanvasXiaohaImageFeature =
    | "modelHd"
    | "product_retouch"
    | "product_retouch_local"
    | "background_cutout"
    | "jimeng_hd_upscale"
    | "remove_eyelashes"
    | "pose_change"
    | "scene_change"
    | "outpaint"
    | "single_to_double"
    | "skin_tone"
    | "pupil_color_change"
    | "eye_shape_change"
    | "three_view"
    | "ai_qa_image"
    | "a_plus_reference_lab"
    | "seedream_coordinate_edit"
    | "seedream_layers"
    | "seedream_mark_edit"
    | "a_plus_style_model_replace"
    | "a_plus_first_screen_selling_points"
    | "poster_fusion"
    | "amazon_to_walmart_a_plus"
    | "a_plus_hero_style_reverse"
    | "reference_reverse"
    | "reference_compose";
export type CanvasImageFunction = "generate" | CanvasXiaohaImageFeature;
export type CanvasImageEditor = "seedream_mark_edit" | "seedream_layers";
export type CanvasModelHdMethod = "nano-banana-3" | "seedream-5-5";

export type SeedreamMark = {
    type: "point" | "rect" | "arrow" | "ellipse" | "brush";
    points: [number, number][];
};

export type CanvasSeedreamSettings = {
    size?: "auto" | "1K" | "1.5K" | "2K";
    maxImages?: number;
    textRecognition?: boolean;
    background?: "opaque" | "auto" | "transparent";
    marks?: SeedreamMark[];
    regionNotes?: Record<string, string>;
    markSource?: string;
};

export type SeedreamLayer = {
    z_index: number;
    name?: string;
    bounding_box?: { absolute?: number[]; normalized?: number[] };
    [key: string]: unknown;
};

export type CanvasNodeMetadata = {
    seedream?: CanvasSeedreamSettings;
    imageEdits?: Partial<Record<CanvasImageEditor, { settings?: CanvasSeedreamSettings; prompt?: string }>>;
    seedreamLayerProject?: SeedreamLayerProject;
    posterFusionPrimaryReferencePercent?: number;
    posterChoices?: Record<string, string[]>;
    posterFusionSelections?: string[][];
    fontBoxes?: number[][];
    referenceAnalysis?: Record<string, string>;
    referenceFields?: string[];
    referenceSourceNodeId?: string;
    psdFile?: { storageKey: string };
    content?: string;
    composerContent?: string;
    prompt?: string;
    status?: CanvasNodeStatus;
    errorDetails?: string;
    fontSize?: number;
    generationMode?: CanvasGenerationMode;
    generationType?: CanvasImageGenerationType;
    businessModule?: CanvasBusinessModule;
    sellingBaseId?: string | null;
    sellingInputsExpanded?: boolean;
    starterUpload?: boolean;
    sellingPointOrder?: string;
    imageFunction?: CanvasImageFunction;
    sourceTitle?: string;
    modelHdMethod?: CanvasModelHdMethod;
    outpaintTop?: number;
    outpaintBottom?: number;
    outpaintLeft?: number;
    outpaintRight?: number;
    model?: string;
    size?: string;
    quality?: string;
    count?: number;
    seconds?: string;
    vquality?: string;
    generateAudio?: string;
    watermark?: string;
    audioVoice?: string;
    audioFormat?: string;
    audioSpeed?: string;
    audioInstructions?: string;
    references?: string[];
    naturalWidth?: number;
    naturalHeight?: number;
    freeResize?: boolean;
    isBatchRoot?: boolean;
    batchRootId?: string;
    batchChildIds?: string[];
    batchUsesReferenceImages?: boolean;
    primaryImageId?: string;
    imageBatchExpanded?: boolean;
    storageKey?: string;
    mimeType?: string;
    bytes?: number;
    durationMs?: number;
    groupId?: string;
};

export type SeedreamLayerDocument = {
    version: 1;
    width: number;
    height: number;
    // Bottom to top, matching the shared layer editor.
    layers: { id: string; x: number; y: number; width: number; height: number; visible: boolean; locked: boolean }[];
};

export type SeedreamLayerProject = {
    assets: { id: string; name: string; storageKey: string; layer: SeedreamLayer }[];
    original: SeedreamLayerDocument;
    document: SeedreamLayerDocument;
};

export type CanvasNodeData = {
    id: string;
    type: CanvasNodeType;
    title: string;
    position: Position;
    width: number;
    height: number;
    metadata?: CanvasNodeMetadata;
};

export type CanvasConnection = {
    id: string;
    fromNodeId: string;
    toNodeId: string;
    isOutput?: boolean;
};

export type CanvasAssistantReference = {
    id: string;
    type: CanvasNodeType;
    title: string;
    dataUrl?: string;
    storageKey?: string;
    text?: string;
};

export type CanvasAssistantImage = {
    id: string;
    dataUrl: string;
    storageKey?: string;
    prompt: string;
};

export type CanvasAssistantMessage = {
    id: string;
    role: "user" | "assistant" | "system" | "tool" | "error";
    title?: string;
    text: string;
    meta?: string;
    detail?: unknown;
    references?: CanvasAssistantReference[];
};

export type CanvasAssistantSession = {
    id: string;
    title: string;
    messages: CanvasAssistantMessage[];
    createdAt: string;
    updatedAt: string;
};

export type ConnectionHandle = {
    nodeId: string;
    handleType: "source" | "target";
};

export type SelectionBox = {
    startWorldX: number;
    startWorldY: number;
    currentWorldX: number;
    currentWorldY: number;
    additive: boolean;
    initialSelectedNodeIds: string[];
};

export type ContextMenuState =
    | {
          type: "node";
          x: number;
          y: number;
          nodeId: string;
      }
    | {
          type: "connection";
          x: number;
          y: number;
          connectionId: string;
      };
