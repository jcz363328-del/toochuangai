"use strict";

/* 发货量只用于当前快照的试算和导出，不写入采购计划。 */
function createTikTokShipping({conf, esc, fmtInt, toast, icon, renderTable, renderStats}) {
    const summary = "全国美";
    const us = new Set(["美东", "美西", "FBT-US"]);
    const writeStores = new Set(conf.writeStores.map(String));
    const canEdit = row => conf.canWrite && writeStores.has(String(row[2]).trim()) && (us.has(row[0]) || row[0] === "FBT-UK");
    const grid = document.getElementById("grid");
    const exclude = document.getElementById("excludeSamples");
    const exportButton = document.getElementById("exportShipping");
    const download = document.getElementById("download");
    const originalLabel = download.lastChild.textContent;
    const planKey = row => JSON.stringify([row[2], row[3], row[0]]);
    let sheet, generation, originalSales, draftKey, active = false;
    let shipDays, orderDays, recentDays;
    let groups = new Map();
    let busy = false;

    // 日均销量先按 Excel ROUND 保留一位，再计算三列可售天数。
    const days = (stock, dailyTenths) => !stock ? 0 : !dailyTenths ? 999 : Math.round(stock * 10 / dailyTenths);
    function calculate(indices) {
        let total = 0, usTotal = 0;
        for (const i of indices) {
            const row = sheet.rows[i];
            if (row[0] === summary) continue;
            total += row[12];
            if (us.has(row[0])) usTotal += row[12];
        }
        for (const i of indices) {
            const row = sheet.rows[i];
            const samples = exclude.checked ? sheet.details?.[i]?.samples || 0 : 0;
            row[6] = row[16] - total;
            row[8] = originalSales[i] - samples;
            const dailyTenths = Math.round(row[8] * 10 / recentDays);
            row[9] = dailyTenths / 10;
            row[10] = days(row[4], dailyTenths);
            row[11] = days(row[4] + row[5], dailyTenths);
            row[13] = days(row[4] + row[5] + (row[0] === summary ? usTotal : row[12]), dailyTenths);
        }
    }

    function load(source, data) {
        generation = data.generation || {};
        shipDays = generation.ship_days ?? 35;
        orderDays = generation.order_days ?? 45;
        recentDays = generation.recent_days || 7;
        groups = new Map();
        exclude.checked = false;
        sheet = {columns: [], rows: [], missing: true};
        if (!source) return sheet;
        sheet = {...source, rows: source.rows.map(row => row.slice()), comments: {}, styles: {}, header_comments: {
            0: "全国美汇总同店同 SKU 的美东、美西和 FBT-US，仅供核对。",
            6: "原始本地库存减去同店同 SKU 各仓的发货量。负数表示库存不足。",
            8: `最近 ${recentDays} 天的分仓销量，可扣除发给达人的样品。`,
            10: "现有库存除以日均销量，库存为零显示 0，有库存无销量显示 999。",
            11: `库存和在途合计可售不足 ${shipDays} 天且本地有货时标红。不足 ${orderDays} 天且本地无货、无待到货时标黄。`,
            12: "在具体仓库填写计划发货件数。本地库存不足时标黑。导出包含全部已填仓库，不受筛选影响。",
            13: "库存、在途和本次发货量合计的可售天数。全国美计入各美国仓的发货量。",
            16: "试算前的本地仓库存。",
            17: "万邑通长库龄件数，悬停查看各库龄段数量。"
        }};
        // 独立于工作簿缓存。订货量同步时保留试算，换用户或重新生成时不沿用。
        const prefix = data.snapshot?.client_cache_prefix;
        draftKey = prefix && generation.generated_at ? "shipping:" + prefix : null;
        let draft;
        try { draft = draftKey && JSON.parse(sessionStorage.getItem(draftKey)); } catch (_) {}
        if (draft?.generated_at !== generation.generated_at) draft = null;
        exclude.checked = !!draft?.exclude;
        const main = data.sheets["日常补货"];
        const byProduct = new Map(main.rows.map((r, i) => [JSON.stringify([r[1], r[3]]), i]));
        originalSales = sheet.rows.map(row => row[8]);
        sheet.rows.forEach((row, i) => {
            const group = JSON.stringify([row[2], row[3]]);
            if (!groups.has(group)) groups.set(group, []);
            groups.get(group).push(i);
            const qty = draft?.quantities?.[planKey(row)];
            row[12] = canEdit(row) && Number.isSafeInteger(qty) && qty > 0 ? qty : 0;
            const age = sheet.details?.[i]?.age;
            const index = byProduct.get(group);
            const pending = main.comments?.[index]?.[10];
            if (age || pending) sheet.comments[i] = {...(pending && {7: pending}), ...(age && {17: age})};
            if (main.styles?.[index]?.[3]?.includes("mark-clearance")) sheet.styles[i] = {3: ["mark-clearance"]};
        });
        groups.forEach(calculate);
        return sheet;
    }

    const planned = () => sheet.rows.filter(row => row[12] > 0 && canEdit(row));
    function saveDraft() {
        if (!draftKey) return;
        const quantities = Object.fromEntries(planned().map(row => [planKey(row), row[12]]));
        try {
            sessionStorage.setItem(draftKey, JSON.stringify({
                generated_at: generation.generated_at, exclude: exclude.checked, quantities
            }));
        } catch (_) { toast("本机无法暂存发货量，请在刷新前导出", "warn"); }
    }

    function show(visible) {
        active = visible;
        const ready = visible && !!sheet?.rows.length;
        document.getElementById("shippingOptions").hidden = !ready;
        document.getElementById("legendTopButton").hidden = visible;
        download.lastChild.textContent = visible ? "下载原始快照" : originalLabel;
        if (exportButton) {
            document.getElementById("shippingPlan").hidden = visible;
            exportButton.hidden = !ready;
        }
        if (ready) {
            document.getElementById("shippingHint").textContent = [
                `近 ${recentDays} 天`, generation.age_available === false ? "库龄数据暂不可用" : "",
                conf.canWrite ? "发货量仅在当前标签页暂存" : ""
            ].filter(Boolean).join(" · ");
        }
    }

    function cellClass(row, col) {
        if ((col === 6 || col === 12) && row[6] < 0) return "ship-short";
        if (col === 11 && row[11] < shipDays && row[6] > 0) return "ship-needed";
        if (col === 11 && row[11] < orderDays && row[6] === 0 && row[7] === 0) return "order-needed";
        return "";
    }

    function quantityCell(row, i) {
        if (row[0] === summary) return '<span class="dim">汇总</span>';
        if (!canEdit(row)) return fmtInt(row[12]);
        return `<input class="qty-input${row[12] ? " dirty" : ""}" data-ship-row="${i}" type="number" min="0"
            max="2147483647" step="1" inputmode="numeric" value="${row[12] || ""}" placeholder="0"
            aria-label="${esc(row[3])} ${esc(row[0])} 发货量">`;
    }

    function changeQuantity(event) {
        const input = event.target.closest("[data-ship-row]");
        if (!active || !input) return;
        const row = sheet.rows[Number(input.dataset.shipRow)];
        if (!row || !canEdit(row)) return;
        if (!input.validity.valid) {
            if (event.type === "change") {
                input.value = row[12] || "";
                toast("发货量必须是大于等于 0 的整数", "warn");
            }
            return;
        }
        row[12] = Number(input.value);
        input.classList.toggle("dirty", row[12] > 0);
        // 先计算该 SKU 所有仓库（含筛选隐藏的行），只更新可见单元格，保留输入焦点。
        const indices = groups.get(JSON.stringify([row[2], row[3]]));
        calculate(indices);
        for (const i of indices) {
            const tr = grid.querySelector(`tr[data-index="${i}"]`);
            if (!tr) continue;
            const item = sheet.rows[i];
            for (const col of [6, 11, 12, 13]) {
                const td = tr.querySelector(`td[data-col="${col}"]`);
                if (!td) continue;
                if (col === 6 || col === 13) {
                    td.textContent = fmtInt(item[col]);
                    td.classList.toggle("zero", item[col] === 0);
                }
                td.classList.remove("ship-needed", "order-needed", "ship-short");
                const style = cellClass(item, col);
                if (style) td.classList.add(style);
            }
        }
        saveDraft();
        renderStats();
    }
    grid.addEventListener("input", changeQuantity);
    grid.addEventListener("change", changeQuantity);
    exclude.addEventListener("change", () => {
        groups.forEach(calculate);
        saveDraft();
        renderStats();
        renderTable();
    });

    function stats() {
        if (!sheet.rows.length) return "";
        const rows = sheet.rows.filter(row => row[0] !== summary);
        const items = planned();
        if (exportButton) exportButton.disabled = busy || !items.length;
        const count = style => rows.filter(row => cellClass(row, 11) === style).length;
        const shortage = [...groups.values()].filter(indices => sheet.rows[indices[0]][6] < 0).length;
        const card = (symbol, title, value, unit, hint, color = "") => `<article class="stat">
            <div class="stat-label">${icon(symbol)}${title}</div>
            <div class="stat-main"><b class="${color}">${fmtInt(value)}</b><span class="unit">${unit}</span></div>
            <div class="stat-sub">${hint}</div></article>`;
        return card("box", "分仓明细", rows.length, "行", `共 ${fmtInt(groups.size)} 个店铺 SKU，不含汇总行`)
            + card("alert", "应发货", count("ship-needed"), "行", `含在途不足 ${fmtInt(shipDays)} 天，本地有货`, "t-danger")
            + card("clock", "应下单", count("order-needed"), "行", `含在途不足 ${fmtInt(orderDays)} 天，本地无货且无待到货`, "t-warn")
            + card("stack", "计划发货", items.reduce((sum, row) => sum + row[12], 0), "件",
                `全部已填 ${fmtInt(items.length)} 行 · 本地库存不足 ${fmtInt(shortage)} 个 SKU`, shortage ? "t-danger" : "");
    }

    function emptyState() {
        const text = sheet.missing ? "当前快照尚未包含海外仓发货" :
            generation.site_available === false ? "分仓库存和销量读取失败，请重新生成" : "当前权限范围内暂无海外仓库存记录";
        const action = conf.canWrite ? "点击右上角“生成”可更新全部 TikTok 工作表" : "请联系有写入权限的运营生成工作表";
        return `<tr><td colspan="${sheet.columns.length || 1}"><div class="empty">${icon("box")}${text}
            <div style="margin-top:8px">${action}</div></div></td></tr>`;
    }

    exportButton?.addEventListener("click", async () => {
        const rows = planned();
        if (busy || !rows.length) return;
        const total = rows.reduce((sum, row) => sum + row[12], 0);
        const warning = rows.some(row => row[6] < 0) ? "部分 SKU 本地库存不足。\n" : "";
        if (!confirm(`${warning}按仓导出全部已填的 ${rows.length} 行（含筛选隐藏行），共 ${total} 件？`)) return;
        busy = exportButton.disabled = true;
        try {
            const items = rows.map(row => ({warehouse: row[0], store: row[2], sku: row[3], quantity: row[12]}));
            const response = await fetch(conf.shippingUrl, {
                method: "POST", headers: {"Content-Type": "application/json"},
                body: JSON.stringify({generated_at: generation.generated_at, items})
            });
            if (!response.ok) throw new Error((await response.json()).message || "备货单导出失败");
            const attachment = response.headers.get("Content-Disposition") || "";
            const filename = attachment.match(/filename\*=UTF-8''([^;]+)/i);
            const a = document.createElement("a");
            a.download = filename ? decodeURIComponent(filename[1]) : new Set(items.map(i => i.warehouse)).size > 1
                ? "海外仓备货单.zip" : `${items[0].warehouse}，${total}个.xlsx`;
            a.href = URL.createObjectURL(await response.blob());
            a.click();
            URL.revokeObjectURL(a.href);
            toast(`已导出 ${items.length} 行备货明细`);
        } catch (err) {
            toast(err.message || "备货单导出失败", "warn");
        } finally {
            busy = false;
            exportButton.disabled = !planned().length;
        }
    });
    return {load, show, stats, cellClass, quantityCell, emptyState, hasPlan: () => !!sheet && planned().length > 0};
}
