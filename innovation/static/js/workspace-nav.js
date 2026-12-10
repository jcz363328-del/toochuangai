/* Shared sidebar: expanded groups, compact icon rail and accessible submenus. */
(() => {
    const sidebar = document.getElementById('innovationSidebar');
    if (!sidebar) return;
    const desktop = window.matchMedia('(min-width: 768px)');
    const collapseButton = document.querySelector('.innovation-sidebar-toggle');
    const mobileButton = document.querySelector('.innovation-menu-toggle');
    const groups = Array.from(sidebar.querySelectorAll('.innovation-nav-parent'), button => ({
        button,
        section: button.closest('.innovation-nav-group'),
        content: document.getElementById(button.getAttribute('aria-controls')),
        expanded: button.getAttribute('aria-expanded') === 'true',
    }));
    let compactPreference = document.body.classList.contains('innovation-sidebar-collapsed');
    let opened = null;
    const flyout = document.createElement('div');
    flyout.className = 'innovation-nav-flyout';
    flyout.hidden = true;
    flyout.setAttribute('role', 'region');
    const heading = document.createElement('div');
    heading.className = 'innovation-nav-flyout-heading';
    flyout.append(heading);
    document.body.append(flyout);

    const compact = () => desktop.matches && compactPreference;
    function syncGroup(group) {
        const expanded = !compact() && group.expanded;
        group.content.hidden = !expanded;
        group.button.setAttribute('aria-expanded', String(expanded));
        group.button.classList.remove('is-open');
    }
    function closeFlyout(restoreFocus = false) {
        if (!opened) return;
        const group = opened;
        opened = null;
        group.section.append(group.content);
        flyout.hidden = true;
        syncGroup(group);
        if (restoreFocus) group.button.focus({ preventScroll: true });
    }
    function openFlyout(group) {
        closeFlyout();
        opened = group;
        heading.textContent = group.button.getAttribute('aria-label');
        flyout.setAttribute('aria-label', `${heading.textContent}菜单`);
        flyout.append(group.content);
        group.content.hidden = false;
        flyout.hidden = false;
        group.button.setAttribute('aria-expanded', 'true');
        group.button.classList.add('is-open');
        const rect = group.button.getBoundingClientRect();
        flyout.style.maxHeight = `${window.innerHeight - 24}px`;
        flyout.style.left = `${sidebar.getBoundingClientRect().right + 8}px`;
        flyout.style.top = `${Math.max(12, Math.min(rect.top, window.innerHeight - flyout.offsetHeight - 12))}px`;
        group.content.querySelector('a')?.focus({ preventScroll: true });
    }
    function setMobileOpen(expanded) {
        document.body.classList.toggle('innovation-menu-open', expanded);
        mobileButton.setAttribute('aria-expanded', String(expanded));
        mobileButton.setAttribute('aria-label', expanded ? '收起导航' : '展开导航');
    }
    function applyLayout() {
        closeFlyout();
        document.body.classList.toggle('innovation-sidebar-collapsed', compact());
        collapseButton.setAttribute('aria-expanded', String(!compact()));
        const label = compact() ? '展开侧栏' : '收起侧栏';
        collapseButton.setAttribute('aria-label', label);
        collapseButton.title = label;
        groups.forEach(syncGroup);
    }
    collapseButton.addEventListener('click', () => {
        compactPreference = !compactPreference;
        try { localStorage.setItem('innovation-sidebar-collapsed', String(compactPreference)); } catch (error) {}
        applyLayout();
    });
    groups.forEach(group => {
        group.button.addEventListener('click', () => {
            if (compact()) {
                if (opened === group) closeFlyout(true);
                else openFlyout(group);
            } else {
                group.expanded = !group.expanded;
                syncGroup(group);
            }
        });
        group.button.addEventListener('keydown', event => {
            if (compact() && event.key === 'ArrowRight') {
                event.preventDefault();
                openFlyout(group);
            }
        });
    });
    mobileButton.addEventListener('click', () => setMobileOpen(mobileButton.getAttribute('aria-expanded') !== 'true'));
    document.addEventListener('pointerdown', event => {
        if (opened && !flyout.contains(event.target) && !opened.button.contains(event.target)) closeFlyout();
    });
    document.addEventListener('focusin', event => {
        if (opened && !flyout.contains(event.target) && !opened.button.contains(event.target)) closeFlyout();
    });
    document.addEventListener('keydown', event => {
        if (opened && (event.key === 'Escape' || (event.key === 'ArrowLeft' && flyout.contains(event.target)))) {
            event.preventDefault();
            closeFlyout(true);
        } else if (event.key === 'Escape' && document.body.classList.contains('innovation-menu-open')) {
            setMobileOpen(false);
            mobileButton.focus();
        }
    });
    document.addEventListener('scroll', event => {
        if (opened && !flyout.contains(event.target)) closeFlyout();
    }, true);
    window.addEventListener('resize', () => closeFlyout());
    desktop.addEventListener('change', () => {
        setMobileOpen(false);
        applyLayout();
    });
    applyLayout();
})();
