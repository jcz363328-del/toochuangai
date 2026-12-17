/* Progressive filter controls; existing field IDs remain the API's source of truth. */
(() => {
    document.addEventListener('DOMContentLoaded', () => {
        const panel = document.querySelector('.innovation-filter-panel');
        if (!panel) return;
        let opened = null;
        const synchronizers = [];
        const node = (tag, className, text) => {
            const element = document.createElement(tag);
            if (className) element.className = className;
            if (text !== undefined) element.textContent = text;
            return element;
        };
        const button = (className, text) => {
            const element = node('button', className, text);
            element.type = 'button';
            return element;
        };

        function positionPopover() {
            if (!opened) return;
            const { trigger, popover } = opened;
            const rect = trigger.getBoundingClientRect();
            if (!trigger.getClientRects().length || rect.bottom < 0 || rect.top > innerHeight) {
                close();
                return;
            }
            const below = innerHeight - rect.bottom - 8;
            const above = rect.top - 8;
            popover.style.maxHeight = `${Math.max(140, Math.max(below, above) - 12)}px`;
            const size = popover.getBoundingClientRect();
            popover.style.left = `${Math.max(12, Math.min(rect.left, innerWidth - size.width - 12))}px`;
            popover.style.top = `${Math.max(12, below >= size.height || below >= above ? rect.bottom + 6 : rect.top - size.height - 6)}px`;
        }
        function close(restoreFocus = false) {
            if (!opened) return;
            const previous = opened;
            opened = null;
            previous.popover.hidden = true;
            previous.trigger.setAttribute('aria-expanded', 'false');
            if (restoreFocus) previous.trigger.focus({ preventScroll: true });
        }
        function connect(trigger, popover, prepare, focus) {
            const control = { trigger, popover };
            function open() {
                close();
                if (prepare) prepare();
                opened = control;
                popover.hidden = false;
                trigger.setAttribute('aria-expanded', 'true');
                positionPopover();
                if (focus) focus();
            }
            trigger.addEventListener('click', () => opened === control ? close(true) : open());
            trigger.addEventListener('keydown', event => {
                if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
                    event.preventDefault();
                    open();
                }
            });
            popover.querySelectorAll('[data-filter-close]').forEach(element => element.addEventListener('click', () => close(true)));
        }
        document.addEventListener('pointerdown', event => {
            if (opened && !opened.popover.contains(event.target) && !opened.trigger.contains(event.target)) close();
        });
        document.addEventListener('focusin', event => {
            if (opened && !opened.popover.contains(event.target) && !opened.trigger.contains(event.target)) close();
        });
        document.addEventListener('keydown', event => {
            if (opened && event.key === 'Escape') {
                event.preventDefault();
                close(true);
            }
        });
        window.addEventListener('resize', positionPopover);
        document.addEventListener('scroll', event => {
            if (opened && !opened.popover.contains(event.target)) positionPopover();
        }, true);

        panel.querySelectorAll('select[data-filter-select]').forEach(select => {
            const label = select.dataset.filterSelect;
            const searchable = select.hasAttribute('data-filter-search');
            const control = node('div', 'filter-control');
            const trigger = button('filter-trigger');
            trigger.id = `${select.id}Trigger`;
            trigger.setAttribute('aria-haspopup', 'listbox');
            trigger.setAttribute('aria-expanded', 'false');
            trigger.setAttribute('aria-controls', `${select.id}Options`);
            const value = node('span', 'filter-value');
            const chevron = node('i', 'bi bi-chevron-down');
            chevron.setAttribute('aria-hidden', 'true');
            trigger.append(value, chevron);
            const popover = node('div', 'filter-popover');
            popover.id = `${select.id}Popover`;
            popover.hidden = true;
            const heading = node('div', 'filter-popover-heading', label);
            if (searchable) heading.append(node('span', '', '可搜索'));
            popover.append(heading);
            let search;
            if (searchable) {
                search = node('input', 'filter-select-search');
                search.type = 'search';
                search.placeholder = '搜索部门名称';
                search.setAttribute('aria-label', `搜索${label}`);
                popover.append(search);
            }
            const options = node('div', 'filter-select-options');
            options.id = `${select.id}Options`;
            options.setAttribute('role', 'listbox');
            options.setAttribute('aria-label', label);
            const items = Array.from(select.options).map(option => {
                const item = button('filter-select-option', !option.value && searchable ? '不限部门' : option.textContent);
                item.setAttribute('role', 'option');
                item.setAttribute('aria-label', item.textContent);
                item.dataset.value = option.value;
                item.tabIndex = -1;
                item.addEventListener('click', () => {
                    select.value = option.value;
                    close(true);
                    select.dispatchEvent(new Event('change', { bubbles: true }));
                });
                options.append(item);
                return item;
            });
            const empty = node('p', 'filter-select-empty', '未找到匹配部门');
            empty.hidden = true;
            popover.append(options, empty);
            select.before(control);
            control.append(select, trigger, popover);
            select.hidden = true;
            const originalLabel = panel.querySelector(`label[for="${select.id}"]`);
            if (originalLabel) originalLabel.htmlFor = trigger.id;

            function sync() {
                value.textContent = select.selectedOptions[0]?.textContent || label;
                // 每页条数是显示偏好，清除筛选时保留，始终使用普通样式。
                trigger.classList.toggle('is-filtered', select.id !== 'proposalPageSize' && Boolean(select.value));
                trigger.setAttribute('aria-label', `${label}：${value.textContent}`);
                trigger.title = `${label}：${value.textContent}`;
                items.forEach(item => item.setAttribute('aria-selected', String(item.dataset.value === select.value)));
            }
            function searchOptions() {
                const query = search?.value.trim().toLocaleLowerCase() || '';
                items.forEach(item => item.hidden = Boolean(query) && !item.textContent.toLocaleLowerCase().includes(query));
                empty.hidden = items.some(item => !item.hidden);
            }
            search?.addEventListener('input', searchOptions);
            popover.addEventListener('keydown', event => {
                const visible = items.filter(item => !item.hidden);
                if (!visible.length) return;
                const current = visible.indexOf(document.activeElement);
                let next;
                if (event.key === 'ArrowDown') next = (current + 1) % visible.length;
                if (event.key === 'ArrowUp') next = current <= 0 ? visible.length - 1 : current - 1;
                if (event.target !== search && event.key === 'Home') next = 0;
                if (event.target !== search && event.key === 'End') next = visible.length - 1;
                if (event.target === search && event.key === 'Enter') {
                    event.preventDefault();
                    visible[0].click();
                }
                if (next !== undefined) {
                    event.preventDefault();
                    visible[next].focus();
                }
            });
            connect(trigger, popover, () => {
                if (search) search.value = '';
                searchOptions();
                sync();
            }, () => (search || items.find(item => item.dataset.value === select.value) || items[0]).focus({ preventScroll: true }));
            synchronizers.push(sync);
        });

        const scoreTrigger = document.getElementById('scoreFilterBtn');
        const scorePopover = document.getElementById('scoreFilterPopover');
        connect(scoreTrigger, scorePopover, null, () => scorePopover.querySelector('input').focus({ preventScroll: true }));
        scorePopover.querySelector('[data-score-clear]').addEventListener('click', () => {
            scorePopover.querySelectorAll('input').forEach(input => input.checked = false);
            window.updateScoreFilterBtnText();
            window.filterInnovations();
        });

        const dateTrigger = document.getElementById('dateRangeFilterBtn');
        const datePopover = document.getElementById('dateRangePopover');
        const startField = document.getElementById('startDateFilter');
        const endField = document.getElementById('endDateFilter');
        const startInput = document.getElementById('filterRangeStart');
        const endInput = document.getElementById('filterRangeEnd');
        const calendar = document.getElementById('filterCalendarDays');
        const monthLabel = document.getElementById('filterCalendarMonth');
        const hint = document.getElementById('filterDateHint');
        const apply = datePopover.querySelector('[data-date-apply]');
        const iso = date => `${String(date.getFullYear()).padStart(4, '0')}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
        const fromIso = value => new Date(`${value}T00:00:00`);
        let viewMonth = new Date();
        let choosingEnd = false;
        function syncDate() {
            const start = startField.value.replaceAll('-', '/');
            const end = endField.value.replaceAll('-', '/');
            const text = start && end ? `${start} – ${end}` : start ? `${start} 起` : end ? `截至 ${end}` : '不限日期';
            dateTrigger.querySelector('.filter-value').textContent = text;
            dateTrigger.classList.toggle('is-filtered', Boolean(start || end));
            dateTrigger.setAttribute('aria-label', `发起日期：${text}`);
            dateTrigger.title = text;
        }
        function renderCalendar(focusDate) {
            const start = startInput.value;
            const end = endInput.value;
            const invalid = Boolean(start && end && start > end);
            apply.disabled = invalid;
            hint.classList.toggle('is-error', invalid);
            hint.textContent = invalid ? '结束日期不能早于开始日期' : choosingEnd ? '请选择结束日期，也可直接应用开始日期' : '可点选日期，也可直接输入起止日期';
            monthLabel.textContent = `${viewMonth.getFullYear()} 年 ${viewMonth.getMonth() + 1} 月`;
            const first = new Date(viewMonth.getFullYear(), viewMonth.getMonth(), 1);
            const beginning = new Date(first);
            beginning.setDate(1 - (first.getDay() + 6) % 7);
            const today = iso(new Date());
            const preferred = focusDate || end || start || today;
            calendar.replaceChildren();
            const buttons = [];
            for (let offset = 0; offset < 42; offset++) {
                const date = new Date(beginning);
                date.setDate(date.getDate() + offset);
                const value = iso(date);
                const day = button('filter-calendar-day', String(date.getDate()));
                day.dataset.date = value;
                day.tabIndex = -1;
                day.setAttribute('aria-label', value);
                day.setAttribute('aria-pressed', String(value === start || value === end));
                day.classList.toggle('is-outside', date.getMonth() !== viewMonth.getMonth());
                day.classList.toggle('is-today', value === today);
                if (value === today) day.setAttribute('aria-current', 'date');
                day.classList.toggle('is-endpoint', value === start || value === end);
                day.classList.toggle('is-in-range', !invalid && start && end && value > start && value < end);
                buttons.push(day);
                calendar.append(day);
            }
            const active = buttons.find(day => day.dataset.date === preferred) || buttons.find(day => !day.classList.contains('is-outside'));
            active.tabIndex = 0;
            if (focusDate) active.focus({ preventScroll: true });
        }
        connect(dateTrigger, datePopover, () => {
            startInput.value = startField.value;
            endInput.value = endField.value;
            viewMonth = startField.value || endField.value ? fromIso(startField.value || endField.value) : new Date();
            choosingEnd = Boolean(startInput.value && !endInput.value);
            renderCalendar();
        }, () => startInput.focus({ preventScroll: true }));
        [startInput, endInput].forEach(input => input.addEventListener('input', () => {
            if (input.value) viewMonth = fromIso(input.value);
            choosingEnd = Boolean(startInput.value && !endInput.value);
            renderCalendar();
        }));
        calendar.addEventListener('click', event => {
            const day = event.target.closest('[data-date]');
            if (!day) return;
            const value = day.dataset.date;
            if (!choosingEnd) {
                startInput.value = value;
                endInput.value = '';
                choosingEnd = true;
            } else {
                const start = startInput.value;
                startInput.value = value < start ? value : start;
                endInput.value = value < start ? start : value;
                choosingEnd = false;
            }
            renderCalendar(value);
        });
        calendar.addEventListener('keydown', event => {
            const value = event.target.dataset.date;
            if (!value) return;
            const date = fromIso(value);
            const changes = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
            if (event.key in changes) date.setDate(date.getDate() + changes[event.key]);
            else if (event.key === 'Home') date.setDate(date.getDate() - (date.getDay() + 6) % 7);
            else if (event.key === 'End') date.setDate(date.getDate() + 6 - (date.getDay() + 6) % 7);
            else if (event.key === 'PageUp' || event.key === 'PageDown') date.setMonth(date.getMonth() + (event.key === 'PageUp' ? -1 : 1), 1);
            else return;
            event.preventDefault();
            viewMonth = date;
            renderCalendar(iso(date));
        });
        datePopover.querySelector('[data-calendar-prev]').addEventListener('click', () => {
            viewMonth = new Date(viewMonth.getFullYear(), viewMonth.getMonth() - 1, 1);
            renderCalendar();
        });
        datePopover.querySelector('[data-calendar-next]').addEventListener('click', () => {
            viewMonth = new Date(viewMonth.getFullYear(), viewMonth.getMonth() + 1, 1);
            renderCalendar();
        });
        datePopover.querySelectorAll('[data-date-preset]').forEach(preset => preset.addEventListener('click', () => {
            const end = new Date();
            const start = new Date(end);
            if (preset.dataset.datePreset === 'month') start.setDate(1);
            else start.setDate(start.getDate() - Number(preset.dataset.datePreset) + 1);
            startInput.value = iso(start);
            endInput.value = iso(end);
            viewMonth = start;
            choosingEnd = false;
            renderCalendar();
        }));
        datePopover.querySelector('[data-date-clear]').addEventListener('click', () => {
            startInput.value = '';
            endInput.value = '';
            choosingEnd = false;
            renderCalendar();
        });
        apply.addEventListener('click', () => {
            if (startInput.value && endInput.value && startInput.value > endInput.value) return;
            startField.value = startInput.value;
            endField.value = endInput.value;
            close(true);
            window.filterInnovations();
        });
        synchronizers.push(syncDate);
        window.InnovationFilters = { close, sync: () => synchronizers.forEach(sync => sync()) };
        window.InnovationFilters.sync();
    });
})();
