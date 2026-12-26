import { isAPlusWorkspace } from "@/lib/canvas/workspace";
import type { CanvasProject } from "@/stores/canvas/use-canvas-store";

const workspace = isAPlusWorkspace ? "a_plus" : "canvas";
const params = new URLSearchParams(location.search);
const guest = (name: string) => !name || ["访客", "guest"].includes(name.toLowerCase());

export type IndexEntry = { id: string; rev: string; deleted: boolean };
type Index = { owner: string; projects: IndexEntry[] };
export class BackupError extends Error {
    constructor(public status: number, message: string) { super(message); }
}

async function identity() {
    const user = params.get("auth_user")?.trim() || "";
    const signature = params.get("auth_token");
    if (signature && !guest(user)) {
        const bytes = new TextEncoder().encode(JSON.stringify([user, signature]));
        const token = "xh1." + btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
        return { user, token };
    }
    // The portal can also open /canvas directly without an embedded Xiaoha URL.
    try {
        const response = await fetch("/api/infinite-canvas/session", { cache: "no-store", redirect: "error", signal: AbortSignal.timeout(3000) });
        const value = response.ok && await response.json();
        if (value?.user && !guest(value.user) && value.token?.startsWith("xh1.")) return { user: String(value.user), token: String(value.token) };
    } catch { /* Standalone canvas without the portal uses local storage. */ }
}

const login = await identity();
async function request(op: string, key = "", body?: Blob | object, background = false) {
    if (!login) throw new BackupError(403, "请从小哈登录后再试");
    const query = new URLSearchParams({ workspace, op, key });
    const response = await fetch(import.meta.env.BASE_URL + "api/canvas-store?" + query, {
        method: body ? "POST" : "GET", cache: "no-store", priority: background || body ? "low" : "auto",
        headers: { Authorization: "Bearer " + login.token, ...(body && !(body instanceof Blob) ? { "Content-Type": "application/json" } : {}) },
        body: body instanceof Blob ? body : body ? JSON.stringify(body) : undefined,
        signal: AbortSignal.timeout(op === "file" ? 180000 : op === "index" ? 6000 : 45000),
    });
    if (!response.ok) {
        const error = await response.json().catch(() => null);
        throw new BackupError(response.status, error?.message || "服务器暂不可用");
    }
    if (op === "file" && !body) {
        if (response.headers.get("Content-Type")?.includes("text/html")) throw new Error("素材服务未就绪");
        return response.blob();
    }
    return response.json();
}

export async function index(): Promise<Index> {
    const result = await request("index");
    if (!/^[a-f0-9]{64}$/.test(result?.owner) || !Array.isArray(result?.projects)) throw new Error("备份服务未就绪");
    return result;
}

let initial: Index | undefined;
async function accountScope() {
    if (!login) return "";
    // Cache only an opaque binding to a previously verified login. A user name alone never unlocks a local library.
    let proof = "";
    if (crypto.subtle) {
        const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(login.token));
        proof = "canvas-session:" + btoa(String.fromCharCode(...new Uint8Array(digest)));
        const cached = localStorage.getItem(proof);
        if (cached && /^[a-f0-9]{64}$/.test(cached)) return cached;
    }
    try {
        initial = await index();
        if (proof) localStorage.setItem(proof, initial.owner);
        return initial.owner;
    } catch {
        // Never load someone else's legacy data for a rejected or unverified login.
        return "unverified";
    }
}

export const owner = await accountScope();
export const signedIn = Boolean(owner) && owner !== "unverified";
export const accountLabel = login?.user || "";
export const scopeKey = (key: string) => owner ? key + ":user:" + owner : localStorage.getItem(key + ":claimed") ? key + ":guest" : key;
export const takeIndex = () => {
    const value = initial;
    initial = undefined;
    return value ? Promise.resolve(value) : index();
};
export const getProject = (id: string, background = false): Promise<{ project: CanvasProject; rev: string }> =>
    request("project", id, undefined, background);
export const putProject = (id: string, base: string, project?: CanvasProject, preserve?: string): Promise<{ rev: string; copy?: string }> =>
    request("project", "", { id, base, project, deleted: !project, preserve });
export const missingFiles = async (keys: string[]): Promise<string[]> => (await request("missing", "", { keys })).missing;
export const uploadFile = (key: string, blob: Blob) => request("file", key, blob);
export const downloadFile = (key: string, background: boolean): Promise<Blob> => request("file", key, undefined, background);
