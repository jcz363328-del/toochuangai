import { create } from "zustand";
import { nanoid } from "nanoid";
import { localForageStorage as disk } from "@/lib/localforage-storage";
import { isAPlusWorkspace } from "@/lib/canvas/workspace";
import { whenIdle } from "@/lib/canvas/idle";
import * as api from "@/services/api/canvas-backup";
import { cacheMedia, copyLegacyMedia, images, localFile, media, mediaKeys } from "@/services/canvas-media";
import type { CanvasProject } from "./use-canvas-store";

const legacyKey = isAPlusWorkspace ? "infinite-canvas:a_plus_canvas_store" : "infinite-canvas:canvas_store";
const assetsKey = "infinite-canvas:asset_store";
const claimed = (key: string) => key + ":claimed";
export const canvasKey = api.scopeKey(legacyKey);
type Version = { rev: string; dirty?: boolean; deleted?: boolean };
type Status = { label: string; error: boolean; legacy: number; legacyAssets: number; changed: number; busy: boolean; restoring: boolean };
export const useBackupStatus = create<Status>(() => ({
    label: api.signedIn ? "正在核对备份" : api.owner ? "登录未验证" : "仅本机保存",
    error: !!api.owner && !api.signedIn, legacy: 0, legacyAssets: 0, changed: 0, busy: false, restoring: api.signedIn,
}));
const status = useBackupStatus.setState;
let projects: CanvasProject[] = [];
let versions: Record<string, Version> = Object.create(null);
let applyProjects: ((items: CanvasProject[]) => void) | undefined;
let writeChain = Promise.resolve();
let writeQueued = false;
const serialized = new WeakMap<CanvasProject, string>();
let localError = false;
let saveTimer: number | undefined;
let cancelIdleSave: (() => void) | undefined;
let syncTimer: number | undefined;
let cancelIdleSync: (() => void) | undefined;
let firstEditAt = 0;
let syncing = false;
let rerun = false;
let refresh = true;
let changed: api.IndexEntry[] = [];
let retryDelay = 3000;
const cachedFiles = new Set<string>();

function writeLocal() {
    clearTimeout(saveTimer);
    saveTimer = undefined;
    cancelIdleSave?.();
    cancelIdleSave = undefined;
    if (writeQueued) return writeChain;
    writeQueued = true;
    writeChain = writeChain.then(async () => {
        writeQueued = false;
        // Keep the existing disk format, serializing only changed project objects.
        const items = projects.map(project => {
            const cached = serialized.get(project);
            if (cached) return cached;
            const json = JSON.stringify(project);
            serialized.set(project, json);
            return json;
        });
        const json = '{"state":{"projects":[' + items.join(",") + ']},"version":0,"backup":' + JSON.stringify(versions) + '}';
        await disk.setItem(canvasKey, json);
        localError = false;
    }).catch(() => {
        localError = true;
        status({ label: "本地保存失败，请检查空间", error: true });
    });
    return writeChain;
}

function queueLocal() {
    if (saveTimer !== undefined || cancelIdleSave) return;
    saveTimer = window.setTimeout(() => {
        saveTimer = undefined;
        cancelIdleSave = whenIdle(writeLocal, 250);
    }, 160);
}

function schedule(ms?: number) {
    if (!api.signedIn) return;
    if (ms === undefined) {
        const now = Date.now();
        firstEditAt ||= now;
        ms = Math.min(1200, Math.max(0, firstEditAt + 5000 - now));
        if (!ms && cancelIdleSync) return;
    }
    clearTimeout(syncTimer);
    cancelIdleSync?.();
    cancelIdleSync = undefined;
    syncTimer = window.setTimeout(() => {
        cancelIdleSync = whenIdle(synchronize);
    }, ms);
}

// React shares unchanged subtrees. Stop at the first edit without serializing both snapshots per pointer event.
export function sameContent(a: unknown, b: unknown, key = ""): boolean {
    if (a === b || key === "updatedAt") return true;
    if (typeof a === "string" && typeof b === "string") {
        return a.startsWith("blob:") && b.startsWith("blob:") && ["content", "dataUrl", "url", "coverUrl"].includes(key);
    }
    if (!a || !b || typeof a !== "object" || typeof b !== "object") return false;
    if (Array.isArray(a) || Array.isArray(b)) {
        return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((value, i) => sameContent(value, b[i]));
    }
    const left = a as Record<string, unknown>, right = b as Record<string, unknown>;
    return Object.keys(left).every(k => {
        // A temporarily uncached blob has an empty URL, but its storage key is still authoritative.
        if (left.storageKey && left.storageKey === right.storageKey && (k === "content" || k === "dataUrl")
            && (!left[k] || String(left[k]).startsWith("blob:")) && (!right[k] || String(right[k]).startsWith("blob:"))) return true;
        return sameContent(left[k], right[k], k);
    })
        && Object.keys(right).every(k => k in left || right[k] === undefined || k === "updatedAt");
}

export function storeProjects(next: CanvasProject[]) {
    if (projects === next || !applyProjects) return;
    let edited = false;
    const before = new Map(projects.map(project => [project.id, project]));
    for (const project of next) {
        const prev = before.get(project.id);
        before.delete(project.id);
        if (prev === project || (prev && sameContent(prev, project))) continue;
        versions[project.id] = { rev: versions[project.id]?.rev || "", dirty: true };
        edited = true;
    }
    for (const id of before.keys()) versions[id] = { rev: versions[id]?.rev || "", dirty: true, deleted: true };
    projects = next;
    if (!edited && !before.size) return;
    queueLocal();
    if (api.signedIn) {
        if (useBackupStatus.getState().label !== "等待备份") status({ label: "等待备份", error: false });
        schedule();
    }
}

let receiving = false;
let restoreDelay = 3000;
let restoreTimer: number | undefined;
const missingProjects = new Map<string, api.IndexEntry>();

// Deliver the requested canvas first. The remaining library must never block saving an open canvas.
async function restoreMissing() {
    if (receiving) return;
    receiving = true;
    clearTimeout(restoreTimer);
    let received = false;
    try {
        for (const [id, entry] of missingProjects) {
            try {
                const { project, rev } = await api.getProject(id, projects.length > 0 && !location.pathname.endsWith("/canvas/" + id));
                if (project.id !== id) throw new Error("服务器项目不匹配");
                if (missingProjects.get(id) !== entry) continue;
                missingProjects.delete(id);
                const local = versions[id];
                if (local && (local.dirty || !local.deleted)) continue;
                versions[id] = { rev };
                projects = [...projects, project];
                applyProjects?.(projects);
                queueLocal();
                received = true;
                whenIdle(() => cacheMedia(mediaKeys(project)));
            } catch {
                // Keep the entry pending and try the next project before retrying this one.
            }
        }
        // Mark the library restored only after the last batch is durable across a reload.
        if (received) await writeLocal();
    } finally {
        receiving = false;
        status({ restoring: false });
        if (missingProjects.size) {
            status({ label: "恢复待重试", error: true });
            restoreTimer = window.setTimeout(refreshBackup, restoreDelay);
            restoreDelay = Math.min(60000, restoreDelay * 2);
        } else restoreDelay = 3000;
    }
}

function pullMissing(entries: api.IndexEntry[]) {
    changed = [];
    let modified = false;
    const remoteIds = new Set(entries.map(entry => entry.id));
    // A newly provisioned server can be seeded from a full local copy. Explicit deletions have a tombstone.
    for (const project of projects) {
        if (!remoteIds.has(project.id)) {
            versions[project.id] = { rev: "", dirty: true };
            cachedFiles.clear();
        }
    }
    missingProjects.clear();
    const directId = location.pathname.match(/\/canvas\/([^/]+)$/)?.[1];
    const direct = entries.find(entry => entry.id === directId);
    for (const item of direct ? [direct, ...entries.filter(row => row !== direct)] : entries) {
        const local = versions[item.id];
        if (local?.dirty) continue;
        if (item.deleted) {
            if (local && !local.deleted) {
                projects = projects.filter(p => p.id !== item.id);
                versions[item.id] = { rev: item.rev, deleted: true };
                modified = true;
            }
            continue;
        }
        if (local && !local.deleted) {
            if (local.rev !== item.rev) changed.push(item);
            continue;
        }
        missingProjects.set(item.id, item);
    }
    if (modified) {
        applyProjects?.(projects);
        queueLocal();
    }
    status({ changed: changed.length, restoring: missingProjects.size > 0 });
    void restoreMissing();
}

export async function loadProjects() {
    const raw = await disk.getItem(canvasKey);
    if (raw) {
        try {
            const stored = JSON.parse(raw);
            if (!Array.isArray(stored?.state?.projects)) throw new Error("画布数据格式无效");
            projects = stored.state.projects;
            versions = Object.assign(Object.create(null), stored.backup || {});
            for (const { id } of projects) versions[id] ??= { rev: "", dirty: true };
        } catch (error) {
            if (!api.signedIn) throw error;
            await disk.setItem(canvasKey + ":recovery:" + Date.now(), raw);
            projects = [];
            versions = Object.create(null);
        }
    }
    return { state: { projects }, version: 0 };
}

export function startBackup(apply: (items: CanvasProject[]) => void) {
    if (applyProjects) return;
    applyProjects = apply;
    const flush = () => {
        if (saveTimer !== undefined || cancelIdleSave) void writeLocal();
        if (api.signedIn && !syncing && Object.values(versions).some(v => v.dirty)) void synchronize();
    };
    window.addEventListener("pagehide", flush);
    document.addEventListener("visibilitychange", () => document.hidden ? flush() : refreshBackup());
    if (!api.signedIn) return;
    window.addEventListener("online", refreshBackup);
    whenIdle(() => void countLegacy().catch(() => status({ label: "旧版画布读取失败，原数据已保留", error: true })));
    // Resume interrupted downloads, one local project per idle slot.
    const remaining = projects.filter(p => !versions[p.id]?.dirty);
    if (remaining.length) whenIdle(async () => {
        const available = new Set((await Promise.all([images.keys(), media.keys()]).catch(() => [])).flat());
        function resumeCache() {
            const project = remaining.shift();
            if (!project) return;
            cacheMedia(mediaKeys(project).filter(key => !available.has(key)));
            if (remaining.length) whenIdle(resumeCache);
        }
        whenIdle(resumeCache);
    });
    schedule(50);
}

async function push(id: string, current: Version) {
    const project = projects.find(p => p.id === id);
    if (!project && !current.deleted) return;
    if (project) {
        const keys = mediaKeys(project).filter(key => !cachedFiles.has(key));
        if (keys.length) {
            const missing = await api.missingFiles(keys);
            for (const key of missing) {
                const blob = await localFile(key);
                if (!blob) throw new api.BackupError(422, "素材缺失，已保留本地画布");
                await api.uploadFile(key, blob);
            }
            keys.forEach(key => cachedFiles.add(key));
        }
    }
    if (versions[id] !== current) { rerun = true; return; }
    let saved;
    try {
        saved = await api.putProject(id, current.rev, project);
    } catch (e) {
        if (!(e instanceof api.BackupError) || e.status !== 409) throw e;
        const head = (await api.index()).projects.find(row => row.id === id);
        if (versions[id] !== current) { rerun = true; return; }
        if (!head || !project) {
            // A stale offline deletion must never erase a newer remote edit.
            delete versions[id];
            refresh = rerun = true;
            return;
        }
        saved = await api.putProject(id, current.rev, project, head.rev);
    }
    if (!saved.rev) throw new Error("备份服务未就绪");
    const latest = versions[id];
    if (latest === current) versions[id] = { rev: saved.rev, deleted: current.deleted };
    else if (latest) { latest.rev = saved.rev; rerun = true; }
    if (saved.copy) refresh = rerun = true;
    changed = changed.filter(item => item.id !== id);
    queueLocal();
}

async function synchronize() {
    if (!api.signedIn) return;
    if (syncing) { rerun = true; return; }
    clearTimeout(syncTimer);
    cancelIdleSync?.();
    cancelIdleSync = undefined;
    firstEditAt = 0;
    syncing = true;
    status({ label: "正在备份", error: false, busy: true });
    let failure: unknown;
    try {
        if (refresh) {
            refresh = false;
            try { pullMissing((await api.takeIndex()).projects); }
            catch (e) { status({ restoring: false }); refresh = true; failure = e; }
        }
        for (const [id, version] of Object.entries(versions)) {
            if (!version.dirty) continue;
            try { await push(id, version); }
            catch (e) { failure = e; }
        }
        if (saveTimer !== undefined || cancelIdleSave) await writeLocal();
        else await writeChain;
        if (failure) throw failure;
        if (localError) await writeLocal();
        if (localError) throw new api.BackupError(507, "本地保存失败，请检查空间");
        retryDelay = 3000;
        const pending = Object.values(versions).some(v => v.dirty);
        status({ label: pending ? "等待备份" : changed.length ? "服务器有更新" : "已备份", changed: changed.length });
        if (pending) rerun = true;
    } catch (e) {
        status({ label: e instanceof api.BackupError ? e.message : "备份待重试", error: true });
        schedule(retryDelay);
        retryDelay = Math.min(60000, retryDelay * 2);
    } finally {
        syncing = false;
        status({ busy: false });
        if (rerun) { rerun = false; schedule(100); }
    }
}

export function refreshBackup() {
    if (!api.signedIn) return;
    refresh = true;
    void synchronize();
}

async function countLegacy() {
    const readOld = async (key: string) => localStorage.getItem(claimed(key)) ? null : disk.getItem(key);
    const raw = await readOld(legacyKey);
    const assets = await readOld(assetsKey);
    status({ legacy: raw ? JSON.parse(raw).state.projects.length : 0, legacyAssets: assets ? JSON.parse(assets).state.assets.length : 0 });
}

export async function importLegacy() {
    if (!api.signedIn || !applyProjects) return;
    const raw = localStorage.getItem(claimed(legacyKey)) ? null : await disk.getItem(legacyKey);
    const legacy: CanvasProject[] = raw ? JSON.parse(raw).state.projects : [];
    await copyLegacyMedia(legacy);
    if (!localStorage.getItem(claimed(assetsKey))) {
        const assets = await disk.getItem(assetsKey);
        if (assets) {
            const old = JSON.parse(assets).state.assets;
            const existing = await disk.getItem(api.scopeKey(assetsKey));
            const current = existing ? JSON.parse(existing).state.assets : [];
            await copyLegacyMedia(old);
            const ids = new Set(current.map((item: { id: string }) => item.id));
            await disk.setItem(api.scopeKey(assetsKey), JSON.stringify({ version: 0, state: { assets: [
                ...current, ...old.filter((item: { id: string }) => !ids.has(item.id)),
            ] } }));
            localStorage.setItem(claimed(assetsKey), api.owner);
            const { useAssetStore } = await import("@/stores/use-asset-store");
            await useAssetStore.persist.rehydrate();
        }
    }
    if (!legacy.length || localStorage.getItem(claimed(legacyKey))) return countLegacy();
    const additions: CanvasProject[] = [];
    for (const item of legacy) {
        const prev = projects.find(p => p.id === item.id);
        if (prev && sameContent(prev, item)) continue;
        additions.push(versions[item.id] ? { ...item, id: nanoid(), title: item.title + " · 本地旧版" } : item);
    }
    applyProjects([...additions, ...projects]);
    await writeLocal();
    if (localError) throw new Error("本地保存失败");
    localStorage.setItem(claimed(legacyKey), api.owner);
    status({ legacy: 0, legacyAssets: 0 });
    refreshBackup();
}

// Local always wins on open. A user can explicitly adopt a newer server snapshot from the library.
export async function adoptUpdates() {
    if (!applyProjects) return;
    for (const item of changed) {
        const { project, rev } = await api.getProject(item.id);
        if (versions[item.id]?.dirty) continue;
        const previous = projects.find(p => p.id === item.id);
        if (!previous) continue;
        cacheMedia(mediaKeys(project));
        versions[item.id] = { rev };
        projects = projects.map(p => p.id === item.id ? project : p);
        if (!sameContent(previous, project)) {
            applyProjects([{ ...previous, id: nanoid(), title: previous.title + " · 本地副本" }, ...projects]);
        } else applyProjects(projects);
        await writeLocal();
    }
    refreshBackup();
}
