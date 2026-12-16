/* Feishu H5 recording bridge. Microphone authorization only follows a click. */
(() => {
    'use strict';
    const isClient = /Feishu|Lark/i.test(navigator.userAgent);
    const isDesktop = isClient && /Windows NT|Macintosh|X11/i.test(navigator.userAgent)
        && !/Android|iPhone|iPad|Mobile/i.test(navigator.userAgent)
        && !(navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const sdkUrl = 'https://lf1-cdn-tos.bytegoofy.com/goofy/lark/op/h5-js-sdk-1.5.23.js';
    let loading = null, preparing = null, manager = null, active = null, needsReload = false;

    function errorCode(error) {
        // errno 2601002 wraps the actual authentication failure. Some clients
        // put the inner code only in errString. Never expose its private ticket.
        const codes = [error?.errorCode, error?.errCode, error?.code, error?.errno]
            .map(Number).filter((code) => Number.isSafeInteger(code) && code !== 0 && Math.abs(code) < 1e10);
        const detail = [error?.errString, error?.errMsg, error?.errorMessage, error?.message, error?.msg]
            .filter((value) => typeof value === 'string').join(' ').slice(0, 16384);
        const matches = [...detail.matchAll(/(?:error\s*code|errCode)["']?\s*[:：=]\s*["']?(-?\d{1,10})\b/gi)]
            .map((match) => Number(match[1])).filter((code) => code > 0 && code < 1e10);
        return [...codes, ...matches].find((code) => code !== 2601002) || codes[0] || 0;
    }
    function message(error) {
        const code = errorCode(error);
        const text = String(error?.errMsg || error?.errString || error?.errorMessage || error?.message || error?.msg || '');
        if ([333447, 333448].includes(code)) return '飞书应用尚未信任当前页面，请管理员在应用安全设置中添加当前网页域名（含端口），再重新打开。';
        if (code === 333440) return '飞书应用配置不正确，请联系管理员检查应用 ID。';
        if (code === 333441) return '飞书页面签名校验失败（333441），请刷新页面后重新打开助手；仍失败时请联系管理员。';
        if ([333442, 333443, 333444].includes(code)) return `飞书录音授权已失效（${code}），请刷新当前页面后重试。`;
        if (code === 333449) return '当前账号不在飞书应用的可用范围内，请联系管理员。';
        if ([333445, 333446].includes(code)) return `飞书录音接口鉴权失败（${code}），请联系管理员检查应用接口配置。`;
        if (/not support|not exist|not available|未支持/i.test(text)) return '当前飞书客户端暂不支持此录音接口，请更新飞书后重试，也可以先输入文字。';
        if ([1305001, 1305002].includes(code)) return '飞书正在通话或麦克风被占用，请结束通话后再试。';
        if (/denied|deny|permission|auth deny|拒绝|权限/i.test(text)) return '麦克风权限未开启，请在飞书应用权限和系统麦克风设置中允许录音，再重试。';
        return `飞书录音连接失败${code ? `（错误码 ${code}）` : ''}，请重新打开助手再试，也可以先输入文字。`;
    }
    function loadSdk() {
        if (window.h5sdk && window.tt) return Promise.resolve();
        if (loading) return loading;
        loading = new Promise((resolve, reject) => {
            const script = document.createElement('script');
            const finish = (error) => {
                clearTimeout(timeout); script.onload = script.onerror = null;
                if (error) { script.remove(); reject(error); } else resolve();
            };
            const timeout = setTimeout(() => finish(new Error('飞书录音组件加载超时，请检查网络后重新打开助手。')), 12000);
            script.src = sdkUrl; script.async = true;
            script.onload = () => finish(window.h5sdk && window.tt ? null : new Error('无法连接飞书，请从飞书工作台重新打开应用。'));
            script.onerror = () => finish(new Error('飞书录音组件加载失败，请检查网络后重新打开助手。'));
            document.head.append(script);
        }).catch((error) => { loading = null; throw error; });
        return loading;
    }
    // Reuse one H5 authorization for profiles, chat and mobile recording.
    let authorization;
    function authorize(api, report = () => {}) {
        if (authorization) return authorization;
        authorization = (async () => {
            await loadSdk();
            const signed = await api('feishu-config', {method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({url: location.href.split('#')[0]})});
            await new Promise((resolve, reject) => {
                let settled = false, authorized = false, ready = false;
                const finish = (error) => {
                    if (settled) return;
                    settled = true; clearTimeout(timeout);
                    error ? reject(error) : resolve();
                };
                const timeout = setTimeout(() => finish(new Error('飞书录音授权超时，请从飞书工作台重新打开应用。')), 12000);
                const fail = (error) => {
                    if (settled) return;
                    report({stage: 'config', code: errorCode(error)});
                    finish(new Error(message(error)));
                };
                try {
                    window.h5sdk.error?.(fail);
                    window.h5sdk.config({appId: signed.appId, timestamp: signed.timestamp,
                        nonceStr: signed.nonceStr, signature: signed.signature,
                        jsApiList: isDesktop ? ['enterProfile', 'enterChat']
                            : ['getRecorderManager', 'getFileSystemManager', 'authorize', 'enterProfile', 'enterChat'],
                        onFail: fail,
                        onSuccess: () => { authorized = true; if (ready) finish(); }});
                    window.h5sdk.ready(() => { ready = true; if (authorized) finish(); });
                } catch (error) { fail(error); }
            });
            return signed.appId;
        })().catch(error => { authorization = null; throw error; });
        return authorization;
    }
    async function prepare(api, report = () => {}) {
        if (isDesktop) throw new Error('电脑端飞书不支持此原生录音接口。请通过系统的 HTTPS 地址使用浏览器录音，也可以先输入文字。');
        if (manager) return;
        if (preparing) return preparing;
        preparing = (async () => {
            await authorize(api, report);
            if (!window.tt?.getRecorderManager || !window.tt?.getFileSystemManager || !window.tt?.authorize) {
                throw new Error('当前飞书客户端暂不支持录音，请更新飞书后重试。');
            }
            const candidate = window.tt.getRecorderManager();
            if (!candidate?.start || !candidate?.stop || !candidate?.onStart || !candidate?.onStop || !candidate?.onError) {
                throw new Error('当前飞书客户端暂不支持录音，请更新飞书后重试。');
            }
            candidate.onStart(() => {
                if (!active || active.cancelled) { candidate.stop(); return; }
                clearTimeout(active.timeout); active.started = true;
                active.callbacks.onStart();
            });
            candidate.onError((error) => finishRecording(null, new Error(message(error))));
            candidate.onStop((result) => finishRecording(result));
            manager = candidate;
        })().finally(() => { preparing = null; });
        return preparing;
    }
    function readAudio(result) {
        return new Promise((resolve, reject) => {
            if (!result?.tempFilePath || (result.fileSize && result.fileSize > 8 * 1024 * 1024)) {
                reject(new Error('飞书未返回有效录音，请重新录制。')); return;
            }
            const timeout = setTimeout(() => reject(new Error('读取飞书录音超时，请重新录制。')), 15000);
            const fail = () => { clearTimeout(timeout); reject(new Error('读取飞书录音失败，请重新录制。')); };
            try {
                // Without encoding, Feishu returns the temporary file as ArrayBuffer.
                window.tt.getFileSystemManager().readFile({filePath: result.tempFilePath,
                    success: (file) => {
                        clearTimeout(timeout);
                        if (!(file.data instanceof ArrayBuffer) || !file.data.byteLength || file.data.byteLength > 8 * 1024 * 1024) { fail(); return; }
                        resolve(new Blob([file.data], {type: 'audio/aac'}));
                    }, fail});
            } catch (_) { fail(); }
        });
    }
    async function finishRecording(result, error = null) {
        const session = active;
        if (!session) return;
        clearTimeout(session.timeout);
        active = null;
        if (session.cancelled) return;
        if (error) { session.callbacks.onError(error); return; }
        try {
            const blob = await readAudio(result);
            if (!session.cancelled) session.callbacks.onStop(blob);
        } catch (readError) { if (!session.cancelled) session.callbacks.onError(readError); }
    }
    function start(callbacks) {
        if (!manager) throw new Error('飞书录音尚未就绪，请重新打开助手。');
        if (needsReload) throw new Error('飞书录音响应超时，请刷新当前页面后重试。');
        if (active) throw new Error('上一段录音正在结束，请稍后再试。');
        const session = {callbacks, cancelled: false, requested: false, timeout: null};
        active = session;
        const timeoutError = () => {
            if (active !== session) return;
            // With no session IDs in native events, don't let a timed-out event
            // be mistaken for a subsequent recording on the same page.
            needsReload = true;
            session.cancelled = true; active = null;
            if (session.requested) { try { manager.stop(); } catch (_) {} }
            callbacks.onError(new Error('飞书未响应录音请求，请检查麦克风授权后重新打开页面。'));
        };
        session.timeout = setTimeout(timeoutError, 60000);
        try {
            window.tt.authorize({scope: 'scope.record',
                success: () => {
                    if (session.cancelled || active !== session) return;
                    session.requested = true;
                    try { manager.start({duration: 120000, sampleRate: 16000, numberOfChannels: 1, encodeBitRate: 48000, format: 'aac'}); }
                    catch (error) { finishRecording(null, new Error(message(error))); }
                },
                fail: () => {
                    if (active === session) finishRecording(null, new Error('麦克风权限未开启，请在飞书应用权限和系统麦克风设置中允许录音，再重试。'));
                }});
        } catch (error) { finishRecording(null, new Error(message(error))); }
        return {
            stop() {
                if (session.cancelled || active !== session) return;
                clearTimeout(session.timeout);
                session.timeout = setTimeout(timeoutError, 15000);
                try { manager.stop(); } catch (error) { finishRecording(null, new Error(message(error))); }
            },
            cancel() {
                session.cancelled = true;
                if (active !== session) return;
                clearTimeout(session.timeout);
                if (session.requested) {
                    // Keep the session until onStop so an old callback cannot affect a new recording.
                    session.timeout = setTimeout(() => {
                        if (active === session) { needsReload = true; active = null; }
                    }, 15000);
                    try { manager.stop(); } catch (_) { active = null; }
                } else active = null;
            }
        };
    }
    window.InnovationFeishuRecorder = {isClient, isDesktop, authorize, prepare, start};
})();
