(() => {
  const el = id => document.getElementById(id);
  const clone = value => JSON.parse(JSON.stringify(value));
  const send = (type, data = {}) => window.parent.postMessage({isStreamlitMessage: true, type, ...data}, '*');
  const canvasHost = new URLSearchParams(window.location.search).get('host') === 'canvas';
  const sendCanvas = (type, data = {}) => window.parent.postMessage({type: 'xiaoha-layer:' + type, ...data}, window.location.origin);
  let lastFrameHeight = 0;
  const frameHeight = () => {
    if (canvasHost) return;
    const height = Math.ceil(document.body.getBoundingClientRect().height);
    if (height !== lastFrameHeight) { lastFrameHeight = height; send('streamlit:setFrameHeight', {height}); }
  };
  const status = (text, error = false) => { el('status').textContent = text; el('status').classList.toggle('error', error); };
  let signature = '', documentState, original, assets = new Map(), nodes = new Map();
  let selected = null, history = [], cursor = 0, pendingToken = '', loaded = false, disabled = false;
  let stage, layer, art, transformer, background, loadSequence = 0, revision = 0;

  function selectedItem() { return documentState?.layers.find(item => item.id === selected); }
  function updateProperties() {
    const item = selectedItem();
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
  }
  function select(id) {
    selected = id;
    const item = selectedItem(), node = nodes.get(id);
    transformer.nodes(item && item.visible && !item.locked && !disabled && node ? [node] : []);
    document.querySelectorAll('.layer-row').forEach(row => row.classList.toggle('selected', row.dataset.id === id));
    updateProperties();
  }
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
      choose.append(image, name); choose.onclick = () => select(item.id); row.append(choose);
      for (const field of ['visible', 'locked']) {
        const button = document.createElement('button'); button.className = 'icon'; button.disabled = disabled;
        button.textContent = field === 'visible' ? (item.visible ? '显' : '隐') : (item.locked ? '锁' : '移');
        button.title = (field === 'visible' ? (item.visible ? '隐藏' : '显示') : (item.locked ? '解锁' : '锁定')) + '图层：' + asset.name;
        button.setAttribute('aria-label', button.title);
        button.onclick = () => { item[field] = !item[field]; selected = item.id; apply(); commit(); };
        row.append(button);
      }
      el('layers').append(row);
    }
  }
  function apply() {
    for (const [index, item] of documentState.layers.entries()) {
      const node = nodes.get(item.id);
      node.setAttrs({x: item.x, y: item.y, width: item.width, height: item.height,
        scaleX: 1, scaleY: 1, visible: item.visible, draggable: !item.locked && !disabled});
      node.zIndex(index);
    }
    renderList(); select(selected); layer.batchDraw();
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
  function fit() {
    if (!stage || !documentState) return;
    const host = el('stage'), fitting = el('zoom').value === 'fit';
    host.style.overflow = fitting ? 'hidden' : 'auto';
    const fitScale = Math.min((host.clientWidth - 40) / documentState.width, (host.clientHeight - 40) / documentState.height);
    const scale = fitting ? Math.max(.01, fitScale) : Number(el('zoom').value);
    const width = fitting ? host.clientWidth : Math.max(host.clientWidth, Math.ceil(documentState.width * scale + 40));
    const height = fitting ? host.clientHeight : Math.max(host.clientHeight, Math.ceil(documentState.height * scale + 40));
    stage.size({width, height});
    layer.scale({x: scale, y: scale});
    layer.position({x: (width - documentState.width * scale) / 2, y: (height - documentState.height * scale) / 2});
    layer.batchDraw(); frameHeight();
  }
  async function load(args) {
    const sequence = ++loadSequence;
    loaded = false; signature = args.signature; pendingToken = ''; selected = null;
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
    stage.on('click tap', event => { if (event.target === stage) select(null); });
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
        node.on('mousedown touchstart', () => select(item.id));
        // Resolve from the current document after undo/redo replaces its object graph.
        node.on('dragend transformend', () => finishTransform(documentState.layers.find(entry => entry.id === item.id), node));
        node.on('mouseenter', () => { el('stage').style.cursor = selectedItem()?.locked ? 'default' : 'move'; });
        node.on('mouseleave', () => { el('stage').style.cursor = 'default'; });
      }
      loaded = true; apply(); fit();
      if (canvasHost) sendCanvas('loaded', {signature});
      status(JSON.stringify(documentState) === JSON.stringify(original)
        ? '已按原图位置排列 · 底图默认锁定，可在图层列表解锁' : '已恢复保存的图层编辑');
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
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(event.target.tagName) || !loaded) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') { event.preventDefault(); travel(event.shiftKey ? 1 : -1); }
    const item = selectedItem(), arrows = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    if (item && !item.locked && !disabled && arrows[event.key]) {
      event.preventDefault(); const [x, y] = arrows[event.key], step = event.shiftKey ? 10 : 1;
      const next = {...item, x: item.x + x * step, y: item.y + y * step};
      if (validGeometry(next)) { Object.assign(item, next); apply(); commit(); }
    }
  });
  window.addEventListener('message', event => {
    if (event.source !== window.parent || !event.data) return;
    if (canvasHost ? event.origin !== window.location.origin || event.data.type !== 'xiaoha-layer:render' : event.data.type !== 'streamlit:render') return;
    const args = event.data.args || {}; disabled = Boolean(event.data.disabled);
    if (canvasHost) {
      document.body.classList.add('canvas-host');
      for (const [name, color] of Object.entries(args.theme || {})) document.body.style.setProperty('--' + name, color);
    }
    if (!el('waiting-style')) {
      const style = document.createElement('style'); style.id = 'waiting-style'; style.textContent = args.waiting_css || ''; document.head.appendChild(style);
      el('loading-animation').innerHTML = args.waiting_html || '';
    }
    if (args.signature !== signature) { load(args); return; }
    if (pendingToken && args.saved_token === pendingToken) { pendingToken = ''; status('已自动保存'); }
    if (loaded) apply();
  });
  new ResizeObserver(fit).observe(el('stage'));
  new ResizeObserver(frameHeight).observe(document.body);
  if (canvasHost) sendCanvas('ready');
  else { send('streamlit:componentReady', {apiVersion: 1}); frameHeight(); }
})();
