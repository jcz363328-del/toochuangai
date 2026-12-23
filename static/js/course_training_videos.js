(() => {
    const byId = id => document.getElementById(id);
    const player = byId('videoPlayer');
    if (!player) return;

    const workspace = byId('workspace');
    const lessons = [...document.querySelectorAll('.lesson')];
    const search = byId('courseSearch');
    const list = byId('lessonList');
    const speed = byId('playbackSpeed');
    const quality = byId('videoQuality');
    const status = byId('streamStatus');
    const resume = byId('resume');
    const feedback = byId('seekFeedback');
    const owner = workspace.dataset.owner;
    const rateKey = 'training-speed:' + owner;
    const progressKey = lesson => 'training-progress:' + owner + ':' + lesson.dataset.src;
    const saveHint = byId('saveStatus').textContent;
    let active = lessons[0];
    let engaged = false;
    let resumeAt = 0;
    let lastSave = 0;
    let pendingPosition = null;
    let pendingPlay = false;
    let feedbackTimer;

    function read(key) {
        try { return JSON.parse(localStorage.getItem(key)); } catch { return null; }
    }

    function clock(time) {
        const seconds = Math.max(0, Math.floor(time));
        const minutes = Math.floor(seconds / 60);
        const pad = value => String(value).padStart(2, '0');
        return (minutes >= 60 ? Math.floor(minutes / 60) + ':' + pad(minutes % 60) : minutes) + ':' + pad(seconds % 60);
    }

    function updateLessonStatus(lesson) {
        const saved = read(progressKey(lesson));
        let label = lesson === active ? '正在学习' : '';
        if (saved?.duration > 0 && saved.time >= saved.duration - 0.5) label = '已学完';
        else if (lesson !== active && saved?.time >= 5) label = '已学至 ' + clock(saved.time);
        lesson.querySelector('.lesson-status').textContent = label;
    }

    function save() {
        if (!engaged || !Number.isFinite(player.duration) || player.duration <= 0) return;
        try {
            localStorage.setItem(progressKey(active), JSON.stringify({ time: player.currentTime, duration: player.duration }));
            byId('saveStatus').textContent = '进度已保存至 ' + clock(player.currentTime) + ' · 当前浏览器';
        } catch {
            byId('saveStatus').textContent = '当前浏览器无法保存进度';
        }
        lastSave = Date.now();
    }

    function canSeek() {
        return player.readyState >= 1 && !player.error && Number.isFinite(player.duration) && player.duration > 0;
    }

    function updateProgress() {
        const ready = canSeek();
        const percent = ready ? Math.min(100, Math.floor(player.currentTime / player.duration * 100)) : 0;
        byId('courseProgress').value = percent;
        byId('progressLabel').textContent = percent + '%';
        byId('rewind').disabled = byId('forward').disabled = !ready;
    }

    function seek(delta) {
        if (!canSeek()) return;
        const target = Math.min(player.duration, Math.max(0, player.currentTime + delta));
        engaged = true;
        resume.hidden = true;
        player.currentTime = target;
        updateProgress();
        clearTimeout(feedbackTimer);
        const action = delta > 0 ? '快进 10 秒' : '后退 10 秒';
        feedback.textContent = (target === 0 ? '已到开头' : target === player.duration ? '已到结尾' : action) + ' · ' + clock(target);
        feedback.hidden = false;
        feedbackTimer = setTimeout(() => { feedback.hidden = true; }, 850);
    }

    byId('rewind').addEventListener('click', () => seek(-10));
    byId('forward').addEventListener('click', () => seek(10));
    // Capture before native video controls so a single key never seeks twice.
    window.addEventListener('keydown', event => {
        if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
        if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
        if (event.target.isContentEditable || event.target.closest?.('input, textarea, select, [role="slider"], [role="textbox"]')) return;
        if (!canSeek()) return;
        event.preventDefault();
        seek(event.key === 'ArrowRight' ? 10 : -10);
    }, true);

    const storedRate = Number(read(rateKey));
    if ([0.75, 1, 1.25, 1.5, 2].includes(storedRate)) speed.value = String(storedRate);
    speed.addEventListener('change', () => {
        player.playbackRate = Number(speed.value);
        try { localStorage.setItem(rateKey, JSON.stringify(player.playbackRate)); } catch {}
    });

    function metadata() {
        player.playbackRate = Number(speed.value);
        const duration = player.duration;
        byId('videoDuration').textContent = Number.isFinite(duration) ? clock(duration) : '课程视频';
        resumeAt = Number(read(progressKey(active))?.time) || 0;
        resume.hidden = pendingPosition !== null || engaged || !(resumeAt >= 5 && resumeAt < duration - 5);
        if (!resume.hidden) resume.textContent = '从 ' + clock(resumeAt) + ' 继续播放';
        if (pendingPosition !== null) {
            player.currentTime = Math.max(0, Math.min(pendingPosition, duration));
            pendingPosition = null;
        }
        if (pendingPlay) {
            pendingPlay = false;
            player.play().catch(() => {});
        }
        updateProgress();
    }

    player.addEventListener('loadedmetadata', metadata);
    player.addEventListener('timeupdate', () => {
        updateProgress();
        if (Date.now() - lastSave > 5000) save();
    });
    player.addEventListener('pause', save);
    player.addEventListener('play', () => {
        engaged = true;
        resume.hidden = true;
        active.querySelector('.lesson-status').textContent = '正在学习';
    });
    player.addEventListener('seeking', () => {
        engaged = true;
        resume.hidden = true;
    });
    player.addEventListener('seeked', () => {
        if (player.paused) save();
        updateLessonStatus(active);
    });
    player.addEventListener('ended', () => {
        save();
        updateLessonStatus(active);
    });
    player.addEventListener('error', () => {
        byId('playbackError').hidden = false;
        byId('videoDuration').textContent = '暂时无法播放';
        updateProgress();
    });
    window.addEventListener('pagehide', save);
    document.addEventListener('visibilitychange', () => { if (document.hidden) save(); });
    resume.addEventListener('click', () => {
        player.currentTime = resumeAt;
        resume.hidden = true;
        player.play().catch(() => {});
    });

    function loadVideo(url) {
        engaged = false;
        resume.hidden = feedback.hidden = byId('playbackError').hidden = true;
        byId('videoDuration').textContent = '读取时长中';
        player.src = url;
        player.load();
        updateProgress();
    }

    // Retain position and play state when a queued smooth version becomes available.
    function switchQuality() {
        const smooth = quality.value === 'smooth' && active.dataset.streamUrl;
        const url = smooth || active.dataset.src;
        status.textContent = smooth ? '流畅版 · H.264' : '原片播放';
        status.classList.toggle('ready', Boolean(smooth));
        if (player.getAttribute('src') === url) return;
        if (engaged || player.currentTime > 0) pendingPosition = player.currentTime;
        pendingPlay = pendingPlay || !player.paused;
        save();
        player.pause();
        loadVideo(url);
    }

    let streamTimer;
    let requestId = 0;
    async function checkStream(enqueue = false) {
        clearTimeout(streamTimer);
        const id = ++requestId;
        const endpoint = active.dataset.statusUrl;
        quality.options[0].disabled = !endpoint;
        quality.options[0].textContent = '流畅 1080p';
        if (!endpoint || quality.value === 'original' || active.dataset.streamUrl) {
            if (!endpoint) quality.value = 'original';
            switchQuality();
            return;
        }
        if (enqueue) status.textContent = '正在检查流畅版…';
        try {
            const response = await fetch(endpoint, {
                method: enqueue ? 'POST' : 'GET',
                cache: 'no-store',
                signal: AbortSignal.timeout(10000)
            });
            if (!response.ok) throw new Error('status');
            const result = await response.json();
            if (id !== requestId) return;
            if (result.status === 'ready') {
                active.dataset.streamUrl = result.url;
                switchQuality();
            } else if (result.status === 'failed' || result.status === 'not_requested') {
                quality.value = 'original';
                status.textContent = result.status === 'failed' ? '流畅版准备失败，可切换画质重试' : '原片播放';
            } else {
                status.textContent = result.status === 'processing' ? '流畅版准备中，当前播放原片' : '流畅版已排队，当前播放原片';
                streamTimer = setTimeout(checkStream, 8000);
            }
        } catch {
            if (id !== requestId) return;
            status.textContent = '暂时无法检查流畅版，当前可播放原片';
            streamTimer = setTimeout(checkStream, 15000);
        }
    }
    quality.addEventListener('change', () => checkStream(true));

    function setExpanded(chapter, expanded) {
        chapter.setAttribute('aria-expanded', String(expanded));
        chapter.nextElementSibling.hidden = !expanded;
    }

    const groups = [...document.querySelectorAll('.lesson-group')];
    for (const chapter of list.querySelectorAll('.chapter')) {
        chapter.addEventListener('click', () => setExpanded(chapter, chapter.nextElementSibling.hidden));
    }

    function filterLessons() {
        const term = search.value.trim().toLowerCase();
        let total = 0;
        for (const group of groups) {
            const chapter = group.querySelector('.chapter');
            const name = chapter?.querySelector('span').textContent || '';
            let matches = 0;
            for (const lesson of group.querySelectorAll('.lesson')) {
                lesson.hidden = !(name + ' ' + lesson.dataset.filename).toLowerCase().includes(term);
                if (!lesson.hidden) matches++;
            }
            group.hidden = !matches;
            if (chapter) {
                chapter.querySelector('small').textContent = matches + ' 节';
                if (term) setExpanded(chapter, true);
            }
            total += matches;
        }
        byId('lessonCount').textContent = (term ? '找到 ' : '共 ') + total + ' 节';
        byId('noMatches').hidden = total > 0;
        list.scrollTop = 0;
    }

    function locate() {
        if (search?.value) {
            search.value = '';
            filterLessons();
        }
        const chapter = active.closest('.lesson-group').querySelector('.chapter');
        if (chapter) setExpanded(chapter, true);
        const top = active.getBoundingClientRect().top - list.getBoundingClientRect().top;
        list.scrollTop += top - (list.clientHeight - active.offsetHeight) / 2;
    }

    search?.addEventListener('input', filterLessons);
    byId('locate')?.addEventListener('click', () => {
        locate();
        active.scrollIntoView({ block: 'nearest' });
    });
    byId('resetSearch').addEventListener('click', () => {
        search.value = '';
        filterLessons();
        search.focus();
    });
    byId('focusMode').addEventListener('click', event => {
        const enabled = workspace.classList.toggle('focus');
        const button = event.currentTarget;
        button.setAttribute('aria-pressed', String(enabled));
        button.querySelector('span').textContent = enabled ? '显示目录' : '专注模式';
        button.setAttribute('aria-label', button.textContent.trim());
        if (!enabled && !search?.value) locate();
    });

    function selectLesson(lesson) {
        if (!lesson || lesson === active) return;
        save();
        player.pause();
        const previous = active;
        active = lesson;
        previous.setAttribute('aria-pressed', 'false');
        updateLessonStatus(previous);
        active.setAttribute('aria-pressed', 'true');
        updateLessonStatus(active);
        const index = lessons.indexOf(active);
        byId('previousLesson').disabled = index === 0;
        byId('nextLesson').disabled = index === lessons.length - 1;
        byId('currentVideoName').textContent = lesson.querySelector('.lesson-title').textContent;
        byId('lessonIndex').textContent = lesson.querySelector('.number').textContent;
        byId('videoSize').textContent = lesson.dataset.size;
        byId('saveStatus').textContent = saveHint;
        const link = byId('downloadVideo');
        link.href = lesson.dataset.src;
        link.download = lesson.dataset.filename;
        pendingPosition = null;
        pendingPlay = false;
        lastSave = 0;
        status.classList.remove('ready');
        loadVideo(lesson.dataset.src);
        checkStream(true);
    }

    for (const lesson of lessons) {
        const label = lesson.querySelector('.lesson-title');
        label.textContent = label.textContent.replace(/\.(mp4|mov|m4v|webm|avi|mkv)$/i, '');
        updateLessonStatus(lesson);
        lesson.addEventListener('click', () => {
            selectLesson(lesson);
            if (player.getBoundingClientRect().top < 0) player.scrollIntoView({ block: 'start' });
        });
    }
    if (lessons.length > 1) {
        byId('currentVideoName').textContent = active.querySelector('.lesson-title').textContent;
        byId('previousLesson').addEventListener('click', () => {
            selectLesson(lessons[lessons.indexOf(active) - 1]);
            locate();
        });
        byId('nextLesson').addEventListener('click', () => {
            selectLesson(lessons[lessons.indexOf(active) + 1]);
            locate();
        });
    }

    if (player.readyState >= 1) metadata();
    checkStream(true);
})();
