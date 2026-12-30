(() => {
  function locatePassage() {
    if (!/^#passage-\d+$/.test(location.hash)) return;
    const target = document.getElementById(location.hash.slice(1));
    if (!target) return;
    const details = target.closest('details');
    if (details) details.open = true;
    requestAnimationFrame(() => target.scrollIntoView({ block: 'start' }));
  }
  addEventListener('hashchange', locatePassage);

  // An attachment may be the only answer. Empty link fields can still contain a span.
  function hasAnswer(cell) {
    return Boolean(cell.textContent.trim() || cell.querySelector('img'));
  }

  function setupScrolling(sheet, table) {
    const viewport = table.parentElement;
    const controls = sheet.querySelector('.sheet-scroll-buttons');
    const [left, right] = controls.children;
    function update() {
      const end = viewport.scrollWidth - viewport.clientWidth;
      controls.hidden = end <= 1;
      left.disabled = viewport.scrollLeft <= 1;
      right.disabled = viewport.scrollLeft >= end - 1;
    }
    // Bring the first cut-off column fully into view beside the frozen record number.
    function move(forward) {
      const [number, ...fields] = table.tHead.rows[0].cells;
      const start = number.getBoundingClientRect().right;
      const end = viewport.getBoundingClientRect().left + viewport.clientLeft + viewport.clientWidth;
      for (const field of forward ? fields : fields.reverse()) {
        if (field.hidden) continue;
        const rect = field.getBoundingClientRect();
        if (forward ? rect.right > end + 1 : rect.left < start - 1) {
          const offset = forward ? rect.left - start : end - rect.right;
          const step = offset > 1 ? offset : end - start;
          viewport.scrollBy(forward ? step : -step, 0);
          break;
        }
      }
    }
    left.addEventListener('click', () => move(false));
    right.addEventListener('click', () => move(true));
    viewport.addEventListener('scroll', update, { passive: true });
    const observer = new ResizeObserver(update);
    observer.observe(table);
    observer.observe(viewport);
  }

  function setupSheet(sheet, openRecord) {
    const table = sheet.querySelector('table');
    const rows = Array.from(table.tBodies[0].rows);
    if (!rows.length) return;
    const fields = Array.from(table.tHead.rows[0].cells).slice(1);
    const empty = fields.filter(field => !rows.some(row => hasAnswer(row.cells[field.cellIndex])));
    if (empty.length && empty.length < fields.length) {
      const label = sheet.querySelector('.sheet-heading label');
      const checkbox = label.querySelector('input');
      label.querySelector('span').textContent = empty.length;
      label.hidden = false;
      function updateColumns() {
        for (const field of empty) {
          field.hidden = !checkbox.checked;
          for (const row of rows) row.cells[field.cellIndex].hidden = field.hidden;
        }
      }
      checkbox.addEventListener('change', updateColumns);
      updateColumns();
    }

    setupScrolling(sheet, table);
    sheet.classList.add('has-details');
    table.tBodies[0].addEventListener('click', event => {
      if (event.target.closest('a') || (!event.target.closest('button') && !window.getSelection().isCollapsed)) return;
      const row = event.target.closest('tr');
      if (row) openRecord(row);
    });
  }

  function setupDetails(dialog) {
    const list = dialog.querySelector('dl');
    const previous = dialog.querySelector('.record-prev');
    const next = dialog.querySelector('.record-next');
    const label = dialog.querySelector('label');
    const showEmpty = label.querySelector('input');
    let current;

    function display(row) {
      current = row;
      const table = row.closest('table');
      const fields = table.tHead.rows[0].cells;
      dialog.querySelector('.record-sheet-name').textContent = table.closest('.record-sheet').querySelector('h2').textContent;
      dialog.querySelector('h2 span').textContent = row.sectionRowIndex + 1;
      dialog.querySelector('h2 small').textContent = '/ ' + table.tBodies[0].rows.length;
      previous.disabled = !row.previousElementSibling;
      next.disabled = !row.nextElementSibling;

      const cells = Array.from(row.cells).slice(1);
      const empty = new Set(cells.filter(cell => !hasAnswer(cell)));
      const emptyCount = empty.size;
      label.hidden = !emptyCount || emptyCount === cells.length;
      label.querySelector('span').textContent = emptyCount;
      list.replaceChildren();
      for (const cell of cells) {
        const filled = !empty.has(cell);
        if (!filled && !label.hidden && !showEmpty.checked) continue;
        const question = document.createElement('dt');
        question.textContent = fields[cell.cellIndex].textContent;
        const answer = document.createElement('dd');
        if (filled) {
          // Reuse the archived, escaped content including authorized image and link URLs.
          for (const child of cell.childNodes) answer.append(child.cloneNode(true));
        } else {
          answer.textContent = '未填写';
          answer.className = 'record-empty';
        }
        list.append(question, answer);
      }
      list.scrollTop = 0;
    }

    dialog.querySelector('.close-button').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => list.replaceChildren());
    previous.addEventListener('click', () => display(current.previousElementSibling));
    next.addEventListener('click', () => display(current.nextElementSibling));
    showEmpty.addEventListener('change', () => display(current));
    document.querySelector('.record-hint').hidden = false;
    for (const sheet of document.querySelectorAll('.record-sheet')) {
      setupSheet(sheet, row => {
        display(row);
        dialog.showModal();
      });
    }
  }

  const dialog = document.querySelector('.record-dialog');
  if (dialog && dialog.showModal) setupDetails(dialog);
  locatePassage();
})();
