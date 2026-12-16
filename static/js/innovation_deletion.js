(() => {
    'use strict';
    const dialog = document.getElementById('innovationDeleteDialog');
    const scope = document.getElementById('deleteTargetType');
    const input = document.getElementById('deleteProjectId');
    const label = document.getElementById('deleteProjectLabel');
    const status = document.getElementById('deleteProjectStatus');
    const button = document.getElementById('deleteProjectBtn');
    let preview;

    function resetTarget() {
        const special = scope.value === 'special';
        label.textContent = special ? '专项编号' : '提案编号';
        input.placeholder = special ? '请输入专项编号，例如 003' : '请输入提案编号';
        input.value = '';
        status.textContent = '';
    }
    scope.addEventListener('change', resetTarget);
    input.addEventListener('input', () => { status.textContent = ''; });
    dialog?.addEventListener('click', event => {
        if (event.target === dialog) dialog.close();
    });
    dialog?.addEventListener('close', () => {
        // Closing during preview must not bring up a confirmation later.
        preview?.abort();
        scope.value = 'proposal';
        resetTarget();
    });

    function confirmDeletion(project, special) {
        const type = special ? '专项' : '提案';
        const title = (project.title || '').trim() || '（无标题）';
        let content = (project.content || '').trim() || '（无内容）';
        if (content.length > 500) content = content.slice(0, 500) + '\n……（内容较长，已展示前500字）';
        return window.confirm(
            '请确认要彻底删除的' + type + '：\n\n' +
            type + '编号：' + project.display_number + '\n' +
            '标题：' + title + '\n' +
            '内容：' + content + '\n\n' +
            (project.already_deleted ? '该专项此前已标记删除，本次将清理残留记录。\n' : '') +
            '将删除 ' + project.proposal_count + ' 条提案，以及关联流转、评分、积分和收藏等记录。\n' +
            (special ? '关联提案编号：' + (project.proposal_ids.join('、') || '无') + '\n' : '') +
            '删除后无法恢复，是否继续？'
        );
    }

    window.deleteInnovationProject = async function () {
        if (button.disabled) return;
        const projectId = input.value.trim();
        const targetType = scope.value;
        if (!/^\d+$/.test(projectId)) {
            status.className = 'error';
            status.textContent = projectId ? '编号必须为数字' : '请输入' + label.textContent;
            input.focus();
            return;
        }
        const oldText = button.textContent;
        button.disabled = scope.disabled = input.disabled = true;
        button.textContent = '正在读取预览…';
        status.className = '';
        status.textContent = '';
        try {
            preview = new AbortController();
            const query = new URLSearchParams({project_id: projectId, target_type: targetType});
            const response = await fetch('/api/ai/innovation_project_preview?' + query, {signal: preview.signal});
            const result = await response.json();
            preview = null;
            if (dialog && !dialog.open) return;
            if (!response.ok || !result.success) throw new Error(result.message || '未能读取项目内容');
            const project = result.data;
            if (!confirmDeletion(project, targetType === 'special')) {
                status.textContent = '已取消删除';
                return;
            }
            button.textContent = '删除中…';
            const deletion = await fetch('/api/ai/delete_innovation_project', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    project_id: projectId, target_type: targetType,
                    target_id: project.target_id, proposal_ids: project.proposal_ids
                })
            });
            const data = await deletion.json();
            if (!deletion.ok || !data.success) throw new Error(data.message || '删除失败');
            status.className = 'success';
            status.textContent = data.message || '删除成功';
            input.value = '';
        } catch (error) {
            if (error.name === 'AbortError') return;
            status.className = 'error';
            status.textContent = error.message || '删除异常';
        } finally {
            preview = null;
            button.disabled = scope.disabled = input.disabled = false;
            button.textContent = oldText;
        }
    };
})();
