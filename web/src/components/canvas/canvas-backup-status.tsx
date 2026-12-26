import { useState } from "react";
import { App } from "antd";
import { CloudCheck, CloudOff, RefreshCw } from "lucide-react";
import { accountLabel, signedIn } from "@/services/api/canvas-backup";
import { adoptUpdates, importLegacy, refreshBackup, useBackupStatus } from "@/stores/canvas/canvas-backup";
import { useCanvasStore } from "@/stores/canvas/use-canvas-store";

export function CanvasBackupStatus({ library = false }: { library?: boolean }) {
    const { modal } = App.useApp();
    const { label: backup, busy, error, legacy, legacyAssets, changed, restoring } = useBackupStatus();
    const empty = useCanvasStore(state => state.projects.length === 0);
    const pending = empty && legacy > 0 && !busy && !error;
    const label = pending ? "旧画布待导入" : restoring && library && backup === "已备份" ? "正在恢复画布" : backup;
    const ready = useCanvasStore(state => state.hydrated);
    const [working, setWorking] = useState(false);
    const [warning, setWarning] = useState("");
    const Icon = error || !signedIn || pending ? CloudOff : busy ? RefreshCw : CloudCheck;
    const hint = signedIn ? accountLabel + " · " + label + "。优先使用本机，点击检查服务器备份" : "请从小哈登录后打开画布以启用自动备份";
    const run = async (action: () => Promise<void>) => {
        setWorking(true);
        setWarning("");
        try { await action(); }
        catch { setWarning("暂时无法完成，原数据已保留，请检查网络和本机存储后重试。"); }
        finally { setWorking(false); }
    };
    return <>
        <button type="button" title={hint} disabled={!signedIn || busy || !ready || working} onClick={refreshBackup}
            aria-label={label} className="inline-flex shrink-0 items-center gap-1.5 text-xs opacity-75 hover:opacity-100 disabled:cursor-default">
            <Icon className={busy ? "size-4 animate-spin" : "size-4"} />
            <span className={library ? "" : "hidden max-w-28 truncate @min-[870px]:inline"}>{label}</span>
        </button>
        {library && ready && signedIn && <div className="contents text-xs">
            {(legacy > 0 || legacyAssets > 0) && <button type="button" className="underline underline-offset-4" disabled={working}
                onClick={() => modal.confirm({
                    title: "将本机旧数据归入「" + accountLabel + "」？",
                    content: (legacy ? "将自动备份 " + legacy + " 个旧画布及关联文件。" : "") +
                        (legacyAssets ? "旧版「我的素材」中 " + legacyAssets + " 项素材会在本机归入此账号。" : "") +
                        "共用电脑请先核对归属，原始数据会保留。",
                    okText: "确认导入", cancelText: "暂不导入", onOk: () => { void run(importLegacy); },
                })}>{legacy ? "导入本机旧画布（" + legacy + "）" : "导入本机旧素材（" + legacyAssets + "）"}</button>}
            {changed > 0 && <button type="button" className="underline underline-offset-4" disabled={working || busy}
                onClick={() => modal.confirm({
                    title: "加载服务器新版？", content: "有差异的本机画布会另存为副本。",
                    okText: "确认加载", cancelText: "保留当前版本", onOk: () => { void run(adoptUpdates); },
                })}>加载服务器新版（{changed}）</button>}
            {working && <span>正在恢复画布和素材…</span>}
            {warning && <span role="alert">{warning}</span>}
        </div>}
    </>;
}
