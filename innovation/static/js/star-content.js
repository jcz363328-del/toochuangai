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
const starEditImages = document.getElementById('starEditImages');
const starEditImagePreview = document.getElementById('starEditImagePreview');
const starEditImagesReset = document.getElementById('starEditImagesReset');
let starEditImageUrls = [];

function resetStarEditImages() {
    starEditImageUrls.forEach(url => URL.revokeObjectURL(url));
    starEditImageUrls = [];
    if (starEditImages) starEditImages.value = '';
    if (starEditImagePreview) {
        starEditImagePreview.replaceChildren();
        starEditImagePreview.hidden = true;
    }
    if (starEditImagesReset) starEditImagesReset.hidden = true;
}

starEditImages?.addEventListener('change', () => {
    starEditImageUrls.forEach(url => URL.revokeObjectURL(url));
    starEditImageUrls = [];
    starEditImagePreview.replaceChildren();
    const files = Array.from(starEditImages.files);
    starEditImagePreview.hidden = files.length === 0;
    starEditImagesReset.hidden = files.length === 0;
    files.forEach(file => {
        const url = URL.createObjectURL(file);
        starEditImageUrls.push(url);
        const figure = document.createElement('figure');
        const image = document.createElement('img');
        image.src = url;
        image.alt = file.name;
        const caption = document.createElement('figcaption');
        caption.textContent = file.name;
        caption.title = file.name;
        figure.append(image, caption);
        starEditImagePreview.append(figure);
    });
    const status = document.getElementById('starEditStatus');
    status.className = 'star-form-status text-muted';
    status.textContent = files.length ? `已选择 ${files.length} 张新图片，保存后生效` : '';
});
starEditImagesReset?.addEventListener('click', () => {
    resetStarEditImages();
    const status = document.getElementById('starEditStatus');
    status.className = 'star-form-status text-muted';
    status.textContent = '已取消图片替换，原图保持不变';
});
starEditModalElement?.addEventListener('hidden.bs.modal', resetStarEditImages);

document.querySelectorAll('.star-edit-button').forEach((button) => {
    button.addEventListener('click', () => {
        if (!starEditForm || !starEditModal) {
            return;
        }
        starEditForm.dataset.editUrl = button.getAttribute('data-edit-url') || '';
        starEditForm.dataset.section = button.getAttribute('data-section') || 'share';
        starEditForm.dataset.originalCopy = button.getAttribute('data-copy') || '';
        document.getElementById('starEditCopy').value = starEditForm.dataset.originalCopy;
        resetStarEditImages();
        document.getElementById('starEditImageCount').textContent = `（当前 ${button.dataset.imageCount || 0} 张）`;
        document.getElementById('starEditSubmitButton').disabled = false;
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
        if (submitButton.disabled) return;
        const data = new FormData();
        const copy = document.getElementById('starEditCopy').value;
        if (copy !== starEditForm.dataset.originalCopy) data.append('copy', copy);
        Array.from(starEditImages.files).forEach(file => data.append('images', file));
        if (!data.has('copy') && !data.has('images')) {
            status.className = 'star-form-status text-muted';
            status.textContent = '请修改文字或选择新图片';
            return;
        }
        submitButton.disabled = true;
        status.className = 'star-form-status text-primary';
        status.textContent = '正在保存...';
        try {
            const response = await fetch(starEditForm.dataset.editUrl, {
                method: 'PUT',
                body: data,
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
