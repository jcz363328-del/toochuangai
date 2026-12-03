for (const nav of document.querySelectorAll(".replenishment-platform-switch")) {
    if (document.getElementById("workspace-platforms")) continue;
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

const workspace = document.getElementById("workspace-platforms");
if (workspace) {
    const links = [...document.querySelectorAll(".replenishment-platform-switch a")];
    const frames = new Map();
    const cacheDay = () => new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10);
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
    const show = link => {
        const active = prepare(link);
        for (const frame of frames.values()) frame.hidden = frame !== active;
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
        const scheduleWarmup = () => {
            if ("requestIdleCallback" in window) window.requestIdleCallback(warmNext, { timeout: 1500 });
            else window.setTimeout(warmNext, 250);
        };
        if (frame.dataset.loaded === "true") scheduleWarmup();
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
