import { useEffect, useRef, useState } from "react";
import { App, Button, Image, Modal, Select } from "antd";
import { Smartphone } from "lucide-react";
import { saveAs } from "file-saver";
import { createZip } from "@/lib/zip";
import { readImageMeta } from "@/lib/image-utils";
import { mobileSizeOptions, requestMobileImage } from "@/services/api/xiaoha";
import { resolveImageUrl } from "@/services/image-storage";

async function downloadScreens(source: string, count: number) {
    const bitmap = await createImageBitmap(await (await fetch(source)).blob());
    try {
        const canvas = document.createElement("canvas");
        canvas.width = 600;
        canvas.height = 450;
        const ctx = canvas.getContext("2d");
        if (!ctx || bitmap.width !== 600 || bitmap.height !== 450 * count) throw new Error("图片尺寸不符合分屏规格");
        const files = [];
        for (let i = 0; i < count; i++) {
            ctx.clearRect(0, 0, 600, 450);
            ctx.drawImage(bitmap, 0, i * 450, 600, 450, 0, 0, 600, 450);
            const data = await new Promise<Blob>((resolve, reject) =>
                canvas.toBlob(blob => blob ? resolve(blob) : reject(new Error("分屏导出失败")), "image/png"));
            files.push({ name: `mobile-0${i + 1}.png`, data });
        }
        saveAs(await createZip(files), `mobile-${count}.zip`);
    } finally {
        bitmap.close();
    }
}

type Props = {
    source: string;
    onClose: () => void;
    onCreated?: (dataUrl: string, screens: number) => Promise<void>;
};

export function MobileImageDialog({ source, onClose, onCreated }: Props) {
    const { message } = App.useApp();
    const [count, setCount] = useState(1);
    const [result, setResult] = useState<{ image: string; count: number; added: boolean }>();
    const [pending, setPending] = useState(false);
    const controller = useRef<AbortController | null>(null);
    useEffect(() => () => controller.current?.abort(), []);
    const generate = async () => {
        if (controller.current) return;
        const request = new AbortController();
        controller.current = request;
        setPending(true);
        try {
            const image = await requestMobileImage(source, count, request.signal);
            const meta = await readImageMeta(image);
            if (meta.width !== 600 || meta.height !== count * 450) throw new Error("返回图片尺寸与所选规格不符，请重新生成");
            if (request.signal.aborted) return;
            setResult({ image, count, added: false });
            if (onCreated) {
                try {
                    await onCreated(image, count);
                    setResult({ image, count, added: true });
                } catch {
                    message.warning("手机版已生成，加入画布失败，请先下载图片");
                }
            }
        } catch (error) {
            if (!request.signal.aborted) message.error(error instanceof Error ? error.message : "生成失败，请重试");
        } finally {
            controller.current = null;
            setPending(false);
        }
    };
    return (
        <Modal open centered title="生成手机版" width={560} onCancel={onClose} footer={null} closable={!pending} keyboard={!pending} maskClosable={!pending}>
            <div className="flex flex-col gap-4 pt-2">
                <div className="flex items-center justify-between gap-3">
                    <span>手机版尺寸</span>
                    <Select aria-label="手机版尺寸" className="w-56" options={mobileSizeOptions} value={count} disabled={pending} onChange={setCount} />
                </div>
                <div className="grid grid-cols-2 gap-3 text-center text-xs">
                    <div>
                        <div className="mb-2 opacity-70">原图</div>
                        <div className="flex h-[32vh] items-center justify-center rounded-lg border border-current/10 p-2">
                            <Image src={source} alt="原图" style={{ maxHeight: "29vh", objectFit: "contain" }} />
                        </div>
                    </div>
                    <div>
                        <div className="mb-2 opacity-70">{result ? `手机版 · 600 × ${450 * result.count}` : "分屏示意"}</div>
                        <div className="flex h-[32vh] items-center justify-center rounded-lg border border-current/10 p-2">
                            {result ? <Image src={result.image} alt="手机版成品" style={{ maxHeight: "29vh", objectFit: "contain" }} /> :
                                <div className="flex max-h-full max-w-full flex-col divide-y divide-dashed divide-current/30 rounded border border-current/30 bg-current/5" style={{ aspectRatio: `600 / ${450 * count}`, width: `min(100%, ${29 * 600 / (count * 450)}vh)` }}>
                                    {Array.from({ length: count }, (_, i) => <div className="grid flex-1 place-items-center opacity-65" key={i}>{i + 1}</div>)}
                                </div>}
                        </div>
                    </div>
                </div>
                <div className="text-xs leading-5 opacity-70">
                    {pending ? "正在重排并检查主体、文案和图文对应关系，请稍候…" :
                        result?.added ? "手机版已作为新图片加入画布，原图保留。" :
                        "保留原图元素，调整布局、间距和换行。多屏支持整图和分屏 ZIP 下载。"}
                </div>
                <div className="flex flex-wrap justify-end gap-2">
                    {pending && <Button onClick={() => { controller.current?.abort(); onClose(); }}>停止等待</Button>}
                    {result && <>
                        <Button onClick={() => saveAs(result.image, `mobile-600x${450 * result.count}.png`)}>下载手机版</Button>
                        {result.count > 1 && <Button onClick={() => void downloadScreens(result.image, result.count).catch(error => message.error(error.message))}>下载 {result.count} 张分屏图</Button>}
                    </>}
                    <Button type="primary" loading={pending} onClick={generate}>{result?.count === count ? "重新生成" : "生成手机版"}</Button>
                </div>
            </div>
        </Modal>
    );
}

export function MobileImageButton({ source, storageKey }: { source: string; storageKey?: string }) {
    const { message } = App.useApp();
    const [original, setOriginal] = useState("");
    const open = async () => {
        const url = await resolveImageUrl(storageKey, source).catch(() => "");
        if (!url) return message.error("无法读取原图");
        setOriginal(url);
    };
    return <>
        <Button size="small" icon={<Smartphone className="size-3.5" />} onClick={open}>生成手机版</Button>
        {original && <MobileImageDialog source={original} onClose={() => setOriginal("")} />}
    </>;
}
