import { useCallback, useEffect, useRef, useState } from "react";
import { App, Button, Tooltip } from "antd";
import { Maximize2, Minimize2 } from "lucide-react";
import { canvasThemes } from "@/lib/canvas-theme";
import { useAgentStore } from "@/stores/use-agent-store";
import { useThemeStore } from "@/stores/use-theme-store";

export function CanvasFullscreenButton() {
    const theme = canvasThemes[useThemeStore(state => state.theme)];
    const { message } = App.useApp();
    const [active, setActive] = useState(false);
    const restoreFrame = useRef<(() => void) | null>(null);
    const ownsFullscreen = useRef(false);

    useEffect(() => {
        const agent = useAgentStore.getState();
        if (!active || !agent.panelOpen) return;
        // Keep the mounted conversation and its unsent draft while giving the canvas the full width.
        agent.setAgentState({ panelOpen: false });
        return () => {
            const current = useAgentStore.getState();
            if (current.panelMounted && !current.panelClosing) current.openPanel();
        };
    }, [active]);

    const toggle = useCallback(async () => {
        if (restoreFrame.current) {
            restoreFrame.current();
            restoreFrame.current = null;
            setActive(false);
            return;
        }
        if (document.fullscreenElement === document.documentElement) {
            await document.exitFullscreen().catch(() => message.warning("请按 Esc 退出全屏"));
            return;
        }
        // Fullscreen the document so dialogs and menus mounted under body remain usable.
        if (document.fullscreenEnabled) {
            try {
                ownsFullscreen.current = true;
                await document.documentElement.requestFullscreen();
                return;
            } catch {
                ownsFullscreen.current = false;
            }
        }
        // A same-origin workbench can still fill its page when native fullscreen is unavailable.
        const frame = window.frameElement;
        if (frame?.tagName !== "IFRAME") {
            message.warning("当前浏览器或嵌入页面未允许全屏");
            return;
        }
        const previous = frame.getAttribute("style");
        frame.setAttribute("style", "position:fixed!important;inset:0!important;width:100vw!important;height:100dvh!important;max-width:none!important;max-height:none!important;z-index:2147483647!important;border:0");
        restoreFrame.current = () => previous === null ? frame.removeAttribute("style") : frame.setAttribute("style", previous);
        setActive(true);
    }, [message]);

    useEffect(() => {
        const sync = () => {
            const full = document.fullscreenElement === document.documentElement;
            if (!full) ownsFullscreen.current = false;
            setActive(full || !!restoreFrame.current);
        };
        const shortcut = (event: KeyboardEvent) => {
            if (event.repeat || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
            const exit = event.key === "Escape" && (restoreFrame.current || document.fullscreenElement === document.documentElement);
            if (!exit && event.key.toLowerCase() !== "f") return;
            if (Array.from(document.querySelectorAll('[role="dialog"], [role="alertdialog"]')).some(dialog => dialog.getClientRects().length)) return;
            if (!exit && event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable='true'], [role='textbox']")) return;
            event.preventDefault();
            event.stopPropagation();
            void toggle();
        };
        document.addEventListener("fullscreenchange", sync);
        window.addEventListener("keydown", shortcut, true);
        return () => {
            document.removeEventListener("fullscreenchange", sync);
            window.removeEventListener("keydown", shortcut, true);
            restoreFrame.current?.();
            if (ownsFullscreen.current && document.fullscreenElement === document.documentElement) void document.exitFullscreen().catch(() => {});
        };
    }, [toggle]);

    const label = active ? "退出全屏" : "全屏";
    return <Tooltip title={active ? "退出全屏 (Esc)" : "全屏 (F)"}>
        <Button type="text" className="!h-9 !rounded-lg !px-2" aria-label={label} aria-pressed={active}
            style={{ color: theme.node.text, background: active ? theme.toolbar.activeBg : undefined }}
            icon={active ? <Minimize2 className="size-4" /> : <Maximize2 className="size-4" />}
            onClick={() => void toggle()}>
            <span className="hidden @min-[620px]:inline">{label}</span>
        </Button>
    </Tooltip>;
}
