(() => {
    'use strict';

    const year = document.getElementById('year');
    const month = document.getElementById('month');
    const status = document.getElementById('status');
    const notice = document.getElementById('notice');
    const refresh = document.getElementById('refresh');
    const combined = document.getElementById('combined');
    const panels = Array.from(document.querySelectorAll('.panel'));
    const percent = value => Number.isFinite(value) ? (value * 100).toFixed(1) + '%' : '—';
    const font = 'Arial, "Microsoft YaHei", "PingFang SC", sans-serif';
    const ink = '#162542';
    const muted = '#586b86';
    const progressColor = '#dd8026';
    let report;
    let request;

    function setFont(ctx, size, weight = 400) {
        ctx.font = `${weight} ${size}px ${font}`;
    }

    function text(ctx, value, x, y, size, color, align = 'left', weight = 400) {
        setFont(ctx, size, weight);
        ctx.fillStyle = color;
        ctx.textAlign = align;
        ctx.textBaseline = 'middle';
        ctx.fillText(value, x, y);
    }

    function dashedLine(ctx, start, end, y) {
        ctx.save();
        ctx.strokeStyle = progressColor;
        ctx.lineWidth = 1.8;
        ctx.setLineDash([6, 5]);
        ctx.beginPath();
        ctx.moveTo(start, y);
        ctx.lineTo(end, y);
        ctx.stroke();
        ctx.restore();
    }

    function capsule(ctx, x, y, width, height, colors, ghost = false) {
        const left = x - width / 2;
        ctx.save();
        const shape = new Path2D();
        shape.roundRect(left, y, width, height, Math.min(width, height) / 2);
        if (ghost) {
            ctx.fillStyle = colors.highlight;
            ctx.globalAlpha = 0.16;
            ctx.fill(shape);
            ctx.strokeStyle = colors.accent;
            ctx.lineWidth = 1;
            ctx.stroke(shape);
        } else {
            const fill = ctx.createLinearGradient(left, y, left + width, y + height);
            fill.addColorStop(0, colors.highlight);
            fill.addColorStop(1, colors.accent);
            ctx.fillStyle = fill;
            ctx.fill(shape);
        }
        ctx.restore();
        return shape;
    }

    function panelColors(panel) {
        const style = getComputedStyle(panel);
        return {
            accent: style.getPropertyValue('--accent').trim(),
            highlight: style.getPropertyValue('--highlight').trim()
        };
    }

    // 目标始终位于 100% 刻度，超额达成时向上扩展纵轴。页面和透明 PNG 共用此绘图逻辑。
    function drawColumns(ctx, width, height, chart, colors) {
        const compact = width < 420;
        const values = chart.rows.map(row => row.rate).filter(Number.isFinite);
        const peak = Math.max(1, chart.progress, ...values);
        const extent = Math.max(peak, -Math.min(...values));
        const step = [0.2, 0.25, 0.5, 1].find(n => n * 6 >= extent) || Math.ceil(extent / 6);
        const high = Math.ceil(peak / step);
        const low = Math.floor(Math.min(0, ...values) / step);
        const top = compact ? 20 : 26;
        const bottom = height - (compact ? 52 : 62) - (low < 0 ? 20 : 0);
        const left = compact ? 36 : 48;
        const right = width - (compact ? 1 : 6);
        const slot = (right - left) / chart.rows.length;
        const barWidth = Math.min(68, slot * 0.6);
        const yFor = rate => bottom - (rate / step - low) * (bottom - top) / (high - low);
        const zero = yFor(0);
        const target = yFor(1);

        const columns = chart.rows.map(({name, leader, rate}, index) => {
            const x = left + (index + 0.5) * slot;
            const y = yFor(rate ?? 0);
            const value = percent(rate);
            const size = compact ? 13 : 17;
            setFont(ctx, size, 700);
            const valueSize = Math.min(size, size * (slot - 4) / ctx.measureText(value).width);
            const valueY = y + (rate < 0 ? 1 : -1) * (valueSize / 2 + 7);
            return {x, y, rate, value, valueSize, valueY, name, leader};
        });

        // 只在刻度线和时间进度线上为数字留空，保持目标虚影连续、背景透明。
        const lineMask = new Path2D();
        lineMask.rect(0, 0, width, height);
        for (const {x, value, valueSize, valueY} of columns) {
            setFont(ctx, valueSize, 700);
            const labelWidth = Math.min(slot - 2, ctx.measureText(value).width + 8);
            lineMask.rect(x - labelWidth / 2, valueY - valueSize / 2 - 3, labelWidth, valueSize + 6);
        }
        ctx.save();
        ctx.clip(lineMask, 'evenodd');
        for (let tick = low; tick <= high; tick++) {
            const y = yFor(tick * step);
            ctx.fillStyle = tick === 0 ? '#bdcbe0' : 'rgba(117,143,181,.2)';
            ctx.fillRect(left, Math.round(y), right - left, 1);
            text(ctx, Math.round(tick * step * 100) + '%', left - (compact ? 6 : 11), y,
                compact ? 10 : 12, muted, 'right');
        }
        ctx.restore();

        for (const {x, y, rate} of columns) {
            if (!Number.isFinite(rate)) continue;
            const track = capsule(ctx, x, target, barWidth, zero - target, colors, true);
            if (rate === 0) continue;
            ctx.save();
            // 极低达成率时，实色部分也应贴合胶囊的圆底。
            if (rate > 0 && zero - y < barWidth) ctx.clip(track);
            capsule(ctx, x, Math.min(zero, y), barWidth, Math.abs(zero - y), colors);
            ctx.restore();
        }
        ctx.save();
        ctx.clip(lineMask, 'evenodd');
        dashedLine(ctx, left, right, yFor(chart.progress));
        ctx.restore();

        for (const {x, value, valueY, valueSize, name, leader} of columns) {
            text(ctx, value, x, valueY, valueSize, ink, 'center', 700);
            text(ctx, name, x, height - (compact ? 33 : 39), compact ? 13 : 15, ink, 'center', 600);
            text(ctx, leader, x, height - (compact ? 13 : 15), compact ? 11 : 13, muted, 'center');
        }
    }

    function chartFor(panel) {
        return panel.id === 'monthly' ? report?.monthly[month.value] : report?.annual;
    }

    function targetWarning() {
        return report?.targetMonths < 12 ? `本财年仅有 ${report.targetMonths} 个月的目标数据` : '';
    }

    function drawPanel(panel) {
        const canvas = panel.querySelector('canvas');
        const chart = chartFor(panel);
        if (canvas.hidden || !chart) return;
        const width = canvas.clientWidth;
        if (!width) return;
        const height = Math.max(288, Math.min(422, Math.round(width * 0.66)));
        const ratio = Math.max(window.devicePixelRatio || 1, 2);
        canvas.width = Math.round(width * ratio);
        canvas.height = height * ratio;
        canvas.style.height = height + 'px';
        const ctx = canvas.getContext('2d');
        ctx.scale(ratio, ratio);
        drawColumns(ctx, width, height, chart, panelColors(panel));
    }

    function exportImage(type) {
        const selected = panels.filter(panel => type === 'both' || panel.id === type);
        // 单图为竖版，合并后正好是 16:9，导出尺寸不依赖屏幕宽度。
        const width = 640;
        const height = 720;
        const padding = 30;
        const innerWidth = width - padding * 2;
        const scale = 3;
        const output = document.createElement('canvas');
        output.width = width * selected.length * scale;
        output.height = height * scale;
        const ctx = output.getContext('2d');
        ctx.scale(scale, scale);
        const warning = type === 'monthly' ? '' : targetWarning();
        const plotTop = warning ? 134 : 106;
        selected.forEach((panel, index) => {
            const chart = chartFor(panel);
            const colors = panelColors(panel);
            ctx.save();
            ctx.translate(index * width + padding, 0);
            text(ctx, panel.querySelector('.period').textContent + '销售目标达成率',
                0, 41, 26, ink, 'left', 700);
            text(ctx, '销售数据截至 ' + chart.asOf, 0, 80, 15, muted);
            capsule(ctx, 215, 71, 10, 18, colors);
            text(ctx, '实际达成率', 228, 80, 15, muted);
            capsule(ctx, 330, 71, 10, 18, colors, true);
            text(ctx, '目标 100%', 343, 80, 15, muted);
            const progress = '时间进度 ' + percent(chart.progress);
            text(ctx, progress, innerWidth, 80, 15, '#995015', 'right', 600);
            const lineEnd = innerWidth - ctx.measureText(progress).width - 8;
            dashedLine(ctx, lineEnd - 28, lineEnd, 80);
            if (panel.id === 'annual' && warning) {
                text(ctx, warning, 0, 109, 15, '#995015', 'left', 600);
            }
            ctx.translate(0, plotTop);
            drawColumns(ctx, innerWidth, height - plotTop - padding, chart, colors);
            ctx.restore();
        });
        const filename = type === 'annual' ? report.fiscalYear + '财年达成率'
            : month.value + (type === 'both' ? '_月度与年度达成率' : '_月度达成率');
        output.toBlob(blob => {
            if (!blob) {
                notice.textContent = '图片导出失败，请重试。';
                notice.hidden = false;
                return;
            }
            const link = document.createElement('a');
            link.download = filename + '.png';
            link.href = URL.createObjectURL(blob);
            link.click();
            setTimeout(() => URL.revokeObjectURL(link.href), 10000);
        }, 'image/png');
    }

    function render(message) {
        notice.textContent = targetWarning();
        notice.hidden = !notice.textContent;
        panels.forEach(panel => {
            const chart = chartFor(panel);
            const monthly = panel.id === 'monthly';
            const period = monthly ? year.value + '年' + Number(month.value.slice(5)) + '月'
                : report?.fiscalYear + ' 财年';
            const ready = chart?.rows.some(row => Number.isFinite(row.rate));
            panel.querySelector('.period').textContent = report ? period : '';
            panel.querySelector('.progress b').textContent = percent(chart?.progress);
            const empty = panel.querySelector('.empty');
            empty.hidden = !!ready;
            empty.textContent = message || (chart?.asOf ? '暂无有效目标' : '该期间暂无销售数据');
            panel.querySelector('button').disabled = !ready;
            const canvas = panel.querySelector('canvas');
            canvas.hidden = !ready;
            if (ready) {
                canvas.setAttribute('aria-label', [period, '目标 100%', '时间进度 ' + percent(chart.progress),
                    ...chart.rows.map(row => row.name + row.leader + ' ' + percent(row.rate))].join('，'));
                drawPanel(panel);
            }
        });
        combined.disabled = panels.some(panel => panel.querySelector('button').disabled);
        status.textContent = message || (report?.annual.asOf
            ? '财年销售数据截至 ' + report.annual.asOf : '本财年暂无销售数据');
    }

    let months = [];
    function updateMonths(preferred) {
        const options = months.filter(value => value.startsWith(year.value + '-'));
        month.replaceChildren(...options.map(value => new Option(Number(value.slice(5)) + '月', value)));
        month.value = options.find(value => value.slice(5) === preferred) || options[0];
    }

    async function load(force = false) {
        request?.abort();
        const value = month.value;
        if (!force && report?.monthly[value]) {
            refresh.disabled = false;
            render();
            return;
        }
        const controller = new AbortController();
        request = controller;
        report = null;
        refresh.disabled = true;
        render('正在查询销售额和目标…');
        try {
            const api = new URL(document.querySelector('main').dataset.api, location.href);
            if (value) api.searchParams.set('month', value);
            const response = await fetch(api, {signal: controller.signal, cache: 'no-store'});
            const result = await response.json();
            if (controller.signal.aborted) return;
            if (!response.ok || !result.success) throw new Error('数据请求失败');
            if (!result.data) {
                render('暂无目标数据，请选择其他月份或刷新。');
                return;
            }
            report = result.data;
            months = report.months;
            const current = value || months[0];
            const years = [...new Set(months.map(date => date.slice(0, 4)))];
            year.replaceChildren(...years.map(y => new Option(y + '年', y)));
            year.value = current.slice(0, 4);
            updateMonths(current.slice(5));
            year.disabled = month.disabled = false;
            render();
        } catch (error) {
            if (controller.signal.aborted) return;
            report = null;
            render('查询失败，请点击刷新重试。');
        } finally {
            if (!controller.signal.aborted) refresh.disabled = false;
        }
    }

    const resize = new ResizeObserver(entries => entries.forEach(({target}) => drawPanel(target)));
    panels.forEach(panel => resize.observe(panel));
    year.addEventListener('change', () => {
        updateMonths(month.value.slice(5));
        load();
    });
    month.addEventListener('change', () => load());
    refresh.addEventListener('click', () => load(true));
    document.querySelectorAll('[data-export]').forEach(button => {
        button.addEventListener('click', () => exportImage(button.dataset.export));
    });
    load();
})();
