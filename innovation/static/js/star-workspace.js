(() => {
    if (typeof STAR_PAGE !== 'undefined') {
        const oldTab = sessionStorage.getItem('innovationStarTab');
        sessionStorage.removeItem('innovationStarTab');
        const target = oldTab || location.hash.replace('#tab-', '');
        if (STAR_PAGE.section === 'rank') {
            location.replace(STAR_PAGE.rankUrl);
            return;
        }
        if (!new URLSearchParams(location.search).has('tab') && ['excellent', 'share', 'talk', 'rank'].includes(target) && target !== STAR_PAGE.section) {
            location.replace(target === 'rank' ? STAR_PAGE.rankUrl : STAR_PAGE.sectionUrl + '?tab=' + target);
            return;
        }
    }

    const search = document.getElementById('starSearch');
    const scope = search && document.querySelector(search.dataset.searchTarget);
    const updateSearch = () => {
        if (!scope) return;
        const keyword = search.value.trim().toLocaleLowerCase();
        const items = [...scope.querySelectorAll('[data-filter-item]')];
        let visible = 0;
        items.forEach(item => {
            item.hidden = !String(item.dataset.search || item.textContent).toLocaleLowerCase().includes(keyword);
            if (!item.hidden) visible += 1;
            else item.querySelectorAll('video').forEach(video => video.pause());
        });
        const count = document.getElementById('starResultCount');
        const unit = search.dataset.countUnit || '条内容';
        if (count) count.textContent = keyword ? `找到 ${visible} ${unit}` : `共 ${items.length} ${unit}`;
        const empty = document.getElementById('starSearchEmpty');
        if (empty) empty.hidden = visible > 0 || !keyword;
    };
    search?.addEventListener('input', updateSearch);
    document.querySelectorAll('[data-clear-search]').forEach(button => button.addEventListener('click', () => {
        search.value = '';
        updateSearch();
        search.focus();
    }));
    updateSearch();

    const mediaFrames = document.querySelectorAll('.tab-panel.active .star-media');
    const loadMedia = frame => {
        const video = frame.querySelector('video');
        const media = video || frame.querySelector('img');
        const label = video ? '视频' : '图片';
        frame.dataset.state = 'loading';
        frame.querySelector('.star-media-status-title').textContent = `正在加载${label}`;
        frame.querySelector('.star-media-status-detail').textContent = video ? '加载后可直接播放' : '点击图片可查看原图';
        frame.querySelector('.star-media-recovery').hidden = true;
        media.src = media.dataset.src;
        if (video) video.load();
    };
    const observer = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
        entries.forEach(entry => {
            if (!entry.isIntersecting) return;
            observer.unobserve(entry.target);
            loadMedia(entry.target);
        });
    }, {rootMargin: '160px'}) : null;

    mediaFrames.forEach(frame => {
        const video = frame.querySelector('video');
        const media = video || frame.querySelector('img');
        media.addEventListener(video ? 'loadeddata' : 'load', () => { frame.dataset.state = 'ready'; });
        if (video) {
            video.addEventListener('loadedmetadata', () => { frame.dataset.state = 'ready'; });
            video.addEventListener('play', () => document.querySelectorAll('.star-video').forEach(other => {
                if (other !== video) other.pause();
            }));
        }
        media.addEventListener('error', () => {
            frame.dataset.state = 'error';
            frame.querySelector('.star-media-status-title').textContent = video ? '视频暂时无法播放' : '图片暂时无法加载';
            frame.querySelector('.star-media-status-detail').textContent = video
                ? '素材暂不可用或格式不受支持，可重试或打开原文件'
                : '素材暂不可用，请稍后重试';
            frame.querySelector('.star-media-recovery').hidden = false;
        });
        frame.querySelector('.star-media-retry').addEventListener('click', () => loadMedia(frame));
        if (observer) observer.observe(frame);
        else loadMedia(frame);
    });
})();
