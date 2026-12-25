(() => {
  const el = id => document.getElementById(id);
  const clone = value => JSON.parse(JSON.stringify(value));
  const send = (type, data = {}) => window.parent.postMessage({isStreamlitMessage: true, type, ...data}, '*');
  const canvasHost = new URLSearchParams(window.location.search).get('host') === 'canvas';
  const inNode = canvasHost && new URLSearchParams(window.location.search).get('view') === 'node';
  if (inNode) document.body.classList.add('node-view');
  const sendCanvas = (type, data = {}) => window.parent.postMessage({type: 'xiaoha-layer:' + type, ...data}, window.location.origin);
  let lastFrameHeight = 0;
  const frameHeight = () => {
    if (canvasHost) return;
    const height = Math.ceil(document.body.getBoundingClientRect().height);
    if (height !== lastFrameHeight) { lastFrameHeight = height; send('streamlit:setFrameHeight', {height}); }
  };
  const status = (text, error = false) => {
    el('status').textContent = text; el('status').classList.toggle('error', error);
    if (inNode && error) sendCanvas('notice', {signature, message: text});
  };
  let signature = '', documentState, original, assets = new Map(), nodes = new Map();
  let selected = null, history = [], cursor = 0, pendingToken = '', loaded = false, disabled = false;
  let stage, layer, art, transformer, background, loadSequence = 0, revision = 0;
  let stretch = false;

  function selectedItem() { return documentState?.layers.find(item => item.id === selected); }
  function expand(id, show) {
    const button = el(id);
    el(button.getAttribute('aria-controls')).hidden = !show;
    button.setAttribute('aria-expanded', String(show));
  }
  function positionActions() {
    const panel = el('actions'), host = el('stage'), node = nodes.get(selected);
    if (!node || panel.hidden) return;
    const rect = node.getClientRect();
    const x = rect.x - host.scrollLeft, y = rect.y - host.scrollTop;
    panel.classList.remove('beside');
    const gap = 14, inset = 9;
    const above = y - panel.offsetHeight - gap, below = y + rect.height + gap;
    const right = host.clientWidth - x - rect.width;
    let left = x + (rect.width - panel.offsetWidth) / 2;
    let top = above;
    if (above < inset) {
      if (below + panel.offsetHeight + inset <= host.clientHeight) top = below;
      else {
        // Tall layers still need all four resize handles exposed.
        panel.classList.add('beside');
        const need = panel.offsetWidth + gap + inset;
        if (Math.max(x, right) >= need) {
          const artLeft = layer.x() - host.scrollLeft, artRight = artLeft + documentState.width * layer.scaleX();
          if (host.clientWidth - Math.max(artRight, x + rect.width) >= need) left = Math.max(artRight, x + rect.width) + gap;
          else if (Math.min(artLeft, x) >= need) left = Math.min(artLeft, x) - gap - panel.offsetWidth;
          else left = right >= x ? x + rect.width + gap : x - gap - panel.offsetWidth;
          top = y + (rect.height - panel.offsetHeight) / 2;
        } else {
          panel.classList.remove('beside');
          top = y + gap;
        }
      }
    }
    panel.style.left = Math.max(inset, Math.min(host.clientWidth - panel.offsetWidth - inset, left)) + 'px';
    panel.style.top = Math.max(inset, Math.min(host.clientHeight - panel.offsetHeight - inset, top)) + 'px';
  }
  function updateProperties() {
    const item = selectedItem();
    if (inNode) {
      sendCanvas('selection', {signature, selected, canUndo: cursor > 0, canRedo: cursor < history.length - 1});
    }
    el('actions').hidden = !item || !loaded || !el('layer-list').hidden;
    el('visibility').textContent = item?.visible ? '隐藏' : '显示';
    el('lock').textContent = item?.locked ? '解锁' : '锁定';
    for (const id of ['visibility', 'lock', 'export-one', 'dimensions']) el(id).disabled = !item || disabled;
    el('browse').disabled = !loaded || disabled;
    el('selection').textContent = item ? assets.get(item.id).name + (item.locked ? '（已锁定）' : '') : '请选择图层';
    el('selection').title = item ? assets.get(item.id).name : '';
    for (const field of ['x', 'y', 'width', 'height']) {
      el(field).disabled = !item || item.locked || disabled || !loaded;
      el(field).value = item ? Math.round(item[field] * 100) / 100 : '';
    }
    const index = documentState?.layers.findIndex(entry => entry.id === selected) ?? -1;
    for (const id of ['up', 'front']) el(id).disabled = !loaded || disabled || !item || item.locked || index === documentState.layers.length - 1;
    for (const id of ['down', 'back']) el(id).disabled = !loaded || disabled || !item || item.locked || index <= 0;
    el('undo').disabled = !loaded || disabled || cursor <= 0;
    el('redo').disabled = !loaded || disabled || cursor >= history.length - 1;
    el('reset').disabled = !loaded || disabled;
    if (!inNode) positionActions();
  }
  function select(id) {
    if (selected !== id) expand('dimensions', false);
    selected = id;
    const item = selectedItem(), node = nodes.get(id);
    transformer.nodes(item && item.visible && !item.locked && !disabled && node ? [node] : []);
    document.querySelectorAll('.layer-row').forEach(row => row.classList.toggle('selected', row.dataset.id === id));
    updateProperties();
  }
  function toggleField(item, field) {
    if (!item || disabled) return;
    item[field] = !item[field];
    select(item.id); apply(); commit();
  }
  el('visibility').onclick = () => toggleField(selectedItem(), 'visible');
  el('lock').onclick = () => toggleField(selectedItem(), 'locked');
  el('dimensions').onclick = () => { expand('dimensions', el('properties').hidden); positionActions(); };
  el('browse').onclick = () => { expand('browse', el('layer-list').hidden); updateProperties(); };
  document.addEventListener('pointerdown', event => {
    if (!el('layer-list').hidden && !event.target.closest('#layer-list, #browse')) {
      expand('browse', false); updateProperties();
    }
  });
  el('stage').addEventListener('scroll', positionActions);
  function renderList() {
    el('layers').replaceChildren();
    for (const item of [...documentState.layers].reverse()) {
      const asset = assets.get(item.id), row = document.createElement('div');
      row.className = 'layer-row' + (!item.visible ? ' hidden' : '');
      row.dataset.id = item.id; row.setAttribute('role', 'listitem');
      const choose = document.createElement('button');
      choose.className = 'layer-select'; choose.setAttribute('aria-label', '选择图层：' + asset.name);
      const image = document.createElement('img'); image.src = asset.image; image.alt = '';
      const name = document.createElement('span'); name.textContent = asset.name; choose.title = asset.name;
      choose.append(image, name); choose.onclick = () => { expand('browse', false); select(item.id); }; row.append(choose);
      for (const field of ['visible', 'locked']) {
        const button = document.createElement('button'); button.className = 'icon'; button.disabled = disabled;
        button.textContent = field === 'visible' ? (item.visible ? '显' : '隐') : (item.locked ? '锁' : '移');
        button.title = (field === 'visible' ? (item.visible ? '隐藏' : '显示') : (item.locked ? '解锁' : '锁定')) + '图层：' + asset.name;
        button.setAttribute('aria-label', button.title);
        button.onclick = () => toggleField(item, field);
        row.append(button);
      }
      el('layers').append(row);
    }
  }
  function apply() {
    const scroll = el('layers').scrollTop;
    for (const [index, item] of documentState.layers.entries()) {
      const node = nodes.get(item.id);
      node.setAttrs({x: item.x, y: item.y, width: item.width, height: item.height,
        scaleX: 1, scaleY: 1, visible: item.visible, draggable: !item.locked && !disabled});
      node.zIndex(index);
    }
    if (!inNode) { renderList(); el('layers').scrollTop = scroll; }
    select(selected); layer.batchDraw();
  }
  function publish() {
    if (canvasHost) {
      sendCanvas('change', {signature, document: clone(documentState)});
      status('有未保存的修改 · 点击“保存到画布”应用');
      return;
    }
    pendingToken = Date.now().toString(36) + '-' + (++revision);
    status('正在保存…');
    send('streamlit:setComponentValue', {value: {signature, token: pendingToken, document: clone(documentState)}, dataType: 'json'});
  }
  function downloadElement(filename, url) {
    const link = document.createElement('a');
    link.download = filename.replace(/[\\/:*?"<>|]/g, '_') + '.png';
    link.href = url; document.body.append(link); link.click(); link.remove();
  }
  el('export-one').onclick = () => {
    const item = selectedItem();
    if (!item || disabled || !loaded) return;
    if (!canvasHost) {
      // Streamlit sends reduced previews. Request only the selected original at its edited size.
      pendingToken = Date.now().toString(36) + '-' + (++revision);
      send('streamlit:setComponentValue', {value: {signature, token: pendingToken, exportId: item.id, document: clone(documentState)}, dataType: 'json'});
      status('正在导出元素…');
      return;
    }
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(item.width); canvas.height = Math.round(item.height);
    const name = assets.get(item.id).name;
    try {
      const ctx = canvas.getContext('2d');
      ctx.imageSmoothingQuality = 'high';
      ctx.drawImage(nodes.get(item.id).image(), 0, 0, canvas.width, canvas.height);
      canvas.toBlob(blob => {
        if (!blob) { status('元素导出失败，请重试', true); return; }
        const url = URL.createObjectURL(blob);
        downloadElement(name, url);
        setTimeout(() => URL.revokeObjectURL(url), 30000);
      }, 'image/png');
    } catch { status('元素导出失败，请重试', true); }
  };
  function commit() {
    if (JSON.stringify(documentState) === JSON.stringify(history[cursor])) return;
    history = history.slice(0, cursor + 1); history.push(clone(documentState));
    if (history.length > 60) history.shift();
    cursor = history.length - 1; updateProperties(); publish();
  }
  function travel(delta) {
    const next = cursor + delta;
    if (disabled || next < 0 || next >= history.length) return;
    cursor = next; documentState = clone(history[cursor]); apply(); publish();
  }
  function validGeometry(item) {
    return ['x', 'y', 'width', 'height'].every(field => Number.isFinite(item[field])) &&
      Math.abs(item.x) <= 32000 && Math.abs(item.y) <= 32000 &&
      item.width >= 1 && item.height >= 1 && item.width <= 16000 && item.height <= 16000 && item.width * item.height <= 36000000;
  }
  function finishTransform(item, node) {
    const next = {...item, x: node.x(), y: node.y(), width: node.width() * node.scaleX(), height: node.height() * node.scaleY()};
    if (!validGeometry(next)) { apply(); status('图层尺寸或位置超出允许范围，已恢复。', true); return; }
    Object.assign(item, next); apply(); commit();
  }
  // Match the hit area to visible pixels. Keep this map small and independent of export quality.
  function useOpaqueHitArea(node) {
    const image = node.image(), scale = Math.min(1, 512 / Math.max(image.width, image.height));
    const mask = document.createElement('canvas');
    mask.width = Math.max(1, Math.round(image.width * scale));
    mask.height = Math.max(1, Math.round(image.height * scale));
    const ctx = mask.getContext('2d');
    ctx.drawImage(image, 0, 0, mask.width, mask.height);
    const pixels = ctx.getImageData(0, 0, mask.width, mask.height);
    for (let i = 3; i < pixels.data.length; i += 4) pixels.data[i] = pixels.data[i] > 8 ? 255 : 0;
    ctx.putImageData(pixels, 0, 0);
    ctx.globalCompositeOperation = 'source-in';
    ctx.fillStyle = node.colorKey; ctx.fillRect(0, 0, mask.width, mask.height);
    node.hitFunc(context => {
      context.imageSmoothingEnabled = false;
      context.drawImage(mask, 0, 0, node.width(), node.height());
    });
  }
  function fit() {
    if (!stage || !documentState) return;
    const host = el('stage'), fitting = el('zoom').value === 'fit';
    host.style.overflow = fitting ? 'hidden' : 'auto';
    const fitScale = Math.min((host.clientWidth - 40) / documentState.width, (host.clientHeight - 40) / documentState.height);
    const scale = fitting ? Math.max(.01, fitScale) : Number(el('zoom').value);
    const width = fitting ? host.clientWidth : Math.max(host.clientWidth, Math.ceil(documentState.width * scale + 40));
    const height = fitting ? host.clientHeight : Math.max(host.clientHeight, Math.ceil(documentState.height * scale + 40));
    stage.size({width, height});
    const sx = stretch ? (width - 40) / documentState.width : scale;
    const sy = stretch ? (height - 40) / documentState.height : scale;
    layer.scale({x: sx, y: sy});
    layer.position({x: (width - documentState.width * sx) / 2, y: (height - documentState.height * sy) / 2});
    layer.batchDraw();
    if (!inNode) positionActions();
    frameHeight();
  }
  async function load(args) {
    const sequence = ++loadSequence;
    loaded = false; signature = args.signature; pendingToken = ''; selected = null;
    expand('browse', false); expand('dimensions', false);
    documentState = clone(args.document); original = clone(args.original);
    assets = new Map(args.assets.map(asset => [asset.id, asset]));
    el('layer-count').textContent = args.assets.length;
    history = [clone(documentState)]; cursor = 0; nodes = new Map();
    stage?.destroy();
    stage = new Konva.Stage({container: 'stage', width: 300, height: 500});
    layer = new Konva.Layer(); stage.add(layer);
    const pattern = document.createElement('canvas'); pattern.width = pattern.height = 24;
    const ctx = pattern.getContext('2d'); ctx.fillStyle = '#eef0f5'; ctx.fillRect(0, 0, 24, 24);
    ctx.fillStyle = '#cfd4df'; ctx.fillRect(0, 0, 12, 12); ctx.fillRect(12, 12, 12, 12);
    background = new Konva.Rect({width: documentState.width, height: documentState.height, fillPatternImage: pattern, listening: false}); layer.add(background);
    art = new Konva.Group({clipX: 0, clipY: 0, clipWidth: documentState.width, clipHeight: documentState.height}); layer.add(art);
    transformer = new Konva.Transformer({rotateEnabled: false, flipEnabled: false, keepRatio: true,
      enabledAnchors: ['top-left', 'top-right', 'bottom-left', 'bottom-right'], anchorSize: 10,
      borderStroke: '#9d80ff', anchorStroke: '#8761ed', anchorFill: '#ffffff',
      boundBoxFunc: (before, after) => after.width < 2 || after.height < 2 ? before : after});
    layer.add(transformer);
    stage.on('mousedown touchstart', event => { if (event.target === stage) select(null); });
    updateProperties(); fit(); status('正在加载图层…'); el('layer-loading').hidden = false;
    try {
      const decoded = await Promise.all(args.assets.map(asset => new Promise((resolve, reject) => {
        const image = new Image(); image.onload = () => resolve([asset.id, image]);
        image.onerror = () => reject(new Error('图层图片加载失败，请刷新页面重试。')); image.src = asset.image;
      })));
      if (sequence !== loadSequence) return;
      const images = new Map(decoded);
      for (const item of documentState.layers) {
        const node = new Konva.Image({image: images.get(item.id)}); nodes.set(item.id, node); art.add(node);
        useOpaqueHitArea(node);
        node.on('mousedown touchstart', () => { if (!disabled) select(item.id); });
        node.on('dragstart transformstart', () => el('actions').classList.add('dragging'));
        // Resolve from the current document after undo/redo replaces its object graph.
        node.on('dragend transformend', () => {
          el('actions').classList.remove('dragging');
          finishTransform(documentState.layers.find(entry => entry.id === item.id), node);
        });
        node.on('mouseenter', () => { el('stage').style.cursor = node.draggable() ? 'move' : 'pointer'; });
        node.on('mouseleave', () => { el('stage').style.cursor = 'default'; });
      }
      loaded = true; apply(); fit();
      if (canvasHost) sendCanvas('loaded', {signature});
      status(JSON.stringify(documentState) === JSON.stringify(original)
        ? '点击元素即可编辑，底图默认锁定' : '已恢复保存的图层编辑');
    } catch (error) {
      status(error.message, true);
      if (canvasHost) sendCanvas('error', {signature, message: error.message});
    }
    finally { if (sequence === loadSequence) el('layer-loading').hidden = true; }
  }
  for (const [id, direction] of [['up', 1], ['down', -1], ['front', Infinity], ['back', -Infinity]]) {
    el(id).onclick = () => {
      const item = selectedItem(); if (!item || item.locked || disabled) return;
      const from = documentState.layers.indexOf(item), to = Math.max(0, Math.min(documentState.layers.length - 1, from + direction));
      documentState.layers.splice(from, 1); documentState.layers.splice(to, 0, item); apply(); commit();
    };
  }
  for (const field of ['x', 'y', 'width', 'height']) {
    el(field).onchange = () => {
      const item = selectedItem(); if (!item || item.locked || disabled) return;
      const value = el(field).valueAsNumber, next = {...item, [field]: value};
      if (field === 'width') next.height = item.height * value / item.width;
      if (field === 'height') next.width = item.width * value / item.height;
      if (!validGeometry(next)) { updateProperties(); status('请输入有效的图层位置和尺寸。', true); return; }
      Object.assign(item, next); apply(); commit();
    };
  }
  el('undo').onclick = () => travel(-1); el('redo').onclick = () => travel(1);
  el('reset').onclick = () => { documentState = clone(original); apply(); commit(); };
  el('fit').onclick = () => { el('zoom').value = 'fit'; fit(); };
  el('zoom').onchange = fit;
  window.addEventListener('keydown', event => {
    if (event.key === 'Escape' && loaded) {
      if (!el('layer-list').hidden) { expand('browse', false); updateProperties(); }
      else if (!el('properties').hidden) { expand('dimensions', false); positionActions(); }
      else select(null);
      return;
    }
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(event.target.tagName) || !loaded) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') { event.preventDefault(); travel(event.shiftKey ? 1 : -1); }
    const item = selectedItem(), arrows = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    if (item && !item.locked && !disabled && arrows[event.key]) {
      event.preventDefault(); const [x, y] = arrows[event.key], step = event.shiftKey ? 10 : 1;
      const next = {...item, x: item.x + x * step, y: item.y + y * step};
      if (validGeometry(next)) { Object.assign(item, next); apply(); commit(); }
    }
  });
  if (inNode) {
    const host = el('stage');
    let pan;
    host.addEventListener('wheel', event => {
      event.preventDefault();
      sendCanvas('navigate', {signature, x: event.clientX, y: event.clientY, delta: event.deltaY, dx: 0, dy: 0});
    }, {passive: false});
    host.addEventListener('pointerdown', event => {
      if (event.button !== 1) return;
      event.preventDefault();
      host.setPointerCapture(event.pointerId);
      pan = event;
    }, true);
    host.addEventListener('pointermove', event => {
      if (pan?.pointerId !== event.pointerId) return;
      sendCanvas('navigate', {signature, x: 0, y: 0, delta: 0, dx: event.screenX - pan.screenX, dy: event.screenY - pan.screenY});
      pan = event;
    });
    host.addEventListener('lostpointercapture', () => { pan = null; });
  }
  window.addEventListener('message', event => {
    if (event.source !== window.parent || !event.data) return;
    if (inNode && event.origin === window.location.origin && event.data.type === 'xiaoha-layer:command') {
      const {action, id, value} = event.data;
      if (!loaded || disabled || event.data.signature !== signature) return;
      if (action === 'select' && nodes.has(id)) select(id);
      else if (['visible', 'locked'].includes(action)) toggleField(documentState.layers.find(item => item.id === id), action);
      else if (['x', 'y', 'width', 'height'].includes(action) && Number.isFinite(value) && selected === id) {
        el(action).value = value;
        el(action).onchange();
      } else if (['up', 'down', 'front', 'back', 'export-one', 'undo', 'redo', 'reset'].includes(action)) el(action).click();
      return;
    }
    if (canvasHost ? event.origin !== window.location.origin || event.data.type !== 'xiaoha-layer:render' : event.data.type !== 'streamlit:render') return;
    const args = event.data.args || {}; disabled = Boolean(event.data.disabled);
    if (canvasHost) {
      document.body.classList.add('canvas-host');
      stretch = inNode && Boolean(args.stretch);
      for (const [name, color] of Object.entries(args.theme || {})) document.body.style.setProperty('--' + name, color);
    }
    if (!el('waiting-style')) {
      const style = document.createElement('style'); style.id = 'waiting-style'; style.textContent = args.waiting_css || ''; document.head.appendChild(style);
      el('loading-animation').innerHTML = args.waiting_html || '';
    }
    if (args.signature !== signature) { load(args); return; }
    if (pendingToken && args.saved_token === pendingToken) {
      pendingToken = '';
      if (args.download) downloadElement(args.download.name, args.download.url);
      status('已自动保存');
    }
    if (loaded) apply();
  });
  new ResizeObserver(fit).observe(el('stage'));
  new ResizeObserver(frameHeight).observe(document.body);
  if (canvasHost) sendCanvas('ready');
  else { send('streamlit:componentReady', {apiVersion: 1}); frameHeight(); }
})();
