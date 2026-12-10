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
        const label = video ? '视频' : '缩略图';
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
            frame.querySelector('.star-media-status-title').textContent = video ? '视频暂时无法播放' : '缩略图暂时无法加载';
            frame.querySelector('.star-media-status-detail').textContent = video
                ? '素材暂不可用或格式不受支持，可重试或打开原文件'
                : '可重试，或打开原图查看';
            frame.querySelector('.star-media-recovery').hidden = false;
        });
        frame.querySelector('.star-media-retry').addEventListener('click', () => loadMedia(frame));
        if (observer) observer.observe(frame);
        else loadMedia(frame);
    });

    // Originals are requested only after an explicit preview/open action.
    const imageModalElement = document.getElementById('starImageModal');
    if (!imageModalElement || !window.bootstrap) return;
    const imageModal = bootstrap.Modal.getOrCreateInstance(imageModalElement);
    const stage = document.getElementById('starImageStage');
    const preview = document.getElementById('starImagePreview');
    const original = document.getElementById('starImageOriginal');
    const previous = document.getElementById('starImagePrev');
    const next = document.getElementById('starImageNext');
    const retry = document.getElementById('starImageRetry');
    const status = document.getElementById('starImageLoadStatus');
    let links = [], position = 0, opener = null;

    function showImage(index) {
        position = index;
        const link = links[index];
        if (!link) return;
        stage.dataset.state = 'loading';
        status.textContent = '正在加载原图…';
        retry.hidden = true;
        preview.hidden = link.closest('.star-media').dataset.state !== 'ready';
        if (!preview.hidden) preview.src = link.querySelector('img').currentSrc;
        else preview.removeAttribute('src');
        document.getElementById('starImagePosition').textContent = `${index + 1} / ${links.length}`;
        document.getElementById('starImageOriginalLink').href = link.href;
        previous.hidden = next.hidden = links.length < 2;
        previous.disabled = index === 0;
        next.disabled = index === links.length - 1;
        if (document.activeElement === next && next.disabled) previous.focus();
        if (document.activeElement === previous && previous.disabled) next.focus();
        original.src = link.href;
    }
    original.addEventListener('load', () => { if (links.length) stage.dataset.state = 'ready'; });
    original.addEventListener('error', () => {
        if (!links.length) return;
        stage.dataset.state = 'error';
        status.textContent = '原图暂时无法加载，可重试或打开原图';
        retry.hidden = false;
    });
    document.querySelectorAll('.star-image-link').forEach(link => link.addEventListener('click', event => {
        if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        opener = link;
        const entry = link.closest('.star-entry');
        links = [...entry.querySelectorAll('.star-image-link')];
        document.getElementById('starImageModalTitle').textContent = entry.querySelector('.star-copy')?.textContent || '图片预览';
        showImage(links.indexOf(link));
        imageModal.show();
    }));
    previous.addEventListener('click', () => { if (position > 0) showImage(position - 1); });
    next.addEventListener('click', () => { if (position < links.length - 1) showImage(position + 1); });
    retry.addEventListener('click', () => showImage(position));
    imageModalElement.addEventListener('keydown', event => {
        if (event.key === 'ArrowLeft' && position > 0) { event.preventDefault(); showImage(position - 1); }
        if (event.key === 'ArrowRight' && position < links.length - 1) { event.preventDefault(); showImage(position + 1); }
    });
    imageModalElement.addEventListener('hidden.bs.modal', () => {
        links = [];
        original.removeAttribute('src');
        preview.removeAttribute('src');
        opener?.focus({preventScroll: true});
    });
})();
