let currentUser = LOGGED_IN_USER;
let userPoints = 0;
let pointsLoaded = false;
let allRewards = [];
let rewardsLoaded = false;
let popularRewards = [];
let popularRewardsAvailable = true;
let rewardCategories = [];
const isNewYear = document.getElementById('rewardsList').dataset.storefront === 'new-year';
// null chooses the initial category; '' is the explicit "all gifts" option.
let selectedCategory = isNewYear ? '' : null;
const exchangingRewards = new Set();

function escapeRewardText(value) {
    return String(value ?? '').replace(/[&<>"']/g, character => ({
        '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[character]));
}

function showToast(message, type = 'info') {
    InnovationApp.showMessage(message, type);
}

document.addEventListener('DOMContentLoaded', () => {
    const preview = document.getElementById('rewardPreview');
    preview.addEventListener('click', event => {
        if (event.target === preview || event.target.closest('button')) preview.close();
    });
    document.getElementById('current-year').textContent = new Date().getFullYear() + (isNewYear ? ' 年累计' : '年总获得积分');
    document.getElementById('rewardSearch').addEventListener('input', applyRewardFilters);
    document.getElementById('rewardSort').addEventListener('change', applyRewardFilters);
    document.getElementById('redeemableOnly').addEventListener('change', applyRewardFilters);
    document.getElementById('pointRecordsToggle').addEventListener('click', () => {
        setPointRecordsExpanded(document.getElementById('pointRecordsPanel').hidden);
    });
    document.getElementById('pointRecordsClose').addEventListener('click', () => setPointRecordsExpanded(false));
    document.getElementById('rewardCategories')?.addEventListener('change', event => {
        const radio = event.target.closest('input[data-category]');
        if (!radio || !radio.checked) return;
        selectedCategory = radio.dataset.category;
        document.querySelectorAll('#rewardCategories label').forEach(label => {
            label.classList.toggle('is-selected', label.querySelector('input').checked);
        });
        applyRewardFilters();
    });
    loadRewards();
    loadUserPoints();
});

function setPointRecordsExpanded(expanded) {
    const panel = document.getElementById('pointRecordsPanel');
    const toggle = document.getElementById('pointRecordsToggle');
    panel.hidden = !expanded;
    toggle.setAttribute('aria-expanded', String(expanded));
    toggle.querySelector('span').textContent = expanded ? '收起积分记录' : '积分记录';
    const target = expanded ? document.getElementById('pointRecordsTitle') : toggle;
    target.focus({preventScroll: true});
    (expanded ? panel : toggle).scrollIntoView({
        behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
        block: expanded ? 'start' : 'center'
    });
}

async function loadUserPoints() {
    if (!currentUser) {
        document.getElementById('pointRecords').textContent = '登录后查看积分记录';
        return;
    }
    try {
        const response = await axios.get('/innovation/api/get_user_points');
        if (!response.data.success) throw new Error(response.data.message || '请重试');
        const data = response.data.data;
        userPoints = Number(data.current_points) || 0;
        pointsLoaded = true;
        document.getElementById('current-points').textContent = userPoints;
        document.getElementById('annual-points').textContent = data.annual_points;
        document.getElementById('total-earned').textContent = data.total_earned_points;
        loadPointRecords();
    } catch (error) {
        pointsLoaded = false;
        showToast('获取积分失败，请点击刷新重试', 'error');
        document.getElementById('pointRecords').textContent = '积分记录加载失败，请刷新重试';
    }
    updateRewardButtons();
}

async function loadRewards() {
    const container = document.getElementById('rewardsList');
    const popularContainer = document.getElementById('popularRewardsList');
    container.setAttribute('aria-busy', 'true');
    popularContainer?.setAttribute('aria-busy', 'true');
    try {
        const response = await axios.get('/innovation/api/get_rewards', {
            params: isNewYear ? {storefront: 'new-year'} : {}
        });
        if (!response.data.success) throw new Error(response.data.message || '请重试');
        allRewards = response.data.data.rewards || [];
        rewardsLoaded = true;
        if (isNewYear) {
            applyRewardFilters();
            return;
        }
        rewardCategories = response.data.data.categories || [];
        popularRewards = response.data.data.popular_rewards || [];
        popularRewardsAvailable = response.data.data.popular_rewards_available !== false
            && Array.isArray(response.data.data.popular_rewards);
        if (selectedCategory === null || (selectedCategory !== '' && !rewardCategories.includes(selectedCategory))) {
            selectedCategory = getDefaultRewardCategory();
        }
        renderRewardCategories();
        renderPopularRewards();
        applyRewardFilters();
    } catch (error) {
        allRewards = [];
        rewardsLoaded = false;
        popularRewards = [];
        popularRewardsAvailable = false;
        renderPopularRewards();
        document.getElementById('rewardResults').textContent = '礼品加载失败';
        container.innerHTML = '<div class="reward-empty"><i class="bi bi-wifi-off" aria-hidden="true"></i><p>暂时无法加载礼品，请稍后重试</p><button type="button" class="btn btn-outline-primary btn-sm" onclick="loadRewards()">重新加载</button></div>';
    } finally {
        container.setAttribute('aria-busy', 'false');
        popularContainer?.setAttribute('aria-busy', 'false');
    }
}

function getDefaultRewardCategory() {
    return rewardCategories.find(category => allRewards.some(reward => reward.category === category))
        || rewardCategories[0] || '';
}

function renderRewardCategories() {
    const container = document.getElementById('rewardCategories');
    container.replaceChildren();
    ['', ...rewardCategories].forEach(category => {
        const label = document.createElement('label');
        const checked = selectedCategory === category;
        label.className = 'reward-category' + (checked ? ' is-selected' : '');
        const input = document.createElement('input');
        input.type = 'radio';
        input.name = 'rewardCategoryFilter';
        input.value = category;
        input.dataset.category = category;
        input.checked = checked;
        if (category === '') input.id = 'allRewardCategories';
        const name = document.createElement('span');
        name.textContent = category || '全部礼品';
        const count = document.createElement('span');
        count.className = 'reward-category-count';
        count.textContent = `(${category === '' ? allRewards.length : allRewards.filter(reward => reward.category === category).length})`;
        label.append(input, name, count);
        container.append(label);
    });
}

function resetRewardFilters() {
    if (!isNewYear) {
        selectedCategory = getDefaultRewardCategory();
        renderRewardCategories();
    }
    document.getElementById('rewardSearch').value = '';
    document.getElementById('redeemableOnly').checked = false;
    applyRewardFilters();
}

function canRedeemReward(reward) {
    return currentUser && pointsLoaded && reward.stock !== 0 && userPoints >= reward.points_required;
}

function previewRewardImage(button) {
    const source = button.querySelector('img');
    const dialog = document.getElementById('rewardPreview');
    const image = dialog.querySelector('img');
    image.alt = source.alt;
    image.src = source.currentSrc || source.src;
    dialog.showModal();
}

function rewardImageMarkup(reward) {
    let imagePath = reward.image_path || '';
    if (imagePath && !imagePath.startsWith('/') && !/^https?:\/\//i.test(imagePath)) {
        imagePath = imagePath.startsWith('rewards/') ? `/uploads/${imagePath}` : `/static/rewards/${imagePath}`;
    }
    return `<div class="reward-image-container">
        ${imagePath ? `<button class="reward-zoom" type="button" aria-label="放大查看${escapeRewardText(reward.name)}" aria-haspopup="dialog" onclick="previewRewardImage(this)">
            <img src="${escapeRewardText(imagePath)}" alt="${escapeRewardText(reward.name)}" loading="lazy" style="object-fit: contain; object-position: center;" onerror="this.parentElement.nextElementSibling.style.display='flex'; this.parentElement.remove();">
        </button>` : ''}
        <div class="reward-image-fallback" ${imagePath ? 'style="display:none"' : ''}><i class="bi bi-gift" aria-hidden="true"></i><span>好礼待兑换</span></div>
    </div>`;
}

function rewardExchangeButton(reward, classes = '') {
    const busy = exchangingRewards.has(reward.id);
    const disabled = !canRedeemReward(reward) || busy;
    const text = busy ? '兑换中…' : reward.stock === 0 ? '暂时缺货' : !currentUser ? '请先登录' : !pointsLoaded ? '等待积分加载' : userPoints < reward.points_required ? '积分不足' : '立即兑换';
    return `<button type="button" class="btn btn-primary ${classes}" onclick="directExchange(${Number(reward.id)})" ${disabled ? 'disabled' : ''}>${text}</button>`;
}

function renderPopularRewards() {
    if (isNewYear) return;
    const container = document.getElementById('popularRewardsList');
    if (!popularRewardsAvailable) {
        container.innerHTML = '<p class="popular-rewards-status" role="status">热门兑换暂时无法加载，请稍后刷新重试</p>';
        return;
    }
    if (!popularRewards.length) {
        container.innerHTML = '<p class="popular-rewards-status" role="status">暂无兑换记录，热门礼品即将揭晓</p>';
        return;
    }
    container.innerHTML = popularRewards.map((reward, index) => `<article class="popular-reward" data-popular-reward-id="${Number(reward.id)}">
        ${rewardImageMarkup(reward)}
        <div class="popular-reward-copy">
            <span class="popular-reward-rank">TOP ${index + 1}</span>
            <h4>${escapeRewardText(reward.name)}</h4>
            <div class="popular-reward-count">已兑换 <strong>${Number(reward.exchange_count)}</strong> 件</div>
            <div class="popular-reward-footer">
                <span class="reward-price"><strong>${Number(reward.points_required)}</strong> 积分</span>
                ${rewardExchangeButton(reward, 'btn-sm')}
            </div>
        </div>
    </article>`).join('');
}

function applyRewardFilters() {
    if (!rewardsLoaded) return;
    const keyword = document.getElementById('rewardSearch').value.trim().toLocaleLowerCase();
    const onlyRedeemable = document.getElementById('redeemableOnly').checked;
    const direction = document.getElementById('rewardSort').value === 'points-desc' ? -1 : 1;
    const visible = allRewards.filter(reward =>
        (selectedCategory === '' || selectedCategory === reward.category) &&
        String(reward.name).toLocaleLowerCase().includes(keyword) &&
        (!onlyRedeemable || canRedeemReward(reward))
    ).sort((left, right) => direction * (left.points_required - right.points_required) || left.id - right.id);
    document.getElementById('rewardResults').textContent = isNewYear
        ? `共 ${visible.length} 件好礼`
        : `共 ${allRewards.length} 件礼品，当前显示 ${visible.length} 件`;
    displayRewards(visible);
}

function displayRewards(rewards) {
    const container = document.getElementById('rewardsList');
    if (!rewards.length) {
        if (isNewYear && !allRewards.length) {
            container.replaceChildren(document.getElementById('newYearEmpty').content.cloneNode(true));
            return;
        }
        const hint = isNewYear ? '没有符合条件的新年礼品，试试调整筛选条件' : '没有符合条件的礼品，试试调整分类或搜索条件';
        container.innerHTML = `<div class="reward-empty"><i class="bi bi-gift" aria-hidden="true"></i><p>${allRewards.length ? hint : '暂无礼品，敬请期待'}</p>${allRewards.length ? '<button type="button" class="btn btn-outline-primary btn-sm" onclick="resetRewardFilters()">重置筛选</button>' : ''}</div>`;
        return;
    }
    container.innerHTML = rewards.map(reward => {
        return `<article class="reward-card" data-reward-id="${Number(reward.id)}">
            ${rewardImageMarkup(reward)}
            <div class="reward-card-content">
                ${isNewYear ? '' : `<span class="reward-card-category">${escapeRewardText(reward.category)}</span>`}
                <h3>${escapeRewardText(reward.name)}</h3>
                ${reward.description ? `<p class="reward-description">${escapeRewardText(reward.description)}</p>` : ''}
                <div class="reward-card-meta"><span class="reward-price"><strong>${Number(reward.points_required)}</strong> 积分</span><span class="reward-stock">${reward.stock === -1 ? '库存充足' : reward.stock === 0 ? '已兑完' : `剩余 ${Number(reward.stock)} 件`}</span></div>
                ${rewardExchangeButton(reward, 'w-100')}
            </div>
        </article>`;
    }).join('');
}

function updateRewardButtons() {
    // Keep the selected category, search and sort after points are refreshed.
    if (rewardsLoaded) {
        applyRewardFilters();
        renderPopularRewards();
    }
}

async function directExchange(rewardId) {
    const reward = allRewards.find(item => item.id === rewardId);
    if (!reward || !canRedeemReward(reward) || exchangingRewards.has(rewardId)) return;
    if (!confirm(`确认兑换「${reward.name}」吗？\n需要消耗 ${reward.points_required} 积分`)) return;
    exchangingRewards.add(rewardId);
    updateRewardButtons();
    try {
        const payload = {reward_id: rewardId};
        if (isNewYear) payload.storefront = 'new-year';
        const response = await axios.post('/innovation/api/exchange_reward', payload);
        if (!response.data.success) throw new Error(response.data.message || '请重试');
        showToast('兑换成功！人力部门将收到通知并安排发放。', 'success');
        await Promise.all([loadUserPoints(), loadRewards()]);
    } catch (error) {
        showToast('兑换失败：' + (error.response?.data?.message || error.message || '请重试'), 'error');
    } finally {
        exchangingRewards.delete(rewardId);
        updateRewardButtons();
    }
}

function displayPointRecords(records) {
    const container = document.getElementById('pointRecords');

    if (records.length === 0) {
        container.innerHTML = '<p class="text-muted">暂无积分记录</p>';
        return;
    }

    let html = `
        <div class="mb-3">
            <h6>积分记录统计</h6>
            <div class="row text-center">
                <div class="col-3">
                    <div class="card border-success">
                        <div class="card-body py-2">
                            <small class="text-muted">累计获得</small>
                            <div class="h6 text-success mb-0" id="stats-earned">0</div>
                        </div>
                    </div>
                </div>
                <div class="col-3">
                    <div class="card border-danger">
                        <div class="card-body py-2">
                            <small class="text-muted">累计消费</small>
                            <div class="h6 text-danger mb-0" id="stats-spent">0</div>
                        </div>
                    </div>
                </div>
                <div class="col-3">
                    <div class="card border-info">
                        <div class="card-body py-2">
                            <small class="text-muted">获得次数</small>
                            <div class="h6 text-info mb-0" id="stats-earn-count">0</div>
                        </div>
                    </div>
                </div>
                <div class="col-3">
                    <div class="card border-warning">
                        <div class="card-body py-2">
                            <small class="text-muted">消费次数</small>
                            <div class="h6 text-warning mb-0" id="stats-spend-count">0</div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
        <div class="table-responsive">
            <table class="table table-sm table-hover">
                <thead class="table-light">
                    <tr>
                        <th width="20%">时间</th>
                        <th width="15%">类型</th>
                        <th width="15%">积分</th>
                        <th width="20%">来源</th>
                        <th width="30%">说明</th>
                    </tr>
                </thead>
                <tbody>`;

    records.forEach(record => {
        const formattedTime = new Date(record.record_time).toLocaleString('zh-CN', {
            year: 'numeric',
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit'
        });

        const typeClass = record.points > 0 ? 'text-success' : 'text-danger';
        const typeBadge = record.points > 0 ?
            '<span class="badge bg-success">📈 获得</span>' :
            '<span class="badge bg-danger">📉 消费</span>';

        html += `
            <tr>
                <td><small class="text-muted">${formattedTime}</small></td>
                <td>${typeBadge}</td>
                <td><span class="fw-bold ${typeClass}">${escapeRewardText(record.formatted_points)}</span></td>
                <td><small class="text-muted">${escapeRewardText(record.source)}</small></td>
                <td><small>${escapeRewardText(record.description)}</small></td>
            </tr>`;
    });

    html += '</tbody></table></div>';
    container.innerHTML = html;
}

// 加载积分记录
function loadPointRecords() {
    axios.get('/innovation/api/get_point_records')
        .then(response => {
            if (response.data.success) {
                const data = response.data.data;
                displayPointRecords(data.records);

                // 更新统计信息
                if (data.stats && data.records.length > 0) {
                    document.getElementById('stats-earned').textContent = data.stats.total_earned;
                    document.getElementById('stats-spent').textContent = data.stats.total_spent;
                    document.getElementById('stats-earn-count').textContent = data.stats.earn_count;
                    document.getElementById('stats-spend-count').textContent = data.stats.spend_count;
                }
            } else {
                document.getElementById('pointRecords').innerHTML = '<p class="text-muted">暂无积分记录</p>';
            }
        })
        .catch(error => {
            console.error('加载积分记录失败:', error);
            document.getElementById('pointRecords').innerHTML = '<p class="text-muted">加载失败</p>';
        });
}

