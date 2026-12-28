(() => {
    const view = document.getElementById("slowMovingView");
    const $ = id => document.getElementById("slow" + id);
    const number = new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 2});
    const money = new Intl.NumberFormat("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 2});
    const text = value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;").replaceAll('"', "&quot;");
    const amount = n => n == null ? "—" : money.format(n);
    const signed = n => (n > 0 ? "+" : "") + amount(n);
    const percent = n => n == null ? "—" : `${(100 * n).toFixed(2)}%`;
    const multiple = n => n == null ? "—" : `${money.format(n)} 倍`;
    const ratioOf = (average, cost) => average != null && cost > 0 ? average / cost : null;
    function combinedRatio(rows) {
        if (!rows.length || rows.some(r => r?.average == null || r.cost == null)) return null;
        if (rows.length === 1) return rows[0].ratio;
        return ratioOf(sum(rows, "average"), sum(rows, "cost"));
    }
    const color = n => n > 0 ? "sm-up" : n < 0 ? "sm-down" : "";
    const sum = (rows, key) => rows.reduce((total, row) => total + row[key], 0);
    const pageSize = 80;
    let report, filtered, salesReady, ratiosReady, controller, chart = "slow";
    let mode = "items", filter = "current", page = 1, sort = "slow", direction = -1;

    function measures(row) {
        const slow = row.trend.at(-1), prev = row.trend.at(-2);
        const delta = prev == null || slow == null ? null : Math.round((slow - prev) * 100) / 100;
        const status = slow == null || prev == null ? "无对比" : slow === 0 && prev > 0 ? "已消除"
            : slow === 0 ? "未滞销"
            : prev === 0 && slow > 0 ? "新增" : delta > 0 ? "增加" : delta < 0 ? "减少" : "持平";
        return {...row, slow, prev, delta, status, rate: row.inventory > 0 && slow != null ? slow / row.inventory : null};
    }

    function selectedShops() {
        return report.stores.filter(shop => !$("Store").value || shop.store === $("Store").value);
    }

    function drawSummary() {
        const selection = selectedShops();
        // Leave a gap if any selected shop has no data for the day.
        const slowTrend = report.dates.map((_, i) => selection.some(s => s.trend[i] == null)
            ? null : selection.reduce((total, shop) => total + shop.trend[i], 0));
        const total = measures({trend: slowTrend, inventory: sum(selection, "inventory")});
        const count = sum(selection, "slow_count");
        const covered = selection.filter(s => s.average != null && s.cost != null);
        const coverage = report.ratio_unavailable ? "日报读取失败" : !covered.length ? "暂无同日数据"
            : sum(covered, "cost") <= 0 ? "同期销售成本为零" : `日报覆盖 ${covered.length} / ${selection.length} 家店`;
        $("Metrics").innerHTML = [
            ["滞销金额（元）", amount(total.slow), `较前日 <b class="${color(total.delta)}">${signed(total.delta)}</b>`],
            ["滞销率", percent(total.rate), `库存金额 ${amount(total.inventory)} 元`],
            ["滞销款数", number.format(count), `共 ${selection.length} 家店 · ${number.format(sum(selection, "total"))} 款`],
            ["30 天存销比", multiple(combinedRatio(covered)), coverage],
        ].map(([label, value, sub]) =>
            `<article><span>${label}</span><strong>${value}</strong><small>${sub}</small></article>`).join("");
        const ratioChart = chart === "ratio";
        const trend = ratioChart ? report.dates.map((_, i) => combinedRatio(covered.map(s => s.ratio_history?.[i]))) : slowTrend;
        const format = value => value == null ? "—" : ratioChart ? multiple(value) : `${amount(value)} 元`;
        const max = Math.max(...trend, 0.01);
        const point = i => {
            $("Point").textContent = `${report.dates[i].slice(5)}  ${format(trend[i])}`;
        };
        $("Trend").innerHTML = trend.map((value, i) =>
            `<button type="button" aria-label="${report.dates[i]} ${ratioChart ? "存销比" : "滞销金额"} ${format(value)}">
                <i style="height:${value ? Math.max(3, value * 100 / max) : 0}%"></i>
                <span>${value == null ? "—" : report.dates[i].slice(8)}</span>
            </button>`).join("");
        [...$("Trend").children].forEach((button, i) => {
            button.onmouseenter = button.onfocus = button.onclick = () => point(i);
        });
        $("Trend").onmouseleave = () => point(trend.length - 1);
        point(trend.length - 1);
    }

    const filters = {
        current: ["当前滞销", r => r.slow > 0],
        all: ["全部库存", () => true],
        new: ["新增", r => r.status === "新增"],
        up: ["增加", r => r.status === "增加"],
        down: ["减少", r => r.status === "减少"],
        cleared: ["已消除", r => r.status === "已消除"],
        zero: ["近 30 天无销量", r => r.slow > 0 && r.sales30 === 0],
    };

    function sparkline(row) {
        const max = Math.max(1, ...row.trend);
        return '<div class="sm-spark">' + row.trend.map((v, i) =>
            `<i title="${report.dates[i]}  ${amount(v)}" style="height:${v == null ? 0 : Math.max(4, v * 100 / max)}%"></i>`
        ).join("") + "</div>";
    }

    function tableColumns() {
        const shop = ["store", "店铺", r => mode === "stores"
            ? `<button class="sm-link" data-store="${text(r.store)}">${text(r.store)} 店 ›</button><small>${text(r.name)}</small>`
            : `${text(r.store)} 店<small>${text(r.owner)}</small>`];
        const shared = [
            ["slow", "滞销金额", r => `<strong>${amount(r.slow)}</strong>`],
            ["delta", "较前日", r => `<span class="${color(r.delta)}">${signed(r.delta)}</span>`],
            ["rate", "滞销率", r => `<span class="sm-rate" style="--rate:${Math.max(0, Math.min(100, r.rate * 100))}%">${percent(r.rate)}</span>`],
            ["ratio", "30 天存销比", r => `<strong class="sm-ratio">${multiple(r.ratio)}</strong>`],
            ["inventory", "库存金额", r => amount(r.inventory)],
            ["trend", "14 天滞销走势", sparkline],
            ["average", "30 天平均库存额", r => amount(r.average)],
            ["cost", "30 天销售成本", r => amount(r.cost)],
        ];
        if (mode === "stores") return [shop, ["owner", "运营"], ...shared, ["slow_count", "滞销款数"], ["total", "库存款数"]];
        return [
            ["sku", "SKU / 品名", r => `<strong>${text(r.sku)}</strong>${r.title && r.title !== r.sku ? `<small title="${text(r.title)}">${text(r.title)}</small>` : ""}`],
            shop, ...shared,
            ["status", "变化", r => `<span class="sm-tag ${color(r.delta)}">${r.status}</span>`],
            ["sales7", "7 天销量"], ["sales30", "30 天销量"], ["grade", "分类"],
        ];
    }

    function render(resetPage = true) {
        if (!report) return;
        if (resetPage) page = 1;
        const q = $("Search").value.trim().toLowerCase();
        let rows = mode === "stores" ? selectedShops() : report.items.filter(r => !$("Store").value || r.store === $("Store").value);
        if (q) rows = rows.filter(r => [r.sku, r.title, r.owner, r.name, r.store].some(s => s?.toLowerCase().includes(q)));
        $("Filters").hidden = mode !== "items";
        if (mode === "items") {
            $("Filters").innerHTML = Object.entries(filters).map(([key, [label, test]]) => {
                const disabled = key === "zero" && !salesReady;
                return `<button type="button" data-filter="${key}" aria-pressed="${key === filter}" ${disabled ? "disabled" : ""}>
                    ${label} <b>${disabled ? "—" : rows.filter(test).length}</b></button>`;
            }).join("");
            rows = rows.filter(filters[filter][1]);
        }
        const collator = new Intl.Collator("zh-CN", {numeric: true});
        filtered = rows.sort((a, b) => {
            const x = a[sort], y = b[sort];
            if (x == null || y == null) return Number(x == null) - Number(y == null);
            return direction * (typeof x === "number" ? x - y : collator.compare(x, y));
        });
        const columns = tableColumns();
        $("Head").innerHTML = "<tr>" + columns.map(([key, label]) => {
            const sorted = sort === key;
            const disabled = key === "trend" || (!salesReady && key.startsWith("sales"))
                || (mode === "items" && !ratiosReady && ["ratio", "average", "cost"].includes(key));
            return `<th scope="col" aria-sort="${!sorted ? "none" : direction < 0 ? "descending" : "ascending"}">
                <button type="button" data-sort="${key}" ${disabled ? "disabled" : ""}>${label}${sorted ? (direction < 0 ? " ↓" : " ↑") : ""}</button></th>`;
        }).join("") + "</tr>";
        $("Body").innerHTML = filtered.slice((page - 1) * pageSize, page * pageSize).map(row =>
            "<tr>" + columns.map(([key, , format]) =>
                `<td>${format ? format(row) : text(row[key] ?? "—") || "—"}</td>`).join("") + "</tr>"
        ).join("") || `<tr><td class="sm-empty" colspan="${columns.length}">${q || filter !== "current" ? "没有符合筛选条件的记录" : "当前范围暂无滞销商品"}</td></tr>`;
        const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
        $("Page").textContent = `${page} / ${pages}`;
        $("Prev").disabled = page <= 1;
        $("Next").disabled = page >= pages;
        $("Export").disabled = !filtered.length || (mode === "items" &&
            [$("Sales"), $("Ratios")].some(el => el.getAttribute("aria-busy") === "true"));
        $("Total").textContent = `${filtered.length} ${mode === "stores" ? "家店" : "款"} · 筛选滞销金额 ${amount(sum(filtered, "slow"))} 元`;
        if (resetPage) view.querySelector(".sm-scroll").scrollTop = 0;
    }

    function switchMode(next) {
        mode = next;
        filter = "current";
        sort = "slow";
        direction = -1;
        $("Search").value = "";
        $("Search").placeholder = mode === "items" ? "搜索 SKU、品名或运营" : "搜索店铺或运营";
        view.querySelectorAll("[data-mode]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
        view.querySelector(".sm-scroll").scrollLeft = 0;
        drawSummary();
        render();
    }

    async function fetchReport(url, signal) {
        const response = await fetch(url, {cache: "no-store", signal});
        if (!response.ok) throw new Error();
        const data = await response.json();
        if (!data.success) throw new Error();
        return data;
    }

    async function load() {
        controller?.abort();
        controller = new AbortController();
        const {signal} = controller;
        report = null;
        salesReady = ratiosReady = false;
        $("Reload").disabled = true;
        $("Report").hidden = $("Count").hidden = true;
        $("Status").hidden = false;
        $("Status").textContent = "正在读取滞销数据…";
        $("Date").textContent = "";
        try {
            const data = await fetchReport(view.dataset.url, signal);
            if (signal.aborted) return;
            if (!data.stores.length) {
                $("Status").textContent = "当前权限范围内暂无滞销报表";
                return;
            }
            report = data;
            $("Date").textContent = `数据日期  ${data.dates.at(-1)}`;
            report.stores = data.stores.map(measures).sort((a, b) => Number(a.store) - Number(b.store));
            const shops = new Map(report.stores.map(s => [s.store, s]));
            report.items = data.items.map(r => measures({...r, owner: shops.get(r.store).owner, name: shops.get(r.store).name}));
            $("Count").textContent = sum(report.stores, "slow_count");
            $("Count").hidden = false;
            $("Status").hidden = true;
            const selection = $("Store").value;
            $("Store").replaceChildren(new Option("全部店铺", ""), ...report.stores.map(
                s => new Option(`${s.store} 店 · ${s.owner || s.name || "未分配"}`, s.store)));
            if (shops.has(selection)) $("Store").value = selection;
            $("Report").hidden = false;
            for (const status of [$("Sales"), $("Ratios")]) {
                status.setAttribute("aria-busy", String(report.items.length > 0));
                status.textContent = "";
            }
            switchMode(mode);
        } catch {
            if (!signal.aborted) $("Status").textContent = "读取滞销数据失败，请点击「刷新数据」重试。";
            return;
        } finally {
            if (!signal.aborted) $("Reload").disabled = false;
        }
        if (!report.items.length) return;
        await Promise.all([loadDetails("sales", signal), loadDetails("ratios", signal)]);
    }

    async function loadDetails(part, signal) {
        const ratios = part === "ratios";
        const status = ratios ? $("Ratios") : $("Sales");
        const label = ratios ? "SKU 存销比" : "销量";
        status.textContent = `正在读取${label}…`;
        try {
            const url = new URL(view.dataset.url, location.href);
            url.searchParams.set("view", part);
            const data = await fetchReport(url, signal);
            if (signal.aborted) return;
            if (data.date !== report.dates.at(-1)) {
                status.textContent = "报表日期已变化，请刷新数据";
                return;
            }
            const values = new Map(data[part].map(([store, sku, a, b]) => [`${store}:${sku}`, [a, b]]));
            for (const r of report.items) {
                const entry = values.get(`${r.store}:${r.sku}`);
                if (ratios) {
                    [r.average, r.cost] = entry || [null, null];
                    r.ratio = ratioOf(r.average, r.cost);
                } else {
                    [r.sales7, r.sales30] = entry || [0, 0];
                }
            }
            if (ratios) ratiosReady = true;
            else salesReady = true;
            status.textContent = "";
        } catch {
            if (!signal.aborted) status.textContent = `${label}暂不可用，请刷新重试`;
        } finally {
            if (!signal.aborted) {
                status.setAttribute("aria-busy", "false");
                render(false);
            }
        }
    }

    function exportCsv() {
        const csv = value => {
            if (typeof value === "number") return String(value);
            let s = String(value ?? "");
            if (/^\s*[=+@-]/.test(s)) s = "'" + s;
            return '"' + s.replaceAll('"', '""') + '"';
        };
        const keys = mode === "items" ? ["店铺", "店名", "运营", "SKU", "品名", "分类", "变化", "7 天销量", "30 天销量"] : ["店铺", "店名", "运营", "滞销款数", "库存款数"];
        const lines = [[...keys, "库存金额", "滞销金额", "滞销率", "较前日", "30 天存销比（倍）",
            "30 天平均库存额", "30 天销售成本", ...report.dates.map(day => day + " 滞销金额")]];
        for (const r of filtered) {
            lines.push([r.store, r.name, r.owner, ...(mode === "items" ? [r.sku, r.title, r.grade, r.status, r.sales7, r.sales30] : [r.slow_count, r.total]),
                r.inventory, r.slow, percent(r.rate), r.delta, r.ratio?.toFixed(2), r.average, r.cost, ...r.trend]);
        }
        const blob = new Blob(["\uFEFF", lines.map(row => row.map(csv).join(",")).join("\r\n")], {type: "text/csv;charset=utf-8"});
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = `${view.querySelector("h1").textContent}-${mode === "items" ? "SKU明细" : "店铺汇总"}-${report.dates.at(-1)}.csv`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    }

    view.addEventListener("click", event => {
        const btn = event.target.closest("button");
        if (!btn || btn.disabled) return;
        const {store, mode: next, filter: selected, sort: key, chart: metric} = btn.dataset;
        if (metric) {
            chart = metric;
            view.querySelectorAll("[data-chart]").forEach(b => b.setAttribute("aria-pressed", String(b.dataset.chart === chart)));
            drawSummary();
        } else if (store) {
            $("Store").value = store;
            switchMode("items");
        } else if (next) switchMode(next);
        else if (selected) { filter = selected; render(); }
        else if (key) {
            direction = sort === key ? -direction : -1;
            sort = key;
            render();
        }
    });
    $("Store").onchange = () => { drawSummary(); render(); };
    $("Search").oninput = () => render();
    $("Prev").onclick = () => { page--; render(false); view.querySelector(".sm-scroll").scrollTop = 0; };
    $("Next").onclick = () => { page++; render(false); view.querySelector(".sm-scroll").scrollTop = 0; };
    $("Export").onclick = exportCsv;
    $("Reload").onclick = load;
    view.addEventListener("show", () => { if (!report && !$("Reload").disabled) load(); });
    if (!view.hidden) load();
})();
