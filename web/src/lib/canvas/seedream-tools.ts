import type { CanvasSeedreamSettings } from "@/types/canvas";

export function seedreamSettingsForSource(settings: CanvasSeedreamSettings | undefined, id: string, storageKey?: string): CanvasSeedreamSettings {
    const markSource = `${id}:${storageKey || ""}`;
    const matches = settings?.markSource === markSource;
    return { ...settings, markSource, marks: matches ? settings?.marks || [] : [], regionNotes: matches ? settings?.regionNotes || {} : {} };
}

export function hasSeedreamEditInstructions(prompt: string, settings: CanvasSeedreamSettings) {
    return Boolean(prompt.trim() || settings.marks?.length && settings.marks.every((_, index) => settings.regionNotes?.[String(index)]?.trim()));
}
