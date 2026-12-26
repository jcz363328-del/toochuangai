import localforage from "localforage";
import { whenIdle } from "@/lib/canvas/idle";
import { downloadFile, owner, signedIn } from "@/services/api/canvas-backup";

type MediaKind = "image_files" | "media_files";
const makeStore = (storeName: MediaKind, account = owner) =>
    localforage.createInstance({ name: account ? "infinite-canvas-" + account : "infinite-canvas", storeName });
export const images = makeStore("image_files");
export const media = makeStore("media_files");
const table = (key: string) => key.startsWith("image:") ? images : media;
const loading = new Map<string, Promise<Blob | null>>();
const waiting: (() => void)[] = [];
let active = 0;

export async function localFile(key: string) {
    return table(key).getItem<Blob>(key);
}

async function fetchFile(key: string, background: boolean) {
    // Leave room for generation requests and saves, even on HTTP/1.1.
    if (active >= 3) await new Promise<void>(resolve => waiting.push(resolve));
    else active++;
    try {
        const blob = await downloadFile(key, background);
        await table(key).setItem(key, blob).catch(() => undefined);
        return blob;
    } catch {
        return null;
    } finally {
        const next = waiting.shift();
        if (next) next();
        else active--;
        loading.delete(key);
    }
}

export async function readFile(key: string, background = false): Promise<Blob | null> {
    const local = await localFile(key);
    if (local || !signedIn) return local;
    const pending = loading.get(key);
    if (pending) return pending;
    const request = fetchFile(key, background);
    loading.set(key, request);
    return request;
}

// One speculative read at a time. Downloads never hold up the project upload queue.
const backlog = new Set<string>();
const failed = new Set<string>();
let caching = false;
let retry: number | undefined;
let delay = 5000;

function retryCache() {
    clearTimeout(retry);
    retry = undefined;
    cacheMedia(failed);
    failed.clear();
}

export function cacheMedia(keys: Iterable<string>) {
    if (!signedIn) return;
    for (const key of keys) backlog.add(key);
    if (caching || !backlog.size || !navigator.onLine) return;
    caching = true;
    const step = async () => {
        const key = backlog.values().next().value;
        if (key && navigator.onLine) {
            backlog.delete(key);
            if (!await readFile(key, true).catch(() => null)) failed.add(key);
            whenIdle(step);
            return;
        }
        caching = false;
        if (!failed.size) delay = 5000;
        else if (retry === undefined && navigator.onLine) {
            retry = window.setTimeout(retryCache, delay);
            delay = Math.min(60000, delay * 2);
        }
    };
    whenIdle(step);
}

if (signedIn) window.addEventListener("online", retryCache);

// Includes retry references, layer files, assistant attachments and PSDs in addition to visible nodes.
export function mediaKeys(data: unknown) {
    const result = new Set<string>();
    function visit(value: unknown) {
        if (!value || typeof value !== "object") return;
        for (const [field, item] of Object.entries(value)) {
            if (field === "storageKey" && typeof item === "string" && item) result.add(item);
            if (field === "references" && Array.isArray(item)) {
                for (const key of item) if (typeof key === "string" && /^image:[\w-]+$/.test(key)) result.add(key);
            }
            visit(item);
        }
    }
    visit(data);
    return [...result];
}

export async function copyLegacyMedia(data: unknown) {
    const oldImages = makeStore("image_files", "");
    const oldMedia = makeStore("media_files", "");
    for (const key of mediaKeys(data)) {
        if (await localFile(key)) continue;
        const blob = await (key.startsWith("image:") ? oldImages : oldMedia).getItem<Blob>(key);
        if (blob) await table(key).setItem(key, blob);
    }
}
