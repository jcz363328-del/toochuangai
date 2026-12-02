// Keep an unsubmitted handling form in this tab while Feishu restores login.
window.InnovationHandleAuth = {
    key: 'innovation.handle.auth-draft',
    save(data, userId) {
        try {
            sessionStorage.setItem(this.key, JSON.stringify({data, userId, savedAt: Date.now()}));
            return true;
        } catch (error) {
            return false;
        }
    },
    take(userId) {
        try {
            const raw = sessionStorage.getItem(this.key);
            if (!raw) return null;
            sessionStorage.removeItem(this.key);
            const draft = JSON.parse(raw);
            if (!draft.data || !draft.savedAt || Date.now() - draft.savedAt > 30 * 60 * 1000) return null;
            if (draft.userId && draft.userId !== userId) return null;
            return draft.data;
        } catch (error) {
            return null;
        }
    },
    recover(error, data, userId) {
        const response = error.response;
        if (response?.status !== 401 || !response.data?.auth_url) return false;
        const url = new URL(response.data.auth_url, window.location.origin);
        if (url.origin !== window.location.origin || url.pathname !== '/feishu/auth') return false;
        if (!this.save(data, userId)) {
            InnovationApp.showMessage('登录已失效。请保留此页，在新窗口重新登录后返回提交，避免丢失处理备注。', 'error');
            return true;
        }
        // Always return to a page, never a POST API. The restored form is not
        // submitted automatically, including when the authenticating user changes.
        url.searchParams.set('next', '/innovation/manage?resume_handle=1');
        window.location.assign(url.href);
        return true;
    }
};
