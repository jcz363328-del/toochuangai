// A bounded wait keeps pending saves moving during long drags and in throttled tabs.
export function whenIdle(work: () => void, timeout = 500) {
    if (typeof window.requestIdleCallback === "function") {
        const id = window.requestIdleCallback(work, { timeout });
        return () => window.cancelIdleCallback(id);
    }
    const id = window.setTimeout(work, 16);
    return () => window.clearTimeout(id);
}
