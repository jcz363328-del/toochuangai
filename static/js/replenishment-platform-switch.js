for (const nav of document.querySelectorAll(".replenishment-platform-switch")) {
    if (document.getElementById("workspace-platforms") || nav.dataset.workspace === "inline") continue;
    const prefetched = new Set();
    for (const link of nav.querySelectorAll("a:not([aria-current])")) {
        const prefetch = () => {
            if (prefetched.has(link.href) || navigator.connection?.saveData) return;
            prefetched.add(link.href);
            const hint = document.createElement("link");
            hint.rel = "prefetch";
            hint.href = link.href;
            hint.as = "document";
            document.head.append(hint);
        };
        link.addEventListener("pointerenter", prefetch);
        link.addEventListener("focus", prefetch);
        link.addEventListener("click", event => {
            if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            nav.querySelector("[aria-busy]")?.removeAttribute("aria-busy");
            link.setAttribute("aria-busy", "true");
        });
    }
    window.addEventListener("pageshow", () => nav.querySelector("[aria-busy]")?.removeAttribute("aria-busy"));
}

let workspace = document.getElementById("workspace-platforms");
const inlineNav = document.querySelector('.replenishment-platform-switch[data-workspace="inline"]');
let initialView = null;
if (!workspace && inlineNav) {
    // Keep the first page in this document so its data cache can render directly.
    const bar = inlineNav.closest(".workspace-platform-bar") || document.createElement("header");
    bar.className = "workspace-platform-bar";
    bar.append(inlineNav);
    initialView = document.createElement("div");
    initialView.id = "workspace-initial";
    for (const node of [...document.body.children]) {
        if (node !== bar && node.tagName !== "SCRIPT" && node.tagName !== "LINK") initialView.append(node);
    }
    workspace = document.createElement("main");
    workspace.id = "workspace-platforms";
    document.body.classList.add("replenishment-platform-workspace");
    document.body.append(initialView, workspace, bar);
}
if (workspace) {
    const links = [...document.querySelectorAll(".replenishment-platform-switch a")];
    const frames = new Map();
    let initialScrollY = 0;
    let navigationVersion = 0;
    const cacheDay = () => new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10);
    if (initialView) {
        initialView.dataset.day = cacheDay();
        initialView.dataset.loaded = "true";
        frames.set(location.pathname, initialView);
    }
    const prepare = link => {
        const day = cacheDay();
        let frame = frames.get(link.pathname);
        if (frame && frame.dataset.day === day) return frame;
        frame?.remove();
        frame = document.createElement("iframe");
        const url = new URL(link.href);
        url.searchParams.set("embedded", "1");
        frame.title = link.getAttribute("aria-label");
        frame.dataset.day = day;
        frame.hidden = true;
        frame.addEventListener("load", () => { frame.dataset.loaded = "true"; }, { once: true });
        frame.src = url;
        frames.set(link.pathname, frame);
        workspace.append(frame);
        return frame;
    };
    const show = async link => {
        const active = prepare(link);
        const version = ++navigationVersion;
        for (const item of links) item.removeAttribute("aria-busy");
        if (active.dataset.loaded !== "true") {
            link.setAttribute("aria-busy", "true");
            // Keep the current page visible until the next page's styles load.
            await new Promise(resolve => active.addEventListener("load", resolve, { once: true }));
        }
        if (version !== navigationVersion) return;
        link.removeAttribute("aria-busy");
        const returningToInitial = active === initialView && initialView.hidden;
        // A switch from the slow-moving report should open the other platform's
        // own report, without copying any of its filters or data between frames.
        const surface = frame => frame === initialView ? frame : frame.contentDocument;
        const previous = [...frames.values()].find(frame => !frame.hidden && frame !== active);
        const keepReport = previous && surface(previous)?.querySelector("#slowMovingView:not([hidden])");
        if (initialView && !initialView.hidden && active !== initialView) {
            initialScrollY = window.scrollY;
            for (const dialog of initialView.querySelectorAll("dialog[open]")) dialog.close();
        }
        for (const frame of frames.values()) frame.hidden = frame !== active;
        if (keepReport) surface(active)?.querySelector("#slowMovingTab")?.click();
        if (returningToInitial) window.scrollTo(0, initialScrollY);
        for (const item of links) {
            if (item === link) item.setAttribute("aria-current", "page");
            else item.removeAttribute("aria-current");
        }
    };
    const current = () => links.find(link => link.pathname === location.pathname);
    const initial = current() || links[0];
    show(initial);
    if (!navigator.connection?.saveData) {
        const queue = links.filter(link => link !== initial);
        const warmNext = () => {
            const link = queue.shift();
            if (!link) return;
            const frame = prepare(link);
            if (frame.dataset.loaded === "true") warmNext();
            else frame.addEventListener("load", warmNext, { once: true });
        };
        const frame = prepare(initial);
        let warmupScheduled = false;
        const scheduleWarmup = () => {
            if (warmupScheduled) return;
            warmupScheduled = true;
            // The document load event can precede the inventory response. Keep
            // other platforms from competing with the first table and charts.
            window.setTimeout(() => {
                if ("requestIdleCallback" in window) window.requestIdleCallback(warmNext, { timeout: 1500 });
                else warmNext();
            }, 1500);
        };
        if (initialView) {
            if (document.documentElement.dataset.replenishmentReady === "true") scheduleWarmup();
            else window.addEventListener("replenishment:data-ready", scheduleWarmup, { once: true });
        } else if (frame.dataset.loaded === "true") scheduleWarmup();
        else frame.addEventListener("load", scheduleWarmup, { once: true });
    }
    for (const link of links) {
        link.addEventListener("pointerenter", () => prepare(link));
        link.addEventListener("click", event => {
            if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            if (link.pathname !== location.pathname) history.pushState(null, "", link.href);
            show(link);
        });
    }
    window.addEventListener("popstate", () => { if (current()) show(current()); });
}
