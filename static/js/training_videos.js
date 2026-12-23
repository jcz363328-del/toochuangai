(() => {
    const courses = document.getElementById('courses');
    if (!courses) return;

    const search = document.getElementById('courseSearch');
    const count = document.getElementById('courseCount');
    const noResults = document.getElementById('noResults');
    const viewButtons = document.querySelectorAll('.views button');
    const normalize = value => value.normalize('NFKC').toLowerCase().replace(/\s+/g, '');

    // Keep the original folder name searchable even when its date is shown separately.
    const datePrefix = /^(\d{4}[-.]\d{1,2}[-.]\d{1,2}|\d{1,2}\.\d{1,2}(?=[\s_-]))(?:[-~至](\d{1,2}\.\d{1,2}))?(?!\d)/;
    function formatDate(value) {
        const [day, month, year] = value.split(/[.-]/).reverse().map(Number);
        if (month < 1 || month > 12 || day < 1 || day > new Date(year || 2000, month, 0).getDate()) return '';
        return (year ? year + '年' : '') + month + '月' + day + '日';
    }

    const entries = Array.from(courses.children, item => {
        const title = item.querySelector('h2');
        const name = title.textContent;
        const match = name.match(datePrefix);
        if (!match) return {item, name: normalize(name)};

        const topic = name.slice(match[0].length).replace(/^[\s_-]+/, '');
        const dates = match.slice(1).filter(Boolean).map(formatDate);
        if (topic && dates.every(Boolean)) {
            const date = item.querySelector('.date');
            title.textContent = topic;
            date.append(dates.join(' – '));
            date.hidden = false;
            return {item, name: normalize(name + '\n' + date.textContent)};
        }
        return {item, name: normalize(name)};
    });

    function filterCourses() {
        const query = normalize(search.value);
        let visible = 0;
        for (const {item, name} of entries) {
            item.hidden = !name.includes(query);
            if (!item.hidden) visible++;
        }
        count.textContent = (query ? '找到 ' : '共 ') + visible + ' 门课程';
        noResults.hidden = visible !== 0;
    }

    function showView(view) {
        courses.classList.toggle('list', view === 'list');
        for (const button of viewButtons) {
            button.setAttribute('aria-pressed', String(button.dataset.view === view));
        }
    }

    for (const button of viewButtons) {
        button.addEventListener('click', () => {
            showView(button.dataset.view);
            try { localStorage.setItem('training-view', button.dataset.view); } catch {}
        });
    }
    try {
        if (localStorage.getItem('training-view') === 'list') showView('list');
    } catch {}

    search.addEventListener('input', filterCourses);
    document.getElementById('clearSearch').addEventListener('click', () => {
        search.value = '';
        filterCourses();
        search.focus();
    });
    document.querySelector('.controls').hidden = false;
    window.addEventListener('pageshow', filterCourses);
})();
