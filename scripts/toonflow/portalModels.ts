import { createHmac } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import type { MediaModel } from "@toonflow/tools-scaffold/runtime";

// This service credential only works on the private loopback adapter. Upstream
// API keys stay in Python, outside Toonflow settings, plugin sources and JSON.
const apiUrl = "http://127.0.0.1:8502/_toonflow/v1";
const apiKey = createHmac("sha256", process.env.TOONFLOW_PROXY_KEY!).update("toonflow:models:v1").digest("hex");
type Catalog = {
  text: { id: string; label: string; reasoningEfforts: false }[];
  media: Omit<MediaModel, "providerId" | "providerLabel">[];
};
let catalog: Catalog = { text: [], media: [] };
let expires = 0;
let pending: Promise<void> | undefined;

export async function refreshPortalModels() {
  if (Date.now() < expires) return;
  if (!pending) pending = (async () => {
    try {
      const response = await fetch(apiUrl + "/catalog", {
        method: "POST", headers: { Authorization: "Bearer " + apiKey },
        redirect: "error", signal: AbortSignal.timeout(3000),
      });
      if (!response.ok) throw new Error("Model service unavailable");
      const data = await response.json() as Catalog;
      if (!Array.isArray(data.text) || !Array.isArray(data.media)) throw new Error("Invalid model catalog");
      catalog = data;
      expires = Date.now() + 60000;
    } catch {
      // Keep independent custom providers usable while Xiaoha restarts.
      expires = Date.now() + 3000;
      console.warn("图创模型目录暂不可用，请检查小哈画布服务");
    } finally { pending = undefined; }
  })();
  return pending;
}

export function portalTextProviders() {
  return catalog.text.length ? [{
    id: "tuChuang", label: "图创 AI", apiUrl, apiKey, protocol: "openai-completions" as const, models: catalog.text,
  }] : [];
}

// Retry only a pre-stream refusal from our text adapter. Never rerun a scene
// tool, a completed turn or a media job. Cancellation also stops the wait.
export async function requestPortalText(
  send: () => Promise<Response>, signal?: AbortSignal | null, onRetry?: () => void,
) {
  const delays = [10, 20, 40];
  let remaining = 75;
  for (let attempt = 0; ; attempt++) {
    signal?.throwIfAborted();
    const response = await send();
    if (response.status !== 429) return response;
    const body = await response.json().catch(() => null) as {
      error?: { code?: string; retry_after?: number; message?: string };
    } | null;
    const error = body?.error;
    const fallback = delays[attempt];
    const delay = Math.max(1, error?.retry_after || fallback || 0);
    if (error?.code !== "rate_limit_exceeded" || !fallback || !Number.isFinite(delay) || delay > remaining) {
      return Response.json({ error: { message: error?.message || "文本模型请求过多，请稍后再试。" } }, { status: 429 });
    }
    remaining -= delay;
    onRetry?.();
    await sleep(delay * 1000, undefined, { signal: signal ?? undefined });
  }
}

export async function portalMediaModels(): Promise<MediaModel[]> {
  await refreshPortalModels();
  return catalog.media.map(model => ({ ...model, providerId: "tuChuang", providerLabel: "图创 AI" }));
}

// Only the bundled provider can receive this config. Never resolve its code
// from the editable provider directory or accept an endpoint from the canvas.
export function portalMediaConfig() {
  return { apiUrl, token: apiKey };
}

export const portalMediaSource = String.raw`
async function request(context, path, body) {
  const response = await context.tool.fetch(context.config.apiUrl + path, {
    method: "POST", redirect: "error",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + context.config.token },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message || "图创模型请求失败");
  return data;
}

async function waitForVideo(context, receipt) {
  const deadline = Date.now() + 1800000;
  while (Date.now() < deadline) {
    context.signal?.throwIfAborted();
    const result = await request(context, "/videoStatus", receipt);
    if (result.assets) return result.assets;
    if (result.failed) throw Object.assign(new Error("Seedance 生成失败或已取消"), { code: "MEDIA_TASK_FAILED" });
    await new Promise(resolve => setTimeout(resolve, 5000));
  }
  throw new Error("视频仍在生成，请稍后查询原任务");
}

export default {
  id: "tuChuang", label: "图创 AI", rules: [], models: [],
  async generateImage(input) {
    return (await request(this, "/image", input)).assets;
  },
  async generateVideo(input) {
    const receipt = await request(this, "/video", input);
    await this.saveTaskData?.(receipt);
    return waitForVideo(this, receipt);
  },
  async resumeTask(receipt) {
    return waitForVideo(this, receipt);
  },
};
`;
