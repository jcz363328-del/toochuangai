import { useId, useRef, useState, type PointerEvent } from "react";
import { Button, Input } from "antd";
import { canvasThemes } from "@/lib/canvas-theme";
import { useThemeStore } from "@/stores/use-theme-store";
import type { CanvasSeedreamSettings, SeedreamMark } from "@/types/canvas";

const tools: { value: SeedreamMark["type"]; label: string }[] = [
    { value: "arrow", label: "箭头" }, { value: "rect", label: "框线" }, { value: "ellipse", label: "圈选" },
    { value: "brush", label: "画笔" }, { value: "point", label: "点选" },
];

export function CanvasSeedreamMarkEditor({ dataUrl, settings, disabled, onChange }: {
    dataUrl: string;
    settings: CanvasSeedreamSettings;
    disabled: boolean;
    onChange: (settings: CanvasSeedreamSettings) => void;
}) {
    const theme = canvasThemes[useThemeStore((state) => state.theme)];
    const markerId = useId();
    const [tool, setTool] = useState<SeedreamMark["type"]>("arrow");
    const [draft, setDraft] = useState<SeedreamMark | null>(null);
    const drawing = useRef<SeedreamMark | null>(null);
    const marks = settings.marks || [];
    const regionNotes = settings.regionNotes || {};
    const totalPoints = marks.reduce((total, mark) => total + mark.points.length, 0);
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

    return <div className="mb-3 space-y-2" onKeyDown={(event) => event.stopPropagation()}>
        <div className="flex flex-wrap gap-1">
            {tools.map(({ value, label }) => <Button key={value} size="small" disabled={disabled} type={tool === value ? "primary" : "default"} onClick={() => setTool(value)}>{label}</Button>)}
            <Button size="small" disabled={disabled || !marks.length} onClick={() => clear(false)}>撤销</Button>
            <Button size="small" disabled={disabled || !marks.length} onClick={() => clear(true)}>清空</Button>
        </div>
        <div className="max-h-80 overflow-auto rounded-lg border" style={{ borderColor: theme.node.stroke, background: theme.node.fill }}>
            <div className="relative select-none">
                <img src={dataUrl} alt="待标记原图" draggable={false} className="block w-full" />
                <svg viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-label="在原图上绘制编辑标记"
                    className="absolute inset-0 h-full w-full touch-none cursor-crosshair"
                    onPointerDown={(event) => {
                        event.preventDefault(); event.stopPropagation();
                        if (disabled || event.button !== 0 || marks.length >= 40 || totalPoints > 9998) return;
                        event.currentTarget.setPointerCapture(event.pointerId);
                        const point = readPoint(event);
                        setDrawing({ type: tool, points: tool === "point" ? [point] : [point, point] });
                    }} onPointerMove={move} onPointerUp={finish} onPointerCancel={() => setDrawing(null)}>
                    <defs><marker id={markerId} markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto" markerUnits="strokeWidth"><path d="M0,0 L10,4 L0,8 Z" fill="#ff3030" /></marker></defs>
                    {[...marks, ...(draft ? [draft] : [])].map((mark, index) => {
                        const [start] = mark.points;
                        const end = mark.points[mark.points.length - 1];
                        const x = Math.min(start[0], end[0]), y = Math.min(start[1], end[1]);
                        const anchor = mark.type === "arrow" ? end : start;
                        return <g key={index} fill="none" stroke="#ff3030" strokeWidth="3" strokeLinejoin="round" strokeLinecap="round">
                            {mark.type === "rect" ? <rect x={x} y={y} width={Math.abs(end[0] - start[0])} height={Math.abs(end[1] - start[1])} vectorEffect="non-scaling-stroke" />
                                : mark.type === "ellipse" ? <ellipse cx={(start[0] + end[0]) / 2} cy={(start[1] + end[1]) / 2} rx={Math.abs(end[0] - start[0]) / 2} ry={Math.abs(end[1] - start[1]) / 2} vectorEffect="non-scaling-stroke" />
                                : mark.type === "point" ? <circle cx={start[0]} cy={start[1]} r="8" fill="#ff3030" vectorEffect="non-scaling-stroke" />
                                : <polyline points={mark.points.map((point) => point.join(",")).join(" ")} markerEnd={mark.type === "arrow" ? `url(#${markerId})` : undefined} vectorEffect="non-scaling-stroke" />}
                            <text x={Math.min(anchor[0] + 10, 960)} y={Math.max(35, anchor[1] - 10)} fill="#ffe468" stroke="none" fontSize="36" fontWeight="bold">{index + 1}</text>
                        </g>;
                    })}
                </svg>
            </div>
        </div>
        <p className="text-xs opacity-65">已保存 {marks.length}/40 个标记；可在下方填写整体要求，也可逐项填写。原图已有标记时可直接描述。</p>
        <div className="max-h-44 space-y-2 overflow-y-auto">
            {marks.map((_, index) => <Input key={index} size="small" disabled={disabled} aria-label={`标记 ${index + 1} 的编辑要求`}
                placeholder={`标记 ${index + 1}：例如改为浅蓝色`} value={regionNotes[String(index)] || ""}
                onChange={(event) => onChange({ ...settings, regionNotes: { ...regionNotes, [String(index)]: event.target.value } })} />)}
        </div>
    </div>;
}

function readPoint(event: PointerEvent<SVGSVGElement>): [number, number] {
    const rect = event.currentTarget.getBoundingClientRect();
    return [Math.max(0, Math.min(999, Math.round((event.clientX - rect.left) / rect.width * 1000))), Math.max(0, Math.min(999, Math.round((event.clientY - rect.top) / rect.height * 1000)))];
}
