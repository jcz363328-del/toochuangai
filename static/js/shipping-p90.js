(() => {
    "use strict";
    const button = document.getElementById("shippingP90Button");
    const dialog = document.getElementById("shippingP90Dialog");
    if (!button || !dialog) return;
    const country = document.getElementById("shippingP90Country");
    const search = document.getElementById("shippingP90Search");
    const body = document.getElementById("shippingP90Rows");
    let routes = [];
    let loading = false;
    let error = "";
    const period = document.getElementById("shippingP90Period");
    function render() {
        const query = search.value.trim().toLocaleLowerCase();
        const visible = routes.filter(route => (!country.value || route.country === country.value) &&
            String(route.method).toLocaleLowerCase().includes(query));
        const fragment = document.createDocumentFragment();
        visible.forEach(route => {
            const row = document.createElement("tr");
            const low = route.samples < 5;
            if (low) row.className = "shipping-p90-low";
            [route.country, route.method, `${route.p90_days} 天`, Number(route.samples).toLocaleString("zh-CN"), low ? "样本不足" : "历史参考"].forEach((value, index) => {
                const cell = document.createElement("td");
                if (index === 4) {
                    const badge = document.createElement("span");
                    badge.className = "shipping-p90-badge";
                    badge.textContent = value;
                    cell.append(badge);
                } else cell.textContent = value;
                row.append(cell);
            });
            fragment.append(row);
        });
        body.replaceChildren(fragment);
        document.getElementById("shippingP90Count").textContent = `${visible.length} 条线路`;
        const empty = document.getElementById("shippingP90Empty");
        empty.hidden = visible.length > 0;
        empty.textContent = loading ? "正在读取最近60天运输记录…" : error || (routes.length ? "没有匹配的物流线路，请调整筛选条件。" : "最近60天暂无符合条件的已签收货件。");
    }
    button.addEventListener("click", async () => {
        dialog.showModal();
        if (loading) return;
        loading = true;
        error = "";
        routes = [];
        period.textContent = "";
        country.disabled = search.disabled = true;
        render();
        try {
            const response = await fetch(dialog.dataset.referenceUrl, {cache: "no-store"});
            const data = await response.json();
            if (!response.ok || !data.success || !Array.isArray(data.reference?.routes)) throw new Error("unavailable");
            const reference = data.reference;
            routes = reference.routes.slice().sort((a, b) =>
                String(a.country).localeCompare(String(b.country), "zh-CN") || b.samples - a.samples || a.p90_days - b.p90_days);
            const selected = country.value;
            country.replaceChildren(new Option("全部国家", ""));
            [...new Set(routes.map(route => route.country))].forEach(name => country.add(new Option(name, name)));
            if ([...country.options].some(option => option.value === selected)) country.value = selected;
            period.textContent = `签收区间：${reference.start} 至 ${reference.end}（最近60天） · 更新于 ${reference.as_of}`;
        } catch (_) {
            error = "最近60天物流时效暂时无法读取，请重新打开后重试。";
        } finally {
            loading = false;
            country.disabled = search.disabled = false;
            render();
        }
    });
    document.getElementById("shippingP90Close").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", event => {
        if (event.target !== dialog) return;
        const bounds = dialog.getBoundingClientRect();
        if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
    });
    country.addEventListener("change", render);
    search.addEventListener("input", render);
})();
