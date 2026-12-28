    const slowTab = $("#slowMovingTab");
    function setSlowView(open) {
        if (!el.slowView || open === !el.slowView.hidden) return;
        {% if active_platform == 'amazon' %}sheetNavigation++;{% endif %}
        statusMenuOpen = false;
        closePop();
        if (!el.drawer.hidden) closeRow();
        el.slowView.hidden = !open;
        $(".app-main > .page").hidden = open;
        slowTab.classList.toggle("active", open);
        slowTab.setAttribute("aria-selected", String(open));
        renderTabs();
        if (open) el.slowView.dispatchEvent(new Event("show"));
    }
    if (slowTab) {
        el.tabs.append(slowTab);
        slowTab.addEventListener("click", () => setSlowView(true));
        $("#slowBack").addEventListener("click", () => setSlowView(false));
    }
