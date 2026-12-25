import { useId, useLayoutEffect, useRef, useState, type PointerEvent } from "react";
import { createPortal } from "react-dom";
import { Button, Input } from "antd";
import { canvasThemes } from "@/lib/canvas-theme";
import { coordinateMark } from "@/lib/canvas/seedream-tools";
import { useThemeStore } from "@/stores/use-theme-store";
import type { CanvasSeedreamSettings, SeedreamMark } from "@/types/canvas";

const tools: { value: SeedreamMark["type"]; label: string }[] = [
    { value: "arrow", label: "箭头" }, { value: "rect", label: "框线" }, { value: "ellipse", label: "圈选" },
    { value: "brush", label: "画笔" }, { value: "point", label: "点选" },
];

export function CanvasSeedreamMarkEditor({ dataUrl, markTarget, scale = 1, stretch, maxImageHeight, settings, disabled, onChange }: {
    dataUrl: string;
    markTarget?: HTMLDivElement | null;
    scale?: number;
    stretch?: boolean;
    maxImageHeight: number;
    settings: CanvasSeedreamSettings;
    disabled: boolean;
    onChange: (settings: CanvasSeedreamSettings) => void;
}) {
    const theme = canvasThemes[useThemeStore((state) => state.theme)];
    const markerId = useId();
    const [tool, setTool] = useState<SeedreamMark["type"]>("arrow");
    const [draft, setDraft] = useState<SeedreamMark | null>(null);
    const [coordinate, setCoordinate] = useState("");
    const drawing = useRef<SeedreamMark | null>(null);
    const [aspect, setAspect] = useState(1);
    const [frame, setFrame] = useState({ width: 0, height: 0 });
    useLayoutEffect(() => {
        if (!markTarget) return;
        const observer = new ResizeObserver(([entry]) => {
            setFrame({ width: entry.contentRect.width, height: entry.contentRect.height });
        });
        observer.observe(markTarget);
        return () => observer.disconnect();
    }, [markTarget]);
    const marks = settings.marks || [];
    const regionNotes = settings.regionNotes || {};
    const totalPoints = marks.reduce((total, mark) => total + mark.points.length, 0);
    const parsed = coordinateMark(coordinate);
    const canAdd = !disabled && parsed && marks.length < 40 && totalPoints + parsed.points.length <= 10000;
    const addCoordinate = () => {
        if (!parsed || !canAdd) return;
        onChange({ ...settings, marks: [...marks, parsed] });
        setCoordinate("");
    };
    const setDrawing = (mark: SeedreamMark | null) => { drawing.current = mark; setDraft(mark); };
    const clear = (all: boolean) => onChange({ ...settings, marks: all ? [] : marks.slice(0, -1),
        regionNotes: all ? {} : Object.fromEntries(Object.entries(regionNotes).filter(([key]) => Number(key) < marks.length - 1)) });
    const move = (event: PointerEvent<SVGSVGElement>) => {
        const current = drawing.current;
        if (!current || disabled) return;
        const point = readPoint(event);
        if (current.type === "point") return;
        if (current.type === "brush" && (current.points.length >= 2000 || totalPoints + current.points.length >= 10000)) return;
        setDrawing({ ...current, points: current.type === "brush" ? [...current.points, point] : [current.points[0], point] });
    };
    const finish = (event: PointerEvent<SVGSVGElement>) => {
        move(event);
        const current = drawing.current;
        setDrawing(null);
        if (!current || disabled) return;
        const [start, end] = current.points;
        if (current.type === "rect" || current.type === "ellipse") {
            if (start[0] === end[0] || start[1] === end[1]) return;
            current.points = [[Math.min(start[0], end[0]), Math.min(start[1], end[1])], [Math.max(start[0], end[0]), Math.max(start[1], end[1])]];
        }
        if (current.type === "arrow" && Math.hypot(end[0] - start[0], end[1] - start[1]) < 4) return;
        onChange({ ...settings, marks: [...marks, current] });
    };

    // Match the node's object-contain / object-fill box, excluding any letterboxing.
    const inline = markTarget !== undefined;
    const width = stretch ? frame.width : Math.min(frame.width, frame.height * aspect);
    const height = stretch ? frame.height : Math.min(frame.height, frame.width / aspect);
    const w = inline ? Math.max(1, width * scale) : 440;
    const h = inline ? Math.max(1, height * scale) : 440 / aspect;
    const project = ([x, y]: [number, number]) => [x * w / 1000, y * h / 1000];
    const surface = <div className="relative select-none" style={inline ? { width, height } : undefined}>
        <img src={dataUrl} alt="待标记原图" draggable={false} className={inline ? "block h-full w-full" : "block w-full"}
            onLoad={({ currentTarget }) => setAspect(currentTarget.naturalWidth / currentTarget.naturalHeight)} />
        <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-label="在原图上绘制编辑标记"
            className="absolute inset-0 h-full w-full touch-none cursor-crosshair"
            onPointerDown={(event) => {
                if (event.button !== 0 || !event.isPrimary) return;
                event.preventDefault(); event.stopPropagation();
                if (disabled || marks.length >= 40 || totalPoints > 9998) return;
                event.currentTarget.setPointerCapture(event.pointerId);
                const point = readPoint(event);
                setDrawing({ type: tool, points: tool === "point" ? [point] : [point, point] });
            }}
            onPointerMove={event => { if (event.isPrimary) move(event); }}
            onPointerUp={event => { if (event.isPrimary && drawing.current) finish(event); }}
            onLostPointerCapture={() => setDrawing(null)}
            onDoubleClick={event => event.stopPropagation()}>
            <defs><marker id={markerId} markerWidth="6" markerHeight="5" refX="5" refY="2.5" orient="auto" markerUnits="strokeWidth"><path d="M0,0 L6,2.5 L0,5 Z" fill="#ff3030" /></marker></defs>
            {[...marks, ...(draft ? [draft] : [])].map((mark, index) => {
                const start = project(mark.points[0]);
                const end = project(mark.points[mark.points.length - 1]);
                const x = Math.min(start[0], end[0]), y = Math.min(start[1], end[1]);
                const anchor = mark.type === "arrow" ? end : start;
                return <g key={index} fill="none" stroke="#ff3030" strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round">
                    {mark.type === "rect" ? <rect x={x} y={y} width={Math.abs(end[0] - start[0])} height={Math.abs(end[1] - start[1])} />
                        : mark.type === "ellipse" ? <ellipse cx={(start[0] + end[0]) / 2} cy={(start[1] + end[1]) / 2} rx={Math.abs(end[0] - start[0]) / 2} ry={Math.abs(end[1] - start[1]) / 2} />
                        : mark.type === "point" ? <circle cx={start[0]} cy={start[1]} r="4" fill="#ff3030" />
                        : <polyline points={mark.points.map(project).join(" ")} markerEnd={mark.type === "arrow" ? `url(#${markerId})` : undefined} />}
                    <text x={Math.min(anchor[0] + 6, w - 20)} y={Math.max(16, anchor[1] - 6)} fill="#ffe468" paintOrder="stroke" fontSize="15" fontWeight="bold">{index + 1}</text>
                </g>;
            })}
        </svg>
    </div>;

    return <div className="mb-3 space-y-2" onKeyDown={(event) => { if (event.key !== "Escape") event.stopPropagation(); }}>
        {inline && <p className="text-xs opacity-75">直接在原图上标记，滚轮缩放，按住鼠标中键平移。</p>}
        <div className="flex flex-wrap gap-1">
            {tools.map(({ value, label }) => <Button key={value} size="small" disabled={disabled} type={tool === value ? "primary" : "default"} onClick={() => setTool(value)}>{label}</Button>)}
            <Button size="small" disabled={disabled || !marks.length} onClick={() => clear(false)}>撤销</Button>
            <Button size="small" disabled={disabled || !marks.length} onClick={() => clear(true)}>清空</Button>
        </div>
        <details className="text-xs">
            <summary className="cursor-pointer">输入坐标</summary>
            <p className="my-1.5 opacity-75">左上角为 (0, 0)，右下角为 (999, 999)。输入一个点或矩形的两个对角点。</p>
            <div className="flex items-center gap-2">
                <Input size="small" aria-label="编辑坐标" placeholder="如 120,300 或 120,300,500,750" value={coordinate}
                    disabled={disabled} status={coordinate && !parsed ? "error" : undefined}
                    onChange={event => setCoordinate(event.target.value)} onPressEnter={addCoordinate} />
                <Button size="small" disabled={!canAdd} onClick={addCoordinate}>添加标记</Button>
            </div>
            {coordinate && !parsed && <p role="alert" className="mt-1">请填 2 或 4 个 0–999 的整数，矩形的宽高都要大于 0。</p>}
        </details>
        {inline ? (markTarget && createPortal(surface, markTarget)) : (
            <div className="overflow-auto overscroll-contain rounded-lg border" style={{ maxHeight: maxImageHeight, borderColor: theme.node.stroke, background: theme.node.fill }}>
                {surface}
            </div>
        )}
        <p className="text-xs opacity-65">已保存 {marks.length}/40 个标记。可逐项填写要求，也可在下方统一描述。</p>
        <div className="max-h-44 space-y-2 overflow-y-auto">
            {marks.map((_, index) => <label key={index} className="flex items-center gap-2">
                <span className="shrink-0 text-xs font-medium">标记 {index + 1}</span>
                <Input size="small" disabled={disabled} data-mark-index={index} aria-label={`标记 ${index + 1} 的编辑要求`}
                    placeholder="例如改为浅蓝色" value={regionNotes[String(index)] || ""}
                    onChange={(event) => onChange({ ...settings, regionNotes: { ...regionNotes, [String(index)]: event.target.value } })} />
            </label>)}
        </div>
    </div>;
}

function readPoint(event: PointerEvent<SVGSVGElement>): [number, number] {
    const rect = event.currentTarget.getBoundingClientRect();
    return [Math.max(0, Math.min(999, Math.round((event.clientX - rect.left) / rect.width * 1000))), Math.max(0, Math.min(999, Math.round((event.clientY - rect.top) / rect.height * 1000)))];
}
