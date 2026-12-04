(() => {
    "use strict";
    const button = document.getElementById("shippingP90Button");
    const dialog = document.getElementById("shippingP90Dialog");
    if (!button || !dialog) return;
    const country = document.getElementById("shippingP90Country");
    const search = document.getElementById("shippingP90Search");
    const body = document.getElementById("shippingP90Rows");
    let reference = null;
    try { reference = JSON.parse(document.getElementById("shippingP90Data").textContent); } catch (_) { /* Show the unavailable state. */ }
    const routes = (Array.isArray(reference?.routes) ? reference.routes : []).slice().sort((a, b) =>
        String(a.country).localeCompare(String(b.country), "zh-CN") || b.samples - a.samples || a.p90_days - b.p90_days);
    [...new Set(routes.map(route => route.country))].forEach(name => country.add(new Option(name, name)));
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
        empty.textContent = routes.length ? "没有匹配的物流线路，请调整筛选条件。" : "暂无物流时效参考数据。";
    }
    button.addEventListener("click", () => { render(); dialog.showModal(); });
    document.getElementById("shippingP90Close").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", event => {
        if (event.target !== dialog) return;
        const bounds = dialog.getBoundingClientRect();
        if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
    });
    country.addEventListener("change", render);
    search.addEventListener("input", render);
})();
