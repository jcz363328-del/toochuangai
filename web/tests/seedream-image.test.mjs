import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../src/lib/seedream-image.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } });
const { resolveSeedreamSize } = await import(`data:text/javascript;base64,${Buffer.from(outputText).toString("base64")}`);

test("high quality uses explicit UHD or square dimensions instead of unsupported 4K", () => {
    assert.equal(resolveSeedreamSize("high", "16:9"), "3840x2160");
    assert.equal(resolveSeedreamSize("high", "auto"), "2880x2880");
    assert.equal(resolveSeedreamSize("medium", "auto"), "2048x2048");
    assert.equal(resolveSeedreamSize("low", "1:1"), "1024x1024");
});

test("Seedream accepts extreme aspect ratios and valid custom pixel sizes", () => {
    for (const size of ["11520x720", "720x11520", "1280x720", "2880x2880", "1201x1000"]) {
        assert.equal(resolveSeedreamSize("medium", size), size);
    }
    assert.equal(resolveSeedreamSize("high", "16:1"), "11520x720");
    assert.equal(resolveSeedreamSize("high", "1:16"), "720x11520");
});

test("invalid size, aspect ratio and pixel budgets fail before requests", () => {
    for (const size of ["4K", "16:0", "17:1", "NaN:1", "0x2048", "1280x719", "2881x2880", "2000x100"]) {
        assert.throws(() => resolveSeedreamSize("high", size), /Seedream/);
    }
});
