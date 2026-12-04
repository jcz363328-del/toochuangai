/** Seedream 5.5 accepts a pixel budget, not a 4K preset or a maximum edge. */
export function resolveSeedreamSize(quality: string | undefined, size: string): string {
    const value = size.trim().toLowerCase();
    const dimensions = value.match(/^(\d+)x(\d+)$/);
    let width: number;
    let height: number;
    if (dimensions) {
        width = Number(dimensions[1]);
        height = Number(dimensions[2]);
    } else {
        const ratio = (!value || value === "auto" ? "1:1" : value).split(":").map(Number);
        if (ratio.length !== 2 || ratio.some((n) => !Number.isFinite(n) || n <= 0)) {
            throw new Error("Seedream 尺寸请使用 auto、16:9 或 3840x2160");
        }
        const [w, h] = ratio;
        const longRatio = Math.max(w, h) / Math.min(w, h);
        if (longRatio > 16) throw new Error("Seedream 宽高比需在 1:16 到 16:1 之间");
        const edge = quality === "high" ? 2880 : quality === "low" || quality === "standard" ? 1024 : 2048;
        const shortSide = Math.floor(Math.sqrt(edge * edge / longRatio));
        const longSide = Math.floor(shortSide * longRatio);
        [width, height] = w >= h ? [longSide, shortSide] : [shortSide, longSide];
    }
    if (Math.min(width, height) <= 0 || Math.max(width, height) / Math.min(width, height) > 16) {
        throw new Error("Seedream 宽高比需在 1:16 到 16:1 之间");
    }
    if (width * height < 921600 || width * height > 8294400) {
        throw new Error("Seedream 总像素需在 921600 到 8294400 之间");
    }
    return `${width}x${height}`;
}
