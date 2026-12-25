import type { CanvasSeedreamSettings, SeedreamMark } from "@/types/canvas";

export function coordinateMark(text: string): SeedreamMark | undefined {
    const parts = text.trim().split(/\s*[,，]\s*|\s+/);
    if (![2, 4].includes(parts.length) || !parts.every(part => /^\d{1,3}$/.test(part))) return;
    const [x, y, x2, y2] = parts.map(Number);
    if (parts.length === 2) return { type: "point", points: [[x, y]] };
    if (x === x2 || y === y2) return;
    return { type: "rect", points: [[Math.min(x, x2), Math.min(y, y2)], [Math.max(x, x2), Math.max(y, y2)]] };
}

export function seedreamSettingsForSource(settings: CanvasSeedreamSettings | undefined, id: string, storageKey?: string): CanvasSeedreamSettings {
    const markSource = `${id}:${storageKey || ""}`;
    const matches = settings?.markSource === markSource;
    return { ...settings, markSource, marks: matches ? settings?.marks || [] : [], regionNotes: matches ? settings?.regionNotes || {} : {} };
}

export function hasSeedreamEditInstructions(prompt: string, settings: CanvasSeedreamSettings) {
    return Boolean(prompt.trim() || settings.marks?.length && settings.marks.every((_, index) => settings.regionNotes?.[String(index)]?.trim()));
}
