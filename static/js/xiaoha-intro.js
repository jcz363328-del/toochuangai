// Shared by the portal and direct Streamlit launches. Keep playback scoped
// to this document so that feature changes and reconnects never restart it.
(() => {
    const source = document.currentScript.dataset.video;
    const still = document.getElementById('xiaoha-intro-still');
    if (!source || window.xiaohaIntroStarted ||
        (window !== window.top && window.name === 'xiaoha-portal-workbench') ||
        window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
        still?.remove();
        return;
    }
    window.xiaohaIntroStarted = true;

    const overlay = document.createElement('dialog');
    overlay.id = 'xiaoha-intro';
    overlay.setAttribute('aria-label', '小哈开场动画，点击或按 Esc 跳过');
    overlay.style.cssText = `
        position:fixed; inset:0; width:100%; height:100%; max-width:none; max-height:none;
        margin:0; padding:0; border:0; overflow:hidden; background:#130f2e;
        cursor:pointer; outline:none; transition:opacity 150ms ease-out;
    `;
    const video = document.createElement('video');
    video.style.cssText = 'display:block;width:100%;height:100%;object-fit:contain;pointer-events:none';
    // Keep the exact opening composition on screen until a decoded frame
    // reaches the compositor, even if autoplay clears the native poster early.
    if (still) {
        overlay.append(still);
        const reveal = () => still.remove();
        if (video.requestVideoFrameCallback) video.requestVideoFrameCallback(reveal);
        else video.addEventListener('playing', reveal, { once: true });
    }
    video.muted = true;
    video.defaultMuted = true;
    video.playsInline = true;
    video.disablePictureInPicture = true;
    video.setAttribute('webkit-playsinline', '');
    overlay.append(video);
    document.body.append(overlay);

    // A broken or blocked video must never keep the workbench inaccessible.
    let timeout = setTimeout(finish, 2400);
    function finish() {
        if (!overlay.isConnected) return;
        clearTimeout(timeout);
        window.removeEventListener('pagehide', finish);
        if (overlay.open) overlay.close();
        overlay.remove();
        video.pause();
        video.removeAttribute('src');
        video.load();
    }
    overlay.onclick = finish;
    overlay.oncancel = finish;
    window.addEventListener('pagehide', finish);
    video.onerror = finish;
    video.addEventListener('playing', () => {
        clearTimeout(timeout);
        timeout = setTimeout(finish, 4000);
    }, { once: true });
    video.onended = () => {
        overlay.style.opacity = '0';
        clearTimeout(timeout);
        timeout = setTimeout(finish, 160);
    };
    try {
        overlay.showModal();
        video.src = source;
        video.play().catch(finish);
    } catch {
        finish();
    }
})();
