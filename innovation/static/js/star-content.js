const starUploadForm = document.getElementById('starUploadForm');
if (starUploadForm) {
    starUploadForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        const submitButton = document.getElementById('starSubmitButton');
        const status = document.getElementById('starFormStatus');
        submitButton.disabled = true;
        status.className = 'star-form-status text-primary';
        status.textContent = '正在保存...';
        try {
            const response = await fetch(STAR_PAGE.addUrl, {
                method: 'POST',
                body: new FormData(starUploadForm),
                credentials: 'same-origin'
            });
            const result = await response.json().catch(() => ({}));
            if (!response.ok || !result.success) {
                throw new Error(result.message || '保存失败，请稍后重试');
            }
            status.className = 'star-form-status text-success';
            status.textContent = result.message || '添加成功';
            const destination = STAR_PAGE.sectionUrl + '?tab=' + encodeURIComponent(result.section || 'share');
            window.setTimeout(() => window.location.assign(destination), 500);
        } catch (error) {
            status.className = 'star-form-status text-danger';
            status.textContent = error.message || '保存失败，请稍后重试';
            submitButton.disabled = false;
        }
    });
}

const starEditForm = document.getElementById('starEditForm');
const starEditModalElement = document.getElementById('starEditModal');
const starEditModal = starEditModalElement && window.bootstrap
    ? bootstrap.Modal.getOrCreateInstance(starEditModalElement)
    : null;

document.querySelectorAll('.star-edit-button').forEach((button) => {
    button.addEventListener('click', () => {
        if (!starEditForm || !starEditModal) {
            return;
        }
        starEditForm.dataset.editUrl = button.getAttribute('data-edit-url') || '';
        starEditForm.dataset.section = button.getAttribute('data-section') || 'share';
        document.getElementById('starEditCopy').value = button.getAttribute('data-copy') || '';
        const status = document.getElementById('starEditStatus');
        status.className = 'star-form-status';
        status.textContent = '';
        starEditModal.show();
    });
});

if (starEditForm) {
    starEditForm.addEventListener('submit', async (event) => {
        event.preventDefault();
        const submitButton = document.getElementById('starEditSubmitButton');
        const status = document.getElementById('starEditStatus');
        submitButton.disabled = true;
        status.className = 'star-form-status text-primary';
        status.textContent = '正在保存...';
        try {
            const response = await fetch(starEditForm.dataset.editUrl, {
                method: 'PUT',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({copy: document.getElementById('starEditCopy').value}),
                credentials: 'same-origin'
            });
            const result = await response.json().catch(() => ({}));
            if (!response.ok || !result.success) {
                throw new Error(result.message || '修改失败，请稍后重试');
            }
            status.className = 'star-form-status text-success';
            status.textContent = result.message || '修改成功';
            const destination = STAR_PAGE.sectionUrl + '?tab=' + encodeURIComponent(result.section || starEditForm.dataset.section || 'share');
            window.setTimeout(() => window.location.assign(destination), 400);
        } catch (error) {
            status.className = 'star-form-status text-danger';
            status.textContent = error.message || '修改失败，请稍后重试';
            submitButton.disabled = false;
        }
    });
}

document.querySelectorAll('.star-delete-button').forEach((button) => {
    button.addEventListener('click', async () => {
        if (!window.confirm('确定删除这条内容吗？删除后无法恢复。')) {
            return;
        }
        button.disabled = true;
        try {
            const response = await fetch(button.getAttribute('data-delete-url'), {
                method: 'DELETE',
                credentials: 'same-origin'
            });
            const result = await response.json().catch(() => ({}));
            if (!response.ok || !result.success) {
                throw new Error(result.message || '删除失败，请稍后重试');
            }
            const destination = STAR_PAGE.sectionUrl + '?tab=' + encodeURIComponent(result.section || 'share');
            window.location.assign(destination);
        } catch (error) {
            window.alert(error.message || '删除失败，请稍后重试');
            button.disabled = false;
        }
    });
});
