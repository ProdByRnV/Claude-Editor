'use strict';
const $ = (s) => document.querySelector(s);
const el = (tag, props = {}, ...kids) => { const n = Object.assign(document.createElement(tag), props); n.append(...kids); return n; };
const ROWS = [['C1', 'Captions', 34], ['V2', 'Overlay', 52], ['V1', 'Main', 62], ['A1', 'Sound', 44], ['A2', 'Music', 44]];
const store = { get: (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } }, set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* private window */ } } };
let S = null, media = {}, px = 40, t = 0, playing = false, sel = new Set(), tab = 'Source', draft = {}, drag = null, seenRev = -1, seenName = null;
const peaks = {}, strips = {};

// ---- talking to the engine
async function post(path, body = {}) {
  const r = await fetch(path, { method: 'POST', headers: { 'X-Editor': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error);
  return j;
}
const act = async (path, body) => { try { return await post(path, body); } catch (e) { toast(e.message === 'Failed to fetch' ? 'The editor has stopped. Double-click Start Editor to reopen it.' : e.message); return null; } };
const edit = (op) => act('/api/edit', op);
let toastTimer;
function toast(m) { const n = $('#toast'); n.textContent = m; n.classList.add('on'); clearTimeout(toastTimer); toastTimer = setTimeout(() => n.classList.remove('on'), 4500); }

function connect() {
  const es = new EventSource('/events');
  es.addEventListener('state', (e) => { S = JSON.parse(e.data); receive(); });
  es.addEventListener('chat', (e) => { C = JSON.parse(e.data); renderChat(); });
  es.onerror = () => { $('#presence').textContent = 'Disconnected. Is the Start Editor window still open?'; };
}
function receive() {
  media = Object.fromEntries(S.media.map((m) => [m.id, m]));
  if (seenName !== S.name) { sel.clear(); clearPlayers(); seenRev = S.rev; if (seenName) t = 0; seenName = S.name; for (const n of nodes.values()) n.remove(); nodes.clear(); requestAnimationFrame(fitZoom); }
  for (const id of [...sel]) if (!S.clips[id]) sel.delete(id);
  const flash = new Set(S.log.filter((l) => l.rev > seenRev && l.by === 'claude').flatMap((l) => l.ids));
  seenRev = Math.max(seenRev, S.rev);
  render(flash); renderHead(); renderPanel(); renderInspector(); layoutStage(); sync();
}

// ---- header
function renderHead() {
  const p = $('#project');
  p.replaceChildren(...S.projects.map((n) => el('option', { value: n, textContent: n, selected: n === S.name })));
  const key = `${S.settings.width}x${S.settings.height}`, c = $('#canvas');
  if (![...c.options].some((o) => o.value === key)) c.append(el('option', { value: key, textContent: key }));
  c.value = key;
  $('#presence').textContent = S.claude ? `Claude: ${S.claude}` : '';
  const x = S.export, n = $('#exportnote'), run = x.state === 'running';
  n.className = x.state;
  n.textContent = run ? `Exporting ${Math.round(x.progress * 100)}%` : x.state === 'done' ? `Saved to Output: ${x.file}` : x.state === 'error' ? `Export failed: ${x.error}` : '';
  n.title = n.textContent;
  $('#export').disabled = run || !Object.keys(S.clips).length; $('#cancel').hidden = !run;
  const u = S.undo;
  for (const [id, w, k] of [['undo', 'you', 'undo'], ['redo', 'you', 'redo'], ['cundo', 'claude', 'undo'], ['credo', 'claude', 'redo']]) {
    const b = $('#' + id); b.disabled = !u[w][k]; b.title = u[w][k] || 'Nothing to ' + k;
  }
  $('#split').disabled = !Object.keys(S.clips).length;
  $('#del').disabled = $('#ripple').disabled = !sel.size;
}
$('#project').onchange = (e) => act('/api/project/open', { name: e.target.value });
$('#canvas').onchange = (e) => { const [width, height] = e.target.value.split('x').map(Number); edit({ op: 'settings', width, height }); };
$('#newproj').onclick = () => {
  const name = el('input', { type: 'text', required: true, maxLength: 60 });
  dialog('New project', [el('label', {}, 'Name', name), el('p', { className: 'dim', textContent: 'Your current project is saved. You can switch back to it from the menu at the top.' })],
    'Create', () => act('/api/project/new', { name: name.value, width: S.settings.width, height: S.settings.height }));
};
$('#export').onclick = () => {
  const loud = el('input', { type: 'checkbox', checked: true });
  dialog('Export video', [el('p', { textContent: `${S.settings.width}x${S.settings.height}, ${clock(S.length)}. The finished file goes in your Output folder.` }),
    el('label', {}, loud, ' Set loudness for web (-14 LUFS)')], 'Export', () => act('/api/export', { loud: loud.checked }));
};
$('#cancel').onclick = () => act('/api/export/cancel');
$('#openout').onclick = () => act('/api/folder', { name: 'Output' });
function dialog(title, body, okText, ok) {
  const d = $('#dlg'), f = d.querySelector('form');
  d.className = okText ? '' : 'wide';
  f.replaceChildren(el('h2', { textContent: title }), ...body, el('div', { className: 'row' },
    el('button', { type: 'button', textContent: okText ? 'Cancel' : 'Close', onclick: () => d.close() }), ...(okText ? [el('button', { className: 'main', textContent: okText })] : [])));
  f.onsubmit = () => ok?.();
  d.onclose = () => f.replaceChildren();
  d.showModal();
}

// ---- left panel
document.querySelectorAll('nav button').forEach((b) => { b.onclick = () => { tab = b.dataset.tab; document.querySelectorAll('nav button').forEach((x) => x.classList.toggle('on', x === b)); panelKey = ''; renderPanel(); }; });
let panelKey = '';
function renderPanel() {
  const key = tab + JSON.stringify(tab === 'Activity' ? S.log : tab === 'References' ? [S.media, S.reels] : tab === 'Captions' ? [S.speech, S.settings.caption, S.media] : S.media);
  if (key === panelKey) return;
  const p = $('#panel');
  if (tab === 'References' && p.contains(document.activeElement) && document.activeElement.id === 'reelurl' && document.activeElement.value) return;
  if (tab === 'Captions' && p.contains(document.activeElement) && document.activeElement.type === 'range') return;
  panelKey = key;
  if (tab === 'Activity') {
    p.replaceChildren(...(S.log.length ? [...S.log].reverse().map((l) => el('div', { className: 'log ' + l.by }, l.label, el('br'), el('small', { textContent: l.by === 'you' ? 'You' : 'Claude' }))) : [el('p', { textContent: 'Edits by you and Claude will be listed here.' })]));
  } else if (tab === 'Captions') captionsPanel(p);
  else {
    const list = S.media.filter((m) => m.folder === tab && !m.missing), src = tab === 'Source';
    const file = el('input', { type: 'file', multiple: true, hidden: true, onchange: () => upload(file.files) });
    p.replaceChildren(el('div', { className: 'row' }, el('button', { textContent: 'Add files', onclick: () => file.click() }), el('button', { textContent: 'Open folder', onclick: () => act('/api/folder', { name: tab }) }), file), ...(src ? [] : reelsPanel()),
      ...(list.length ? list.map(mediaItem) : [el('p', { textContent: src ? 'Put video, audio and images in the Source folder, or drop them here.' : 'Put anything Claude should look at for style or guidance here. References never go in the video.' })]));
  }
}
function reelsPanel() {
  const box = el('input', { type: 'text', id: 'reelurl', placeholder: 'Instagram reel link' }); box.setAttribute('aria-label', 'Instagram reel link');
  const form = el('form', { className: 'row', onsubmit: async (e) => { e.preventDefault(); if (!box.value.trim()) return; const v = box.value; box.value = ''; if (!await act('/api/reel/add', { url: v })) box.value = v; } }, box, el('button', { textContent: 'Watch' }));
  return [form, ...S.reels.map((r) => {
    const ok = r.status === 'ready', th = el('div', { className: 'thumb', textContent: ok ? '' : 'reel' });
    if (ok) { th.style.backgroundImage = `url(/reel/${r.id}/0.jpg)`; th.style.backgroundSize = '500% auto'; }
    const n = el('div', { className: 'item', title: ok ? 'Double-click to see what Claude saw' : '' }, th,
      el('div', { style: 'flex:1' }, el('b', { textContent: r.account || r.id }), el('small', { className: r.status === 'error' ? 'bad' : '', textContent: ok ? `${clock(r.duration)}, ${r.cuts} cuts` : r.note })));
    if (r.status === 'error') n.append(el('button', { textContent: 'Retry', onclick: () => act('/api/reel/add', { url: r.url }) }));
    if (r.status !== 'watching') { const x = el('button', { textContent: 'Remove', onclick: () => act('/api/reel/remove', { id: r.id }) }); n.append(x); }
    n.style.cursor = 'default';
    n.ondblclick = () => ok && dialog(`${r.account || 'Reel'}, ${r.cuts} cuts`, r.sheets.map((_, i) => el('img', { src: `/reel/${r.id}/${i}.jpg`, alt: 'Stills from the reel, in order' })));
    return n;
  })];
}
function mediaItem(m) {
  const src = m.folder === 'Source', th = el('div', { className: 'thumb' });
  if (m.kind === 'video' && m.status === 'ready') th.style.backgroundImage = `url(/media/${m.id}.jpg?${m.key})`;
  else if (m.kind === 'image' && m.status === 'ready') { th.style.backgroundImage = `url(/media/${m.id}.png?${m.key})`; th.style.backgroundSize = 'cover'; } else th.textContent = m.kind;
  const note = m.status === 'error' ? el('small', { className: 'bad', textContent: m.error }) : el('small', { textContent: m.status !== 'ready' ? 'Making a preview copy' : m.duration ? clock(m.duration) : m.kind });
  const n = el('div', { className: 'item', title: src ? 'Drag to the timeline, or double-click to add at the end' : 'Double-click to view' }, th, el('div', {}, el('b', { textContent: m.name }), note));
  n.ondblclick = () => (src ? m.status === 'ready' && edit({ op: 'add', media: m.id }) : view(m));
  if (src && m.status === 'ready') n.onpointerdown = (e) => startAdd(e, m);
  return n;
}
function view(m) {
  if (m.kind === 'file' || m.status !== 'ready') return;
  const url = `/media/${m.id}${{ video: '.mp4', audio: '.m4a', image: '.png' }[m.kind]}?${m.key}`;
  dialog(m.name, [m.kind === 'image' ? el('img', { src: url, alt: m.name }) : el(m.kind, { src: url, controls: true })]);
}
async function upload(files) {
  for (const f of files) {
    toast(`Copying ${f.name}`);
    try {
      const r = await fetch(`/api/upload?folder=${tab === 'References' ? 'References' : 'Source'}&name=${encodeURIComponent(f.name)}`, { method: 'POST', headers: { 'X-Editor': '1' }, body: f });
      if (!r.ok) toast(`${f.name}: ${(await r.json()).error}`);
    } catch { toast(`Could not copy ${f.name}`); }
  }
}
document.addEventListener('dragover', (e) => { e.preventDefault(); $('#panel').classList.add('drop'); });
document.addEventListener('dragleave', (e) => { if (!e.relatedTarget) $('#panel').classList.remove('drop'); });
document.addEventListener('drop', (e) => { e.preventDefault(); $('#panel').classList.remove('drop'); if (e.dataTransfer.files.length) upload(e.dataTransfer.files); });
function captionsPanel(p) {
  const c = S.settings.caption, sp = S.speech, busy = sp.state === 'running', setc = (o) => edit({ op: 'settings', caption: o });
  const kids = [slider('Size', c.size, 2, 15, .5, (v) => setc({ size: v })), slider('Position', c.pos, 10, 98, 1, (v) => setc({ pos: v })),
    el('div', { className: 'field' }, 'Colour', el('input', { type: 'color', value: c.color, onchange: (e) => setc({ color: e.target.value }) })),
    el('div', { className: 'field' }, 'Capitals', el('input', { type: 'checkbox', checked: c.upper, onchange: (e) => setc({ upper: e.target.checked }) })), el('hr')];
  if (!sp.installed) {
    kids.push(el('p', { textContent: 'Automatic captions turn speech into text on this PC. They need a one-time download of roughly 1 GB from PyPI and Hugging Face.' }),
      el('button', { textContent: 'Set up automatic captions', disabled: busy, onclick: () => act('/api/speech/install') }));
  } else {
    kids.push(el('p', { textContent: 'Transcribe the clips you use, then make captions that follow your cuts.' }));
    for (const m of S.media.filter((x) => x.folder === 'Source' && x.has_audio && !x.missing)) {
      kids.push(el('div', { className: 'row' }, el('button', { textContent: m.transcript ? 'Transcribe again' : 'Transcribe', disabled: busy || m.status !== 'ready', onclick: () => act('/api/transcribe', { media: m.id }) }), m.name));
    }
    kids.push(el('button', { className: 'main', textContent: 'Make captions', disabled: busy || !S.media.some((m) => m.transcript), onclick: () => act('/api/auto_captions', { per: 4 }) }));
  }
  if (busy) kids.push(el('p', { textContent: sp.note }));
  if (sp.state === 'error') kids.push(el('p', { className: 'bad', textContent: sp.note }));
  p.replaceChildren(...kids);
}
function slider(label, value, min, max, step, done, live) {
  const o = el('output', { textContent: +value.toFixed(2) });
  const i = el('input', { type: 'range', min, max, step, value });
  i.setAttribute('aria-label', label);
  i.oninput = () => { o.textContent = i.value; live?.(+i.value); };
  i.onchange = () => { done(+i.value); i.blur(); };
  return el('div', { className: 'field' }, label, i, o);
}

// ---- inspector
let inspKey = '';
function renderInspector() {
  const box = $('#inspector'), ids = [...sel], c = ids.length === 1 ? S.clips[ids[0]] : null;
  const key = JSON.stringify([ids, c, S.locks]);
  if (key === inspKey || (box.contains(document.activeElement) && document.activeElement.matches('textarea,input[type=range]') && c && box.dataset.id === c.id)) return;
  inspKey = key; box.dataset.id = c ? c.id : '';
  if (!c) { box.replaceChildren(el('p', { className: 'dim', textContent: ids.length ? `${ids.length} clips selected` : 'Select a clip to change its sound, size, fades or text.' })); return; }
  const m = media[c.media], locked = S.locks.includes(c.id), set = (k) => (v) => edit({ op: 'set', id: c.id, props: { [k]: v } });
  const live = (k) => (v) => { draft[c.id] = { ...(draft[c.id] || {}), [k]: v }; sync(); };
  const s = (label, k, a, b, st) => slider(label, c[k], a, b, st, async (v) => { await set(k)(v); delete draft[c.id]; sync(); }, live(k));
  const kids = [el('h2', { textContent: c.track === 'C1' ? 'Caption' : m ? m.name : 'Missing file' }),
    el('p', { className: 'dim', textContent: `${clock(c.start)} to ${clock(c.start + c.dur)}. Last changed by ${c.by === 'claude' ? 'Claude' : 'you'}.` })];
  if (c.track === 'C1') kids.push(el('textarea', { value: c.text, onchange: (e) => e.target.value.trim() && set('text')(e.target.value) }));
  else {
    if (m?.has_audio) kids.push(s('Volume', 'volume', 0, 1, .01));
    kids.push(s('Fade in', 'fade_in', 0, 5, .1), s('Fade out', 'fade_out', 0, 5, .1));
    if (c.track[0] === 'V') {
      const f = el('select', { onchange: (e) => set('fit')(e.target.value) }, el('option', { value: 'contain', textContent: 'Whole picture' }), el('option', { value: 'cover', textContent: 'Fill the frame' }));
      f.value = c.fit; f.setAttribute('aria-label', 'Fit');
      kids.push(el('div', { className: 'field' }, 'Fit', f), s('Scale', 'scale', .1, 4, .01), s('Across', 'x', -1, 1, .01), s('Down', 'y', -1, 1, .01), s('Opacity', 'opacity', 0, 1, .01));
      if (m?.has_audio) kids.push(el('button', { textContent: 'Separate the sound', onclick: async () => { if (await edit({ op: 'add', media: c.media, track: 'A1', start: c.start, in: c.in, dur: c.dur, props: { volume: c.volume } })) set('volume')(0); } }));
    }
  }
  kids.push(el('p'), el('button', { textContent: locked ? 'Unlock' : 'Lock so Claude can\'t change it', onclick: () => act('/api/lock', { id: c.id, on: !locked }) }));
  box.replaceChildren(...kids);
}

// ---- timeline drawing
const fps = () => S.settings.fps, snapF = (x) => Math.round(x * fps()) / fps(), cur = (c) => (draft[c.id] ? { ...c, ...draft[c.id] } : c);
function clock(x) { const m = Math.floor(x / 60), s = x - m * 60; return `${m}:${s.toFixed(2).padStart(5, '0')}`; }
$('#heads').append(...ROWS.map(([id, name, h]) => { const n = el('div', {}, el('b', { textContent: id }), name); n.style.height = h + 'px'; return n; }));
$('#tracks').append(...ROWS.map(([id, , h]) => { const n = el('div', { className: 'track' }); n.dataset.track = id; n.style.height = h + 'px'; return n; }));
const nodes = new Map(), trackEl = (id) => $(`.track[data-track=${id}]`);
function width() { return Math.max($('#scroll').clientWidth, (S.length + 20) * px); }
function render(flash = new Set()) {
  $('#content').style.width = width() + 'px';
  for (const [id, n] of nodes) if (!S.clips[id]) { n.remove(); nodes.delete(id); }
  for (const raw of Object.values(S.clips)) {
    const c = cur(raw), m = media[c.media];
    let n = nodes.get(c.id);
    if (!n) {
      n = el('div', {}, el('canvas'), el('span'), el('div', { className: 'h l' }), el('div', { className: 'h r' }));
      n.dataset.id = c.id; n.onpointerdown = clipDown; nodes.set(c.id, n);
    }
    if (n.parentNode !== trackEl(c.track)) trackEl(c.track).append(n);
    n.style.left = c.start * px + 'px'; n.style.width = Math.max(3, c.dur * px) + 'px';
    n.className = `clip ${c.by} ${c.track === 'C1' ? 'text' : c.track[0] === 'A' ? 'audio' : ''} ${sel.has(c.id) ? 'sel' : ''} ${S.locks.includes(c.id) ? 'locked' : ''} ${draft[c.id] && drag ? 'drag' : ''}`;
    if (flash.has(c.id)) { n.classList.add('flash'); n.dataset.fl = Date.now(); } else if (Date.now() - (n.dataset.fl || 0) < 1100) n.classList.add('flash');
    n.children[1].textContent = c.track === 'C1' ? c.text : m ? (m.missing ? 'Missing: ' : '') + m.name : 'Missing file';
    if (m) paint(n, c, m);
  }
  drawRuler(); movePlayhead();
}
function paint(n, c, m) {
  const w = Math.max(1, Math.min(4000, Math.round(c.dur * px))), h = n.clientHeight || 40, key = [w, h, c.in, c.dur, c.volume, m.key, m.status, !!peaks[m.key], !!strips[m.key]?.ok].join();
  if (n.dataset.key === key) return;
  n.dataset.key = key;
  const cv = n.firstChild, g = cv.getContext('2d'); cv.width = w; cv.height = h;
  if (m.status !== 'ready') return;
  const video = c.track[0] === 'V';
  if (video) {
    if (!strips[m.key]) { const i = new Image(); strips[m.key] = i; i.onload = () => { i.ok = true; render(); }; i.src = `/media/${m.id}${m.kind === 'image' ? '.png' : '.jpg'}?${m.key}`; }
    const img = strips[m.key], tw = Math.round(h * 16 / 9);
    if (img.ok) {
      for (let x = 0; x < w; x += tw) {
        if (m.kind === 'image') g.drawImage(img, x, 0, tw, h);
        else { const f = Math.min(39, Math.floor((c.in + (x / w) * c.dur) / m.duration * 40)); g.drawImage(img, f * 96, 0, 96, 54, x, 0, tw, h); }
      }
    }
  }
  if (m.has_audio) {
    if (!peaks[m.key]) { peaks[m.key] = []; fetch(`/media/${m.id}.json?${m.key}`).then((r) => r.json()).then((d) => { peaks[m.key] = d; delete n.dataset.key; for (const x of nodes.values()) delete x.dataset.key; render(); }).catch(() => {}); }
    const d = peaks[m.key], base = video ? h : h / 2, amp = (video ? h * .35 : h * .46) / 100;
    g.fillStyle = video ? '#ffffffb0' : '#8fc9a0';
    for (let x = 0; x < w; x += 2) {
      const a = Math.floor((c.in + x / w * c.dur) * 40), b = Math.max(a + 1, Math.floor((c.in + (x + 2) / w * c.dur) * 40)); let v = 0;
      for (let i = a; i < b; i++) v = Math.max(v, d[i] || 0);
      v *= amp * c.volume; g.fillRect(x, base - v, 1.5, video ? v : v * 2);
    }
  }
}
function drawRuler() {
  const r = $('#ruler'), sc = $('#scroll'), w = sc.clientWidth, dpr = devicePixelRatio || 1;
  if (r.width !== Math.round(w * dpr)) { r.width = Math.round(w * dpr); r.style.width = w + 'px'; r.height = 26 * dpr; r.style.height = '26px'; }
  const g = r.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, 26); g.fillStyle = '#a3a5ab'; g.font = '11px "Segoe UI",sans-serif';
  const step = [.1, .25, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600].find((s) => s * px >= 70) || 1200, x0 = sc.scrollLeft;
  for (let i = Math.floor(x0 / px / step); i * step * px < x0 + w; i++) { const x = i * step * px - x0; g.fillRect(x, 16, 1, 10); const s = i * step; g.fillText(step < 1 ? s.toFixed(2) : `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}`, x + 4, 13); }
}
$('#scroll').onscroll = () => S && drawRuler();
function movePlayhead() { chatContext(); $('#playhead').style.left = t * px + 'px'; $('#time').textContent = `${clock(t)} / ${clock(S.length)}`; }
function setZoom(p, keep = t) { const sc = $('#scroll'), off = keep * px - sc.scrollLeft; px = p; $('#zoom').value = Math.log(px / 2) / Math.log(200) * 100; render(); sc.scrollLeft = keep * px - off; drawRuler(); }
$('#zoom').oninput = (e) => setZoom(2 * 200 ** (e.target.value / 100));
function fitZoom() { if (S) setZoom(Math.min(120, Math.max(2, ($('#scroll').clientWidth - 40) / Math.max(5, S.length)))); }
$('#fit').onclick = fitZoom;
$('#scroll').addEventListener('wheel', (e) => { if (e.ctrlKey) { e.preventDefault(); const at = timeAt(e.clientX); setZoom(Math.min(400, Math.max(2, px * (e.deltaY < 0 ? 1.2 : 1 / 1.2))), at); } else if (!e.deltaX) { $('#scroll').scrollLeft += e.deltaY; } }, { passive: false });
const timeAt = (x) => (x - $('#content').getBoundingClientRect().left) / px;
function select(ids) { sel = new Set(ids); chatContext(); render(); renderHead(); inspKey = ''; document.activeElement?.closest?.('#inspector') && document.activeElement.blur(); renderInspector(); }

// ---- mouse editing
function follow(move, up) {
  const mv = (e) => move(e), end = (e) => { removeEventListener('pointermove', mv); removeEventListener('pointerup', end); removeEventListener('pointercancel', end); up(e); };
  addEventListener('pointermove', mv); addEventListener('pointerup', end); addEventListener('pointercancel', end);
}
function scrub(e) { if (e.button) return; e.preventDefault(); const go = (x) => seek(timeAt(x.clientX)); go(e); follow(go, () => {}); }
$('#ruler').onpointerdown = scrub;
$('#tracks').onpointerdown = (e) => { if (e.target.classList.contains('track')) { select([]); scrub(e); } };
function snapTo(x, skip) {
  $('#snapline').hidden = true;
  if (!$('#snap').checked) return x;
  let best = 8 / px, out = x;
  for (const p of [0, t, ...Object.values(S.clips).filter((c) => !skip.has(c.id)).flatMap((c) => [c.start, c.start + c.dur])]) if (Math.abs(p - x) < best) { best = Math.abs(p - x); out = p; }
  if (out !== x) { $('#snapline').hidden = false; $('#snapline').style.left = out * px + 'px'; }
  return out;
}
const rowAt = (y) => [...document.querySelectorAll('.track')].find((n) => { const r = n.getBoundingClientRect(); return y >= r.top && y < r.bottom; })?.dataset.track;
const fits = (m, c, tr) => tr && (c?.track === 'C1' ? tr === 'C1' : tr !== 'C1' && (tr[0] === 'V' ? m.kind !== 'audio' : m.has_audio));
function clipDown(e) {
  if (e.button) return;
  e.preventDefault(); e.stopPropagation(); document.activeElement?.blur?.();
  const id = e.currentTarget.dataset.id, c = { ...S.clips[id] }, m = media[c.media], side = e.target.classList.contains('l') ? 'l' : e.target.classList.contains('r') ? 'r' : '';
  if (e.ctrlKey || e.shiftKey) { const n = new Set(sel); n.has(id) ? n.delete(id) : n.add(id); select(n); return; }
  if (!sel.has(id)) select([id]);
  if (S.locks.includes(id)) { toast('This clip is locked. Unlock it in the panel on the right.'); return; }
  const ids = side ? [id] : [...sel].filter((i) => !S.locks.includes(i)), skip = new Set(ids), from = Object.fromEntries(ids.map((i) => [i, { ...S.clips[i] }])), x0 = e.clientX;
  const hold = () => post('/api/hold', { ids }).catch(() => {}); let timer = null, moved = false;
  follow((ev) => {
    if (!moved && Math.abs(ev.clientX - x0) < 3 && (side || rowAt(ev.clientY) === c.track)) return;
    if (!moved) { moved = true; drag = { ids }; hold(); timer = setInterval(hold, 2000); }
    const d = (ev.clientX - x0) / px, end = c.start + c.dur, f = 1 / fps();
    if (side === 'l') {
      const lo = m && m.kind !== 'image' ? Math.max(0, c.start - c.in) : 0, s = snapF(Math.min(end - f, Math.max(lo, snapTo(c.start + d, skip))));
      draft[id] = { start: s, dur: end - s, ...(c.track !== 'C1' && { in: m?.kind === 'image' ? 0 : Math.max(0, c.in + s - c.start) }) };
    } else if (side === 'r') {
      const hi = m && m.kind !== 'image' ? c.start + m.duration - c.in : 1e6;
      draft[id] = { dur: Math.max(f, Math.floor((Math.min(hi, snapTo(end + d, skip)) - c.start) * fps() + .5) / fps()) };
    } else {
      let s = c.start + d; const a = snapTo(s, skip);
      if (a !== s) s = a; else { const b = snapTo(s + c.dur, skip); if (b !== s + c.dur) s = b - c.dur; }
      const dd = Math.max(snapF(s) - c.start, -Math.min(...ids.map((i) => from[i].start))), row = rowAt(ev.clientY);
      for (const i of ids) draft[i] = { start: Math.max(0, from[i].start + dd) };
      if (ids.length === 1 && fits(m, c, row)) draft[id].track = row;
    }
    render(); sync();
  }, async () => {
    clearInterval(timer); $('#snapline').hidden = true; drag = null;
    if (!moved) return;
    const d = Object.fromEntries(ids.map((i) => [i, draft[i]]));
    if (side) await edit({ op: 'trim', id, ...d[id] });
    else await edit(ids.length === 1 ? { op: 'move', id, ...d[id], insert: true } : { op: 'move', items: ids.map((i) => ({ id: i, ...d[i] })) });
    for (const i of ids) delete draft[i];
    render(); sync();
  });
}
function startAdd(e, m) {
  if (e.button) return;
  const x0 = e.clientX, y0 = e.clientY; let g = null;
  e.preventDefault();
  follow((ev) => {
    if (!g && Math.hypot(ev.clientX - x0, ev.clientY - y0) < 5) return;
    if (!g) { g = el('div', { id: 'ghost', textContent: m.name }); document.body.append(g); }
    g.style.left = ev.clientX + 10 + 'px'; g.style.top = ev.clientY + 8 + 'px';
    const row = rowAt(ev.clientY); document.querySelectorAll('.track').forEach((n) => n.classList.toggle('no', n.dataset.track === row && !fits(m, null, row)));
    if (row) snapTo(timeAt(ev.clientX), new Set()); else $('#snapline').hidden = true;
  }, (ev) => {
    $('#snapline').hidden = true; g?.remove(); document.querySelectorAll('.track').forEach((n) => n.classList.remove('no'));
    const row = rowAt(ev.clientY), box = $('#scroll').getBoundingClientRect();
    if (!g || !row || ev.clientX < box.left) return;
    if (!fits(m, null, row)) { toast(`${m.name} can't go on ${row}`); return; }
    const at = snapTo(timeAt(ev.clientX), new Set()); $('#snapline').hidden = true;
    edit({ op: 'add', media: m.id, track: row, start: Math.max(0, snapF(at)), insert: true });
  });
}

// ---- buttons and keys
async function split() {
  const all = Object.values(S.clips).filter((c) => c.start < t - .001 && c.start + c.dur > t + .001);
  const some = sel.size ? all.filter((c) => sel.has(c.id)) : all.filter((c) => c.track === 'V1');
  if (!some.length) { toast('Move the playhead over a clip to split it.'); return; }
  for (const c of some) await edit({ op: 'split', id: c.id, at: snapF(t) });
}
const remove = (ripple) => sel.size && edit({ op: 'delete', ids: [...sel], ripple });
async function addCaption() { const r = await edit({ op: 'caption', text: 'New caption', start: snapF(t), dur: 2, insert: true }); if (r) { setTimeout(() => { select([r.id]); const a = $('#inspector textarea'); a?.focus(); a?.select(); }, 60); } }
const undo = (op, target) => edit({ op, target });
$('#split').onclick = split; $('#del').onclick = () => remove(false); $('#ripple').onclick = () => remove(true); $('#addcap').onclick = addCaption;
$('#undo').onclick = () => undo('undo', 'you'); $('#redo').onclick = () => undo('redo', 'you'); $('#cundo').onclick = () => undo('undo', 'claude'); $('#credo').onclick = () => undo('redo', 'claude');
$('#play').onclick = () => toggle(); $('#home').onclick = () => { seek(0); $('#scroll').scrollLeft = 0; };
addEventListener('keydown', (e) => {
  if (!S || $('#dlg').open || e.target.matches('textarea,input[type=text],select')) return;
  const k = e.key.toLowerCase(), ctrl = e.ctrlKey || e.metaKey;
  const go = ctrl && k === 'z' ? () => undo(e.shiftKey ? 'redo' : 'undo', e.altKey ? 'claude' : 'you') : ctrl && k === 'y' ? () => undo('redo', e.altKey ? 'claude' : 'you')
    : ctrl && k === 'a' ? () => select(Object.keys(S.clips)) : ctrl ? null
      : { ' ': toggle, s: split, c: addCaption, delete: () => remove(e.shiftKey), backspace: () => remove(e.shiftKey), home: () => seek(0), end: () => seek(S.length), escape: () => select([]),
        arrowleft: () => seek(t - (e.shiftKey ? 1 : 1 / fps())), arrowright: () => seek(t + (e.shiftKey ? 1 : 1 / fps())), '=': () => setZoom(Math.min(400, px * 1.3)), '+': () => setZoom(Math.min(400, px * 1.3)), '-': () => setZoom(Math.max(2, px / 1.3)) }[k];
  if (go) { e.preventDefault(); if (e.target.matches('button')) e.target.blur(); go(); }
});
new ResizeObserver(() => { if (S) { layoutStage(); render(); sync(); } }).observe($('#stagewrap'));
addEventListener('resize', () => S && render());

// ---- preview: one hidden player per clip near the playhead, loaded ahead of its cut
const players = new Map();
let last = 0;
function layoutStage() {
  const w = $('#stagewrap').clientWidth - 24, h = $('#stagewrap').clientHeight - 24, r = Math.min(w / S.settings.width, h / S.settings.height), s = $('#stage').style;
  s.width = Math.floor(S.settings.width * r) + 'px'; s.height = Math.floor(S.settings.height * r) + 'px';
}
function clearPlayers() { for (const p of players.values()) { p.pause?.(); p.removeAttribute('src'); p.load?.(); p.remove(); } players.clear(); }
function sync() {
  if (!S) return;
  const W = $('#stage').clientWidth, H = $('#stage').clientHeight, want = new Set(); let cap = null;
  for (const raw of Object.values(S.clips)) {
    const c = cur(raw), m = media[c.media], on = t >= c.start - 1e-4 && t < c.start + c.dur - 1e-4;
    if (c.track === 'C1') { if (on) cap = c; continue; }
    if (!m || m.status !== 'ready' || !(on || (c.start > t && c.start - t < 2))) continue;
    const key = c.id + m.key + c.track[0]; want.add(key);
    let p = players.get(key); const img = m.kind === 'image', vis = c.track[0] === 'V';
    if (!p) {
      p = el(img ? 'img' : vis ? 'video' : 'audio', { src: `/media/${m.id}${{ video: '.mp4', audio: '.m4a', image: '.png' }[m.kind]}?${m.key}` });
      if (!img) { p.preload = 'auto'; p.playsInline = true; p.currentTime = c.in + Math.max(0, t - c.start); }
      players.set(key, p); $('#layers').append(p);
    }
    const pos = Math.max(0, t - c.start), fade = Math.max(0, Math.min(1, c.fade_in ? pos / c.fade_in : 1, c.fade_out ? (c.dur - pos) / c.fade_out : 1));
    if (vis) {
      const r = (c.fit === 'cover' ? Math.max : Math.min)(W / m.width, H / m.height) * c.scale;
      Object.assign(p.style, { width: m.width * r + 'px', height: m.height * r + 'px', transform: `translate(calc(-50% + ${c.x * W}px),calc(-50% + ${c.y * H}px))`, opacity: c.opacity * fade, visibility: on ? 'visible' : 'hidden', zIndex: c.track === 'V2' ? 2 : 1 });
    }
    if (img) continue;
    p.volume = c.volume * fade; p.muted = !m.has_audio;
    const at = c.in + pos;
    if (on && playing) { if (p.paused) { if (Math.abs(p.currentTime - at) > .05) p.currentTime = at; p.play().catch(() => {}); } else if (Math.abs(p.currentTime - at) > .2 && !p.seeking) p.currentTime = at; } else {
      if (!p.paused) p.pause();
      if (!p.seeking && Math.abs(p.currentTime - at) > .02) p.currentTime = at + .001;
      else if (p.seeking && !p.again) { p.again = true; p.addEventListener('seeked', () => { p.again = false; if (!playing) sync(); }, { once: true }); }
    }
  }
  for (const [k, p] of players) if (!want.has(k)) { p.pause?.(); p.removeAttribute('src'); p.load?.(); p.remove(); players.delete(k); }
  const n = $('#cap'), st = S.settings.caption;
  n.textContent = cap ? (st.upper ? cap.text.toUpperCase() : cap.text) : '';
  Object.assign(n.style, { top: st.pos + '%', color: st.color, fontSize: H * st.size / 100 + 'px', webkitTextStrokeWidth: H * st.size / 100 * .14 + 'px' });
}
function seek(x) { t = Math.max(0, Math.min(snapF(x), S.length)); movePlayhead(); sync(); }
function toggle() { if (!playing && !S.length) return; if (!playing && t >= S.length - .02) t = 0; playing = !playing; last = performance.now(); $('#play').textContent = playing ? 'Pause' : 'Play'; sync(); if (playing) requestAnimationFrame(tick); }
function tick(now) {
  if (!playing) return;
  // Wait for the picture if a player hasn't loaded yet, so sound and picture stay together.
  const stuck = [...players.values()].some((p) => !p.paused && p.readyState < 2);
  if (!stuck) t += Math.min(.25, (now - last) / 1000);
  last = now;
  if (t >= S.length) { t = S.length; playing = false; $('#play').textContent = 'Play'; }
  movePlayhead(); sync();
  const sc = $('#scroll'), x = t * px - sc.scrollLeft;
  if (playing && (x > sc.clientWidth - 40 || x < 0)) sc.scrollLeft = t * px - 60;
  if (playing) requestAnimationFrame(tick);
}
$('#snap').checked = store.get('snap', true); $('#snap').onchange = (e) => store.set('snap', e.target.checked);

// ---- chat with Claude
let C = null, chatKey = '', chatPoll = null;
const nodesFor = { missing: ['Chat runs on Claude Code, a free download from Anthropic. You sign in with your own Claude account, which needs a paid plan.', 'Install Claude Code', 'install'],
  signed_out: ['Claude Code is installed. Sign in once with your Claude account to start chatting.', 'Sign in', 'login'] };
function renderChat() {
  const log = $('#chatlog'), ready = C.setup === 'ready', atEnd = !chatKey || log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  const key = JSON.stringify([C.setup, C.messages]);
  if (key !== chatKey) {
    chatKey = key;
    const kids = C.messages.map((m) => el('p', { className: m.by, textContent: m.text }));
    if (nodesFor[C.setup]) { const [text, label, what] = nodesFor[C.setup]; kids.push(el('p', { textContent: text }), el('button', { className: 'main', textContent: label, onclick: () => act('/api/chat/' + what) })); }
    else if (C.setup === 'checking') kids.push(el('p', { className: 'note', textContent: 'Checking your Claude sign-in' }));
    else if (!kids.length) {
      kids.push(el('p', { className: 'note', textContent: 'Tell Claude what you want. It knows which clips you have selected and where the playhead is.' }));
      for (const x of ['Look through my footage and suggest an edit', 'Cut out the silences', 'Make a 30 second vertical version']) kids.push(el('button', { textContent: x, onclick: () => { $('#chattext').value = x; $('#chattext').focus(); } }));
    }
    log.replaceChildren(...kids);
    if (atEnd || C.messages.at(-1)?.by === 'you') log.scrollTop = log.scrollHeight;
  }
  $('#chatacct').textContent = ready ? C.account : ''; $('#chatacct').title = C.account;
  $('#chatdoing').hidden = !C.busy; $('#chatdoing').textContent = C.doing;
  $('#chatstop').hidden = !C.busy; $('#chatsend').disabled = !ready || C.busy; $('#chatnew').disabled = C.busy || !C.messages.length;
  if (!ready && C.setup !== 'checking' && !chatPoll) chatPoll = setInterval(() => post('/api/chat/check').catch(() => {}), 4000);
  if (ready) { clearInterval(chatPoll); chatPoll = null; }
}
function chatContext() { const n = $('#chatctx'); n.textContent = sel.size ? `${sel.size} selected, at ${clock(t)}` : `At ${clock(t)}`; }
$('#chatform').onsubmit = async (e) => {
  e.preventDefault();
  const box = $('#chattext'), text = box.value.trim();
  if (!text || !C || C.busy || C.setup !== 'ready') return;
  box.value = '';
  const context = `Playhead at ${t.toFixed(2)}s. ` + (sel.size ? `Selected clip ids: ${[...sel].slice(0, 40).join(', ')}.` : 'Nothing selected.');
  if (!await act('/api/chat/send', { text, context })) box.value = text;
};
$('#chattext').onkeydown = (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('#chatform').requestSubmit(); } };
$('#chatstop').onclick = () => act('/api/chat/stop');
$('#chatnew').onclick = () => dialog('Start a new chat', [el('p', { textContent: 'This clears the conversation for this project. Your timeline stays as it is.' })], 'New chat', () => act('/api/chat/new'));
function showChat(on) { $('#chat').hidden = !on; $('#chattoggle').textContent = on ? 'Hide chat' : 'Show chat'; $('#chattoggle').setAttribute('aria-expanded', on); store.set('chat', on); $('#chatlog').scrollTop = 1e9; }
$('#chattoggle').onclick = () => showChat($('#chat').hidden);
showChat(store.get('chat', true));
connect();
