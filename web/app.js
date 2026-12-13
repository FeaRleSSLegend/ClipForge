// ClipForge UI — vanilla JS (no build step), talks to the FastAPI server.
const $ = (s, el = document) => el.querySelector(s);
const api = async (path, opts = {}) => {
  const isForm = opts.body instanceof FormData;  // let the browser set the multipart boundary
  let r;
  const ctl = opts.timeout ? new AbortController() : null;
  const timer = ctl ? setTimeout(() => ctl.abort(), opts.timeout) : 0;
  try {
    r = await fetch(path, { ...opts, signal: ctl ? ctl.signal : opts.signal, headers: isForm ? {} : { 'Content-Type': 'application/json' },
      body: opts.body && typeof opts.body !== 'string' && !isForm ? JSON.stringify(opts.body) : opts.body });
  } catch (e) {
    if (ctl && ctl.signal.aborted) { const t = new Error('timed out'); t.timeout = true; throw t }
    throw new Error(window.pywebview ? "ClipForge's engine stopped. Close and reopen ClipForge." : "Can't reach the ClipForge server. Start run.bat (and keep its window open), then refresh.");
  } finally { clearTimeout(timer) }
  if (!r.ok) {
    let m = r.statusText;
    try { const d = (await r.json()).detail; m = typeof d === 'string' ? d : Array.isArray(d) ? d.map(x => x.msg || JSON.stringify(x)).join('; ') : JSON.stringify(d) } catch (e) {}
    throw new Error(m);
  }
  return r.json();
};
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = t => { t = Math.max(0, t || 0); const m = Math.floor(t / 60), s = Math.floor(t % 60); return `${m}:${String(s).padStart(2, '0')}` };
const scoreColor = s => s >= 85 ? '#3ddc84' : s >= 70 ? '#ffe600' : s >= 55 ? '#ffb020' : '#ff6b6b';
// stacked toasts (newest at the bottom, at most 3), with an exit animation
function toast(msg, ms = 3200) {
  const box = $('#toasts'), li = document.createElement('li');
  li.className = 'toast'; li.textContent = msg; box.appendChild(li);
  while (box.children.length > 3) box.firstElementChild.remove();
  const bye = () => { li.classList.add('out'); setTimeout(() => li.remove(), 220) };
  li.onclick = bye; setTimeout(bye, ms);
  return li;
}
function confirmBox(title, text, okLabel = 'Delete') {
  return new Promise(res => {
    $('#modalcard').innerHTML = `<h3>${esc(title)}</h3><p class="muted">${esc(text)}</p>
      <div class="actions"><button class="btn ghost" id="cf_no">Cancel</button><button class="btn primary" id="cf_ok">${esc(okLabel)}</button></div>`;
    $('#modal').classList.remove('hidden');
    $('#cf_no').onclick = () => { closeModal(); res(false) };
    $('#cf_ok').onclick = () => { closeModal(); res(true) };
    $('#cf_ok').focus();
  });
}

const S = { options: null, pid: null, project: null, clip: null, words: [], settings: {}, tab: 'hook', poll: null, jobs: {} };
const GLOBAL_KEYS = ['aspect', 'quality', 'framing', 'captions', 'caption_style', 'caption_position', 'caption_size', 'caption_words',
  'highlight_color', 'hook_style', 'hook_duration', 'hook_mode', 'zoom', 'grade', 'brightness', 'contrast', 'saturation', 'warmth',
  'progress_bar', 'progress_color', 'sfx', 'music', 'music_volume', 'hook_on', 'tighten', 'clean_audio', 'logo', 'logo_pos', 'logo_size', 'two_people', 'game_view'];
const STYLE_KEY = 'cf_style_v3';  // v3: captions on, hook title off by default
const loadGlobal = () => { try { return JSON.parse(localStorage.getItem(STYLE_KEY) || '{}') } catch (e) { return {} } };
const saveGlobal = () => { const g = {}; GLOBAL_KEYS.forEach(k => g[k] = S.settings[k]); try { localStorage.setItem(STYLE_KEY, JSON.stringify(g)) } catch (e) {} };

// ---------------- boot ----------------
async function boot() {
  drawWave();
  try { S.options = await api('/api/options') } catch (e) { toast(e.message, 8000); return }
  await loadMe();
  route();
  window.addEventListener('hashchange', route);
  loadApp();
}
// ---------------- desktop app: stats consent, updates, feedback ----------------
function openExternal(url) {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.open_external) window.pywebview.api.open_external(url);
  else window.open(url, '_blank', 'noopener');
}
async function loadApp() {
  try { S.app = await api('/api/app') } catch (e) { return }
  if (S.app.feedback_url) $('#feedbackBtn').classList.remove('hidden');
  if (S.app.stats_available && S.app.stats_consent === null) setTimeout(askStats, 600);
  try {
    const u = await api('/api/app/update');
    if (u.update) {
      const t = toast('', 20000);
      t.innerHTML = `ClipForge ${esc(u.latest)} is out (you have ${esc(u.current)}). <a href="#" style="color:var(--acc);font-weight:650" onclick="openExternal('${esc(u.url)}');return false">Download it</a>`;
    }
  } catch (e) {}
}
function askStats() {
  if (!$('#modal').classList.contains('hidden')) return setTimeout(askStats, 4000);   // don't interrupt another dialog
  $('#modalcard').innerHTML = `<h3>Help improve ClipForge?</h3>
    <p class="muted">Send anonymous usage numbers, like how long a video took to analyse or how many clips you rendered. It helps decide what to fix and build next.</p>
    <p class="fine">Your videos, titles, links and transcripts never leave this computer. You can change this anytime in Settings.</p>
    <div class="actions"><button class="btn ghost" onclick="answerStats(false)">No thanks</button><button class="btn primary" onclick="answerStats(true)">Send anonymous stats</button></div>`;
  $('#modal').classList.remove('hidden');
}
async function answerStats(yes) {
  closeModal();
  try { await api('/api/app/stats', { method: 'POST', body: { yes } }); S.app.stats_consent = yes; toast(yes ? 'Thanks. Anonymous stats are on.' : 'Okay. Nothing will be sent.') } catch (e) {}
}
// ---------------- account ----------------
async function loadMe() {
  try { S.me = await api('/api/me') } catch (e) { S.me = { role: 'guest', limits: {}, used: {} } }
  const me = S.me, admin = me.role === 'admin';
  $('#settingsBtn').classList.toggle('hidden', !admin);
  $('#o_model_wrap').classList.toggle('hidden', !admin);
  $('#src').placeholder = me.local ? 'Paste a YouTube link, or a file path on this computer' : 'Paste a YouTube or video link';
  const acc = $('#account');
  if (me.user) acc.innerHTML = `<button class="avatar" onclick="openAccountMenu(event)" aria-label="Account">${esc((me.user.name || me.user.email)[0].toUpperCase())}</button>`;
  else acc.innerHTML = me.local ? '' : `<button class="btn ghost" onclick="openAuth('login')">Sign in</button><button class="btn primary" onclick="openAuth('signup')">Create account</button>`;
  const q = $('#quota');
  if (me.role === 'guest') {
    const L = me.limits, left = Math.max(0, L.projects - me.used.projects);
    q.innerHTML = `You're using ClipForge as a guest: ${L.projects} video a day, up to ${L.max_minutes} minutes long${left ? '' : ' (used for today)'}. <a onclick="openAuth('signup')">Create a free account</a> for more, and to keep your clips.`;
    q.classList.remove('hidden');
  } else if (me.role === 'user') {
    const L = me.limits;
    q.textContent = `${Math.max(0, L.projects - me.used.projects)} of ${L.projects} videos left today · up to ${L.max_minutes} minutes each`;
    q.classList.remove('hidden');
  } else q.classList.add('hidden');
  if (admin) {
    try {
      const c = await api('/api/config');
      $('#o_min').value = c.min_len; $('#o_max').value = c.max_len; $('#o_n').value = c.max_clips; $('#o_model').value = c.whisper_model;
    } catch (e) {}
    checkHealth();
  } else $('#health').classList.add('hidden');
}
function openAuth(mode = 'login') {
  closeMenu();
  const signup = mode === 'signup';
  $('#modalcard').innerHTML = `
    <h3>${signup ? 'Create your account' : 'Welcome back'}</h3>
    <div class="auth-tabs"><button class="${signup ? '' : 'on'}" onclick="openAuth('login')">Sign in</button><button class="${signup ? 'on' : ''}" onclick="openAuth('signup')">Create account</button></div>
    <form id="authform" class="f" style="gap:12px" onsubmit="submitAuth(event,'${mode}')">
      ${signup ? `<div class="f"><label for="a_name">Name</label><input id="a_name" autocomplete="name" placeholder="What should we call you?"></div>` : ''}
      <div class="f"><label for="a_email">Email</label><input id="a_email" type="email" autocomplete="email" required></div>
      <div class="f"><label for="a_pw">Password</label><input id="a_pw" type="password" autocomplete="${signup ? 'new-password' : 'current-password'}" minlength="8" required placeholder="${signup ? 'At least 8 characters' : ''}"></div>
      <div id="a_err" class="auth-err" role="alert"></div>
      <button class="btn primary wide lg" id="a_go">${signup ? 'Create account' : 'Sign in'}</button>
    </form>
    ${S.me && S.me.role === 'guest' ? `<p class="fine">Anything you made as a guest moves into your account.</p>` : ''}`;
  $('#modal').classList.remove('hidden');
  setTimeout(() => (signup ? $('#a_name') : $('#a_email')).focus(), 30);
}
async function submitAuth(e, mode) {
  e.preventDefault();
  const b = $('#a_go'); b.disabled = true;
  const body = { email: $('#a_email').value, password: $('#a_pw').value, name: mode === 'signup' ? $('#a_name').value : '' };
  try {
    const r = await api('/api/auth/' + mode, { method: 'POST', body });
    closeModal(); toast(mode === 'signup' ? `Account created. Welcome, ${r.user.name}` : `Signed in as ${r.user.name}`);
    await loadMe(); route();
  } catch (err) { $('#a_err').textContent = err.message; b.disabled = false }
}
function placeMenu(ev, html) {
  const m = $('#menu'); m.innerHTML = html; m.classList.remove('hidden');
  const r = ev.currentTarget.getBoundingClientRect();
  m.style.top = (r.bottom + 8) + 'px'; m.style.right = Math.max(8, innerWidth - r.right) + 'px';
  setTimeout(() => document.addEventListener('click', closeMenuOutside), 0);
}
function closeMenuOutside(e) { if (!e.target.closest('#menu')) closeMenu() }
function closeMenu() { $('#menu').classList.add('hidden'); document.removeEventListener('click', closeMenuOutside) }
function openAccountMenu(ev) {
  const me = S.me, u = me.user, L = me.limits, U = me.used, admin = me.role === 'admin';
  const meter = (lab, used, lim) => `<div>${lab}: ${used} of ${lim} today<div class="bar"><i style="width:${Math.min(100, used / lim * 100)}%"></i></div></div>`;
  placeMenu(ev, `<div class="who"><b>${esc(u.name)}</b><span>${esc(u.email)}${admin ? ' · admin' : ''}</span></div>
    ${admin ? '' : `<div class="use">${meter('Videos', U.projects, L.projects)}${meter('Renders', U.renders, L.renders)}</div>`}
    <button onclick="openPassword()">Change password</button>
    <button onclick="signOut()">Sign out</button>`);
}
function openPassword() {
  closeMenu();
  $('#modalcard').innerHTML = `<h3>Change password</h3>
    <form class="f" style="gap:12px" onsubmit="submitPassword(event)">
      <div class="f"><label for="p_old">Current password</label><input id="p_old" type="password" autocomplete="current-password" required></div>
      <div class="f"><label for="p_new">New password</label><input id="p_new" type="password" autocomplete="new-password" minlength="8" required placeholder="At least 8 characters"></div>
      <div id="p_err" class="auth-err" role="alert"></div>
      <div class="actions"><button type="button" class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn primary">Change password</button></div>
    </form><p class="fine">You'll stay signed in here and be signed out everywhere else.</p>`;
  $('#modal').classList.remove('hidden'); setTimeout(() => $('#p_old').focus(), 30);
}
async function submitPassword(e) {
  e.preventDefault();
  try { await api('/api/auth/password', { method: 'POST', body: { old: $('#p_old').value, new: $('#p_new').value } }); closeModal(); toast('Password changed') }
  catch (err) { $('#p_err').textContent = err.message }
}
async function signOut() {
  closeMenu(); await api('/api/auth/logout', { method: 'POST' }).catch(() => {});
  toast('Signed out'); goHome(); await loadMe(); route();
}
async function checkHealth() {
  const el = $('#health');
  try {
    const h = await api('/api/health'); S.health = h;
    const ok = h.ffmpeg && h.libass && h.whisper && h.yt_dlp;
    el.innerHTML = `<i class="${ok ? '' : 'bad'}"></i>${ok ? (h.cuda ? 'Ready · GPU' : 'Ready · CPU') : 'Needs attention'}`;
    el.classList.remove('hidden');
    if (!h.ffmpeg || !h.libass) toast('ffmpeg with libass is missing. Run setup.bat again.', 6000);
  } catch (e) { el.innerHTML = '<i class="bad"></i>Server offline'; el.classList.remove('hidden') }
}
function toggleHealth(ev) {
  const h = S.health || {};
  const row = (n, ok, note) => `<div><i class="${ok ? '' : 'bad'}"></i>${n}${note ? ` <span class="muted">${note}</span>` : ''}</div>`;
  placeMenu(ev, `<div class="sys">${row('Video tools (ffmpeg)', h.ffmpeg)}${row('Burned-in captions', h.libass)}${row('Speech to text', h.whisper)}${row('Link downloads', h.yt_dlp)}${row('GPU', h.cuda, h.cuda ? '' : 'using the CPU')}</div>`);
}
// the timeline strip on the home page: a long video's loudness, with the three best moments marked once on load
function drawWave() {
  const svg = $('#wave'); if (!svg) return;
  let x = 0, out = '', seed = 7;
  const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const hot = [[150, 215, 2], [455, 540, 1], [760, 815, 3]];
  for (let i = 0; i < 250; i++, x += 4) {
    const inHot = hot.some(([a, b]) => x >= a && x <= b);
    const h = (inHot ? 26 : 8) + rnd() * (inHot ? 26 : 22) * (0.6 + 0.4 * Math.sin(i / 9));
    out += `<rect class="${inHot ? 'seg-hl-wv' : 'wv'}" x="${x}" y="${40 - h / 2}" width="2.2" height="${h}" rx="1"/>`;
  }
  out += hot.map(([a, b, n], i) => `<g class="hl" style="--d:${0.35 + i * 0.18}s"><rect class="seg-hl" x="${a - 6}" y="6" width="${b - a + 12}" height="68" rx="8"/></g>`).join('');
  out += `<line class="ph" x1="0" x2="0" y1="0" y2="80"><animate attributeName="x1" from="0" to="1000" dur="2.4s" fill="freeze" calcMode="spline" keySplines=".23 1 .32 1" keyTimes="0;1"/><animate attributeName="x2" from="0" to="1000" dur="2.4s" fill="freeze" calcMode="spline" keySplines=".23 1 .32 1" keyTimes="0;1"/></line>`;
  svg.innerHTML = out;
}
function route() {
  const m = location.hash.match(/^#\/p\/(\w+)/);
  if (m) openProject(m[1]); else showHome();
}
function goHome() { location.hash = '' }

// ---------------- home ----------------
async function showHome() {
  S.pid = null; stopPoll(); pauseVid();
  $('#home').classList.remove('hidden'); $('#project').classList.add('hidden');
  await refreshProjects();
  S.poll = setInterval(refreshProjects, 2000);
}
async function refreshProjects() {
  const el = $('#projects');
  let ps;
  try { ps = await api('/api/projects') } catch (e) { el.innerHTML = `<div class="empty">${esc(e.message)}</div>`; return }
  if (!ps.length) { el.innerHTML = `<div class="empty">Your projects will show up here. Paste a link above to make the first one.</div>`; return }
  const label = { ready: 'Ready', running: 'Working', queued: 'Queued', error: 'Failed' };
  el.innerHTML = ps.map(p => `
    <div class="pcard" tabindex="0" onclick="location.hash='#/p/${p.id}'" onkeydown="if(event.key==='Enter')location.hash='#/p/${p.id}'">
      <div class="cover" style="${p.n_clips ? `background-image:url('/api/projects/${p.id}/thumb/c01.jpg')` : ''}">
        ${p.top_score ? `<span class="score best" style="background:${scoreColor(p.top_score)}">${p.top_score}</span>` : ''}
      </div>
      <button class="x" aria-label="Delete project" onclick="event.stopPropagation();delProject('${p.id}')"><svg viewBox="0 0 16 16" width="14" height="14"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg></button>
      <div class="body">
        <h4 title="${esc(p.title)}">${esc(p.title)}</h4>
        <div class="meta"><span class="badge ${p.status}">${label[p.status] || p.status}</span>
          ${p.duration ? `<span>${fmt(p.duration)}</span>` : ''}${p.n_clips ? `<span>${p.n_clips} clip${p.n_clips === 1 ? '' : 's'}</span>` : ''}</div>
        ${p.status === 'running' || p.status === 'queued' ? `<div class="bar"><i style="width:${(p.progress * 100).toFixed(1)}%"></i></div><div class="muted small">${esc(p.message || '')}</div>` : ''}
        ${p.status === 'error' ? `<div class="small" style="color:var(--bad);margin-top:6px">${esc((p.error || '').slice(0, 140))}</div>` : ''}
      </div>
    </div>`).join('');
}
function opts() {
  return { profile: $('#o_profile').value, focus: ($('#o_focus').value || '').trim(), min_len: +$('#o_min').value, max_len: +$('#o_max').value, max_clips: +$('#o_n').value,
    whisper_model: $('#o_model').value, language: $('#o_lang').value || null };
}
async function startProject() {
  const src = $('#src').value.trim();
  if (!src) { $('#src').focus(); return toast('Paste a link first') }
  try { const p = await api('/api/projects', { method: 'POST', body: { source: src, opts: opts() } }); $('#src').value = ''; loadMe(); location.hash = `#/p/${p.id}` }
  catch (e) { toast(e.message, 6000) }
}
async function uploadFile(inp) {
  const f = inp.files[0]; if (!f) return;
  const fd = new FormData(); fd.append('file', f); fd.append('opts', JSON.stringify(opts()));
  const t = toast('Uploading ' + f.name + '…', 600000);
  try { const p = await api('/api/projects/upload', { method: 'POST', body: fd }); t.remove(); toast('Uploaded'); loadMe(); location.hash = `#/p/${p.id}` }
  catch (e) { t.remove(); toast('Upload failed: ' + e.message, 6000) }
  inp.value = '';
}
async function delProject(id) {
  if (!await confirmBox('Delete this project?', 'Its clips and rendered videos will be removed. This can\'t be undone.')) return;
  await api('/api/projects/' + id, { method: 'DELETE' }); toast('Project deleted'); refreshProjects();
}

// ---------------- project ----------------
function stopPoll() { clearInterval(S.poll); S.poll = null }
async function openProject(pid) {
  stopPoll();
  $('#home').classList.add('hidden'); $('#project').classList.remove('hidden');
  if (S.pid !== pid) { S.pid = pid; S.clip = null; S.project = null; S.track = null; S.fx = null }
  await loadProject();
  S.poll = setInterval(pollProject, 1500);
}
async function loadProject() {
  const p = await api('/api/projects/' + S.pid).catch(e => { toast(e.message); goHome() });
  if (!p) return;
  const firstReady = (!S.project || S.project.status !== 'ready') && p.status === 'ready';
  S.project = p;
  $('#p_title').textContent = p.title;
  $('#p_meta').textContent = [p.duration ? fmt(p.duration) : '', p.clips?.length ? p.clips.length + (p.clips.length === 1 ? ' clip' : ' clips') : '',
    p.timings ? 'analysed in ' + fmt(Object.values(p.timings).reduce((a, b) => a + b, 0)) : ''].filter(Boolean).join(' · ');
  $('#p_meta').title = p.timings ? Object.entries(p.timings).map(([k, v]) => `${k.replace('_', ' ')}: ${v}s`).join('\n') : '';
  if (p.status !== 'ready') {
    $('#p_progress').classList.remove('hidden'); $('#workspace').classList.add('hidden');
    const names = { queued: 'Queued', download: 'Getting the audio', transcribe: 'Transcribing speech', audio: 'Listening for laughs & energy', scenes: 'Finishing the video download', moments: 'Scoring moments' };
    $('#p_stage').textContent = p.status === 'error' ? 'Something went wrong' : (names[p.stage] || p.stage);
    $('#p_bar').style.width = ((p.progress || 0) * 100).toFixed(1) + '%';
    $('#p_msg').textContent = p.message || '';
    const er = $('#p_error');
    if (p.status === 'error') { er.classList.remove('hidden'); er.innerHTML = esc(p.error) + `<br><br><button class="primary" onclick="retry()">Try again</button>` }
    else er.classList.add('hidden');
    return;
  }
  $('#p_progress').classList.add('hidden'); $('#workspace').classList.remove('hidden');
  if (firstReady || !$('#vid').src) {
    const v = $('#vid'); v.src = `/api/projects/${S.pid}/video`;
    S.words = await api(`/api/projects/${S.pid}/words`);
  }
  renderClipList();
  renderRenders();
  if (!S.clip && p.clips.length) selectClip(p.clips[0].id);
  if (p.llm_error) toast('AI re-rank skipped: ' + p.llm_error, 5000);
}
async function pollProject() {
  if (!S.project) return;
  if (S.project.status !== 'ready') return loadProject();
  const js = await api('/api/jobs?pid=' + S.pid).catch(() => []);
  let changed = false;
  js.forEach(j => { const o = S.jobs[j.id]; if (o && o.status !== 'done' && j.status === 'done') changed = true; S.jobs[j.id] = j });
  renderJobs();
  if (changed) { const p = await api('/api/projects/' + S.pid); S.project.renders = p.renders; S.project.clips = p.clips; renderRenders() }
}
async function retry() { await api(`/api/projects/${S.pid}/retry`, { method: 'POST' }); loadProject() }

function renderClipList() {
  const clips = S.project.clips || [];
  $('#cliplist').innerHTML = clips.length ? clips.map(c => `
    <div class="clip ${S.clip && S.clip.id === c.id ? 'on' : ''}" onclick="selectClip('${c.id}')">
      <img loading="lazy" src="/api/projects/${S.pid}/thumb/${c.id}.jpg">
      <div>
        <div class="t"><span class="score" style="background:${scoreColor(c.score)}">${c.score}</span>${esc(c.title)}</div>
        <div class="m">#${c.rank} · ${fmt(c.start)} · ${Math.round(c.duration)}s</div>
        <div class="grades">${Object.entries(c.grades || {}).map(([k, v]) => `<span class="g">${k[0].toUpperCase()}<b>${v}</b></span>`).join('')}</div>
      </div>
    </div>`).join('') : `<div class="empty">No clips found. Try Re-scan with a different length.</div>`;
}

function selectClip(cid) {
  const c = S.project.clips.find(x => x.id === cid); if (!c) return;
  S.clip = c;
  const g = loadGlobal();
  const d = S.options.defaults;
  S.settings = { ...d, ...g, hook_text: c.title, start: c.start, end: c.end, texts: [], ...(c.settings || {}) };
  if (S.settings.hook_mode === 'teaser' && !c.teaser) S.settings.hook_mode = 'natural';
  S.fx = null;
  renderClipList(); renderClipInfo(); renderTab(); applyPreview(); seekClip(0); loadTrack(); loadFx();
}
// timeline (teaser + jump cuts) and zoom plan from the server: identical to what the renderer will do
let fxTimer = null;
function loadFx() {
  clearTimeout(fxTimer);
  fxTimer = setTimeout(async () => {
    const c = S.clip; if (!c) return;
    const s = S.settings;
    try {
      const r = await api(`/api/projects/${S.pid}/clips/${c.id}/fx`, { method: 'POST', body: { start: s.start, end: s.end, hook_mode: s.hook_mode, tighten: s.tighten, zoom: s.zoom } });
      if (S.clip && S.clip.id === c.id) { S.fx = r; tick(); if (S.tab === 'fx') renderTab() }
    } catch (e) {}
  }, 150);
}
function zoomAt(t) {
  const f = S.fx; if (!f) return 1;
  let v = 1, off = 0;
  for (const [a, b] of f.segments) { if (t >= off && t < off + (b - a)) v += f.push * (t - off) / Math.max(1e-6, b - a); off += b - a }
  const ease = x => x * x * (3 - 2 * x);
  for (const e of f.zooms) {
    const d = t - e.t; if (d < 0) continue;
    if (d < e.a) v += e.amp * ease(d / e.a); else if (d < e.a + e.h) v += e.amp; else if (d < e.a + e.h + e.r) v += e.amp * (1 - ease((d - e.a - e.h) / e.r));
  }
  return v;
}

// ---------------- framing (same camera path the renderer uses) ----------------
async function loadTrack() {
  const s = S.settings, c = S.clip; if (!c) return;
  if (s.framing !== 'smart') { $('#trackmsg').textContent = ''; return }
  const a = Math.min(+s.start, c.teaser ? c.teaser.start : 1e9), b = Math.max(+s.end, c.teaser ? c.teaser.end : 0);
  if (S.track && S.track.pid === S.pid && S.track.cid === c.id && S.track.start <= a + 0.05 && S.track.end >= b - 0.05) return;
  const cid = c.id;
  $('#trackmsg').textContent = 'Finding faces & slides for framing...';
  try {
    let r = null;
    for (let i = 0; i < 40 && !r; i++) {          // a long first-time framing can take a while: keep asking
      try { r = await api(`/api/projects/${S.pid}/track?start=${a}&end=${b}`, { timeout: 30000 }) }
      catch (e) { if (!e.timeout) throw e; $('#trackmsg').textContent = 'Still finding faces & slides for framing...' }
      if (!S.clip || S.clip.id !== cid) return;
    }
    if (!r) throw new Error('took too long');
    if (!S.clip || S.clip.id !== cid) return;
    S.track = { ...r, cid, pid: S.pid };
    const sh = (r.plan && r.plan.shots) || [];
    const names = { crop: 'follows the speaker', split: 'split screen for two people', react: 'reaction: clip on top, talking host below', stack: 'facecam on top, game below', screen: 'webcam on top, screen/board below', game: 'steady gameplay crop', fit: 'full frame on slides/text' };
    const used = [...new Set(sh.map(x => x.mode))].map(m => names[m]).filter(Boolean);
    $('#trackmsg').textContent = 'Layout: ' + (used.length ? used.join(' · ') : 'full frame');
  } catch (e) { $('#trackmsg').textContent = 'Framing preview unavailable: ' + e.message }
}
function camAt(plan, t) {
  // same rules as the renderer: go full-frame at the start of a transition, leave it once the transition is done
  const shots = (plan && plan.shots) || [];
  if (!shots.length) return { cx: 0.5, cy: 0.45, mode: 'crop' };
  let k = 0;
  for (let i = 1; i < shots.length; i++) {
    const sh = shots[i], prev = shots[i - 1];
    const at = sh.mode === 'fit' && prev.mode !== 'fit' ? sh.tp : sh.mode !== 'fit' && prev.mode === 'fit' ? sh.t0 + 0.45 : sh.t0;
    if (t >= at) k = i;
  }
  const sh = shots[k], ts = sh.ts;
  const at = arr => {
    if (!arr || ts.length < 2 || arr.length !== ts.length) return arr ? arr[0] : 0.5;
    if (t <= ts[0]) return arr[0];
    if (t >= ts[ts.length - 1]) return arr[arr.length - 1];
    let lo = 0, hi = ts.length - 1;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (ts[m] <= t) lo = m; else hi = m }
    return arr[lo] + (arr[hi] - arr[lo]) * (t - ts[lo]) / Math.max(1e-6, ts[hi] - ts[lo]);
  };
  const v = { mode: sh.mode, cx: at(sh.cx), cy: sh.cy ?? 0.45, fh: sh.fh ?? 0.2 };
  if (sh.cx2) Object.assign(v, { cx2: at(sh.cx2), cy2: sh.cy2 ?? 0.45, fh2: sh.fh2 ?? 0.2 });
  if (sh.act && sh.act.length === ts.length) {
    let i = 0; while (i + 1 < ts.length && ts[i + 1] <= t) i++;
    v.act = sh.act[i];
  }
  if (sh.mode === 'stack') v.cam = sh.cam;
  if (sh.mode === 'react') v.rect = sh.rect;
  if (sh.mode === 'screen') { v.cam = sh.cam; v.content = sh.content }
  const s = S.settings;
  if (v.mode === 'split' && s.two_people === 'follow') {   // cut to whoever is talking
    v.mode = 'crop';
    if (v.act === 1 && v.cx2 !== undefined) { v.cx = v.cx2; v.cy = v.cy2 }
  }
  if (v.mode === 'game' && s.game_view === 'fit') v.mode = 'fit';
  return v;
}
function outTime() {
  const sg = timeline(), t = $('#vid').currentTime; let o = 0;
  for (let i = 0; i < segIdx && i < sg.length; i++) o += sg[i][1] - sg[i][0];
  return o + Math.max(0, t - (sg[segIdx] || sg[0])[0]);
}
// ---- canvas preview: identical maths to render._layout / _box / _fit_frame
function drawBox(ctx, v, dx, dy, dw, dh, cx, cy, hfrac, z, bias) {
  const sw0 = v.videoWidth, sh0 = v.videoHeight, aspect = dw / dh;
  let ch = sh0 * Math.min(1, hfrac) / z, cw = ch * aspect;
  if (cw > sw0 / z) { cw = sw0 / z; ch = cw / aspect }
  const x0 = Math.min(Math.max(0, cx * sw0 - cw / 2), sw0 - cw);
  const y0 = Math.min(Math.max(0, cy * sh0 - ch * bias), sh0 - ch);
  ctx.drawImage(v, x0, y0, cw, ch, dx, dy, dw, dh);
}
function drawFit(ctx, v, W, H, z) {
  const sw0 = v.videoWidth, sh0 = v.videoHeight;
  const sc = Math.max(W / sw0, H / sh0);
  ctx.save();
  ctx.filter = 'blur(' + Math.round(W / 40) + 'px) brightness(0.55)';
  ctx.drawImage(v, (W - sw0 * sc) / 2, (H - sh0 * sc) / 2, sw0 * sc, sh0 * sc);
  ctx.restore();
  const fs = Math.min(W / sw0, H / sh0) * z;
  ctx.drawImage(v, (W - sw0 * fs) / 2, (H - sh0 * fs) / 2, sw0 * fs, sh0 * fs);
}
function applyFraming(t) {
  const s = S.settings, v = $('#vid'), ph = $('#phone'), c = $('#cv');
  const ready = s.framing !== 'smart' || (S.track && S.track.pid === S.pid && S.track.cid === S.clip.id);
  $('#prep').classList.toggle('hidden', ready);   // never show a wrong framing that then jumps
  if (!v.videoWidth) return;
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const W = Math.round(ph.clientWidth * dpr), H = Math.round(ph.clientHeight * dpr);
  if (c.width !== W || c.height !== H) { c.width = W; c.height = H }
  const ctx = c.getContext('2d');
  let view = { mode: s.framing === 'fit' ? 'fit' : 'crop', cx: 0.5, cy: 0.45 };
  if (s.framing === 'smart' && ready) view = camAt(S.track.plan, t);
  const z = zoomAt(outTime());
  let mode = view.mode;
  const vertical = W / H < 0.9, srcRatio = v.videoWidth / v.videoHeight;
  if ((mode === 'split' || mode === 'stack' || mode === 'react') && !vertical) { mode = mode === 'split' ? 'crop' : 'fit'; view.cx = 0.5 }
  if (mode === 'screen' && !vertical) mode = 'fit';
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, W, H);
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  if (mode === 'split') {
    const hp = Math.floor(H / 2);
    drawBox(ctx, v, 0, 0, W, hp, view.cx, view.cy, clamp(view.fh * 3.4, 0.4, 1), z, 0.42);
    drawBox(ctx, v, 0, hp, W, H - hp, view.cx2, view.cy2, clamp(view.fh2 * 3.4, 0.4, 1), z, 0.42);
    ctx.fillStyle = '#0c0c0e';
    ctx.fillRect(0, hp - 2 * dpr, W, 4 * dpr);
  } else if (mode === 'stack') {
    const [x, y, w, h] = view.cam, th = Math.round(H / 3), pa = W / th;
    const needH = (h * v.videoHeight) * pa >= w * v.videoWidth ? h : (w * v.videoWidth / pa) / v.videoHeight;
    drawBox(ctx, v, 0, 0, W, th, x + w / 2, y + h / 2, needH, 1, 0.5);
    drawBox(ctx, v, 0, th, W, H - th, 0.5, 0.5, 1, z, 0.5);
    ctx.fillStyle = '#0c0c0e';
    ctx.fillRect(0, th - 2 * dpr, W, 4 * dpr);
  } else if (mode === 'screen') {
    // webcam on top (sized to its shape), the board / screen it sits beside below
    let [x, y, w, h] = view.cam; x += 0.012; y += 0.02; w -= 0.024; h -= 0.04;
    const sw0 = v.videoWidth, sh0 = v.videoHeight;
    const th = Math.round(H * clamp((W / ((w * sw0) / (h * sh0))) / H, 0.25, 0.4)), pa = W / th;
    const needH = (h * sh0) * pa >= w * sw0 ? h : (w * sw0 / pa) / sh0;
    drawBox(ctx, v, 0, 0, W, th, x + w / 2, y + h / 2, needH, 1, 0.5);
    const [cx0, cy0, cw0, ch0] = view.content, bh = H - th;
    const sx = cx0 * sw0, sy = cy0 * sh0, sw = Math.max(2, cw0 * sw0), sh = Math.max(2, ch0 * sh0);
    ctx.save(); ctx.beginPath(); ctx.rect(0, th, W, bh); ctx.clip();
    const cov = Math.max(W / sw, bh / sh);
    ctx.filter = 'blur(' + Math.round(W / 40) + 'px) brightness(0.55)';
    ctx.drawImage(v, sx, sy, sw, sh, (W - sw * cov) / 2, th + (bh - sh * cov) / 2, sw * cov, sh * cov);
    ctx.filter = 'none';
    const fs = Math.min(W / sw, bh / sh) * z;
    ctx.drawImage(v, sx, sy, sw, sh, (W - sw * fs) / 2, th + (sh * fs <= bh ? 0 : (bh - sh * fs) / 2), sw * fs, sh * fs);
    ctx.restore();
    ctx.fillStyle = '#0c0c0e'; ctx.fillRect(0, th - 2 * dpr, W, 4 * dpr);
  } else if (mode === 'react') {
    // the clip being watched on top, the talking host below
    const [x, y, w, h] = view.rect, th = Math.round(H * 0.58);
    const sx = x * v.videoWidth, sy = y * v.videoHeight, sw = w * v.videoWidth, sh = h * v.videoHeight;
    ctx.save(); ctx.beginPath(); ctx.rect(0, 0, W, th); ctx.clip();
    const cov = Math.max(W / sw, th / sh);
    ctx.filter = 'blur(' + Math.round(W / 40) + 'px) brightness(0.55)';
    ctx.drawImage(v, sx, sy, sw, sh, (W - sw * cov) / 2, (th - sh * cov) / 2, sw * cov, sh * cov);
    ctx.filter = 'none';
    const fs = Math.min(W / sw, th / sh);
    ctx.drawImage(v, sx, sy, sw, sh, (W - sw * fs) / 2, (th - sh * fs) / 2, sw * fs, sh * fs);
    ctx.restore();
    const sp = view.act === 1 && view.cx2 !== undefined ? [view.cx2, view.cy2, view.fh2] : [view.cx, view.cy, view.fh];
    drawBox(ctx, v, 0, th, W, H - th, sp[0], sp[1], clamp(sp[2] * 2.3, 0.3, 1), z, 0.42);
    ctx.fillStyle = '#0c0c0e'; ctx.fillRect(0, th - 2 * dpr, W, 4 * dpr);
  } else if (mode === 'game') {
    drawBox(ctx, v, 0, 0, W, H, 0.5, 0.5, 1, z, 0.5);
  } else if (mode === 'fit' && Math.abs(W / H - srcRatio) > 0.05) {
    drawFit(ctx, v, W, H, z);
  } else {
    drawBox(ctx, v, 0, 0, W, H, view.cx, view.cy ?? 0.45, 1, z, 0.42);
  }
}

function renderClipInfo() {
  const c = S.clip;
  const parts = c.parts || {};
  const lab = { hook: 'Hook', flow: 'Flow', value: 'Value', pace: 'Pace', trend: 'Trend' };
  $('#clipinfo').innerHTML = `
    <div class="row" style="justify-content:space-between"><h3><span class="score" style="background:${scoreColor(c.score)}">${c.score}</span> Clip #${c.rank}</h3>
    <span class="muted small">${fmt(c.start)} – ${fmt(c.end)} · ${Math.round(c.duration)}s</span></div>
    ${Object.entries(parts).map(([k, v]) => `<div class="meter"><span>${lab[k] || k}</span><div class="bar"><i style="width:${Math.round(v * 100)}%;background:${scoreColor(v * 100 + 15)}"></i></div><b>${(c.grades || {})[k] || ''}</b></div>`).join('')}
    ${c.llm ? `<div class="muted small">AI editor: hook ${c.llm.hook}/10 · value ${c.llm.value}/10 · trend ${c.llm.trend}/10</div>` : ''}
    <div class="reasons">${(c.reasons || []).map(r => `<span>${esc(r)}</span>`).join('')}</div>
    ${c.post ? `<div class="post"><div class="row" style="justify-content:space-between"><b class="small">Post caption</b><button class="ghost sm" onclick="copyPost()">Copy caption + hashtags</button></div>
      <div class="muted small" style="white-space:pre-wrap">${esc(c.post.caption)}</div><div class="small" style="color:var(--acc)">${esc(c.post.hashtags)}</div></div>` : ''}
    <div class="tx">${esc(c.text || '(no speech)')}</div>`;
}

// ---------------- controls ----------------
document.addEventListener('click', e => {
  const b = e.target.closest('#tabs button'); if (!b) return;
  S.tab = b.dataset.t; document.querySelectorAll('#tabs button').forEach(x => x.classList.toggle('on', x === b)); renderTab();
});
function set(k, v, rerender = true) { S.settings[k] = v; if (GLOBAL_KEYS.includes(k)) saveGlobal(); applyPreview(); if (rerender) renderTab(); if (['framing', 'start', 'end', 'hook_mode'].includes(k)) loadTrack(); if (['start', 'end', 'hook_mode', 'tighten', 'zoom'].includes(k)) loadFx() }
const seg = (k, items) => `<div class="seg">${items.map(([v, l]) => `<button class="${S.settings[k] == v ? 'on' : ''}" onclick='set("${k}", ${JSON.stringify(v)})'>${l}</button>`).join('')}</div>`;
const tog = (k, l) => `<label class="toggle"><input type="checkbox" ${S.settings[k] ? 'checked' : ''} onchange="set('${k}', this.checked)"> ${l}</label>`;
const rng = (k, l, min, max, step) => `<div class="range"><span>${l}</span><input type="range" min="${min}" max="${max}" step="${step}" value="${S.settings[k]}" oninput="set('${k}', +this.value, false); this.nextElementSibling.textContent=(+this.value).toFixed(2)"><span class="mono">${(+S.settings[k]).toFixed(2)}</span></div>`;

function renderTab() {
  const s = S.settings, c = S.clip, o = S.options, b = $('#tabbody');
  if (!c) { b.innerHTML = ''; return }
  if (S.tab === 'hook') {
    b.innerHTML = `
      ${tog('hook_on', 'Show a hook title at the top of the video')}
      <div class="${s.hook_on ? '' : 'dim'}">
      <div class="f"><label>Hook text</label>
        <textarea id="hooktxt" oninput="set('hook_text', this.value, false)">${esc(s.hook_text || '')}</textarea>
        <div class="chips">${(c.hook_suggestions || []).map(h => `<button class="chip ${h === s.hook_text ? 'on' : ''}" onclick='set("hook_text", ${JSON.stringify(h)})'>${esc(h)}</button>`).join('')}
          <button class="chip" onclick="set('hook_text','')">No hook text</button></div></div>
      <div class="f"><label>Hook style</label><div class="tiles">${Object.entries(o.hook_styles).map(([k, v]) => `
        <div class="tile ${s.hook_style === k ? 'on' : ''}" onclick="set('hook_style','${k}')"><span class="sample" style="font-family:'${v.font}';background:${v.box ? '#' + v.box : 'none'};color:#${v.text};padding:2px 6px;${v.box ? '' : '-webkit-text-stroke:1px #000'}">HOOK</span><small>${v.label}</small></div>`).join('')}</div></div>
      <div class="f"><label>Show hook for</label>${seg('hook_duration', [[2, '2s'], [3.5, '3.5s'], [5, '5s'], [0, 'Whole clip']])}</div>
      </div>
      <div class="f"><label>Opening</label>${seg('hook_mode', [['natural', 'Natural start'], ['teaser', 'Tease the best moment first']])}
        <span class="muted small">${c.teaser ? `Teaser flashes ${fmt(c.teaser.start)}–${fmt(c.teaser.end)} (the peak) before the clip starts, then cuts back.` : 'No clear peak moment in this clip.'}</span></div>
      ${(c.alt_starts || []).length > 1 ? `<div class="f"><label>Start on a stronger line</label>${c.alt_starts.map(a => `
        <div class="alt" onclick="set('start', ${a.start}); seekClip(0)"><b>${Math.round(a.hook * 100)}</b><span>${esc(a.text)}</span></div>`).join('')}
        <span class="muted small">Number = hook strength. Clicking moves the clip start to that sentence.</span></div>` : ''}`;
  } else if (S.tab === 'cap') {
    b.innerHTML = `
      ${tog('captions', 'Show captions')}
      <div class="f"><label>Style</label><div class="tiles">${Object.entries(o.caption_styles).map(([k, v]) => `
        <div class="tile ${s.caption_style === k ? 'on' : ''}" onclick="set('caption_style','${k}')">
          <span class="sample" style="font-family:'${v.font}';color:#${v.color};-webkit-text-stroke:${v.box ? 0 : 1}px #000;${v.box ? 'background:#000;padding:2px 5px' : ''}">${v.upper ? 'THIS IS' : 'This is'} <span style="color:#${v.highlight || v.color}">${v.upper ? 'WILD' : 'wild'}</span></span><small>${v.label}</small></div>`).join('')}</div></div>
      <div class="f"><label>Position</label>${seg('caption_position', [['top', 'Top'], ['middle', 'Middle'], ['bottom', 'Lower third']])}</div>
      ${rng('caption_size', 'Size', 0.6, 1.5, 0.05)}
      <div class="f"><label>Words per caption</label>${seg('caption_words', [[null, 'Auto'], [1, '1'], [2, '2'], [3, '3'], [4, '4'], [6, '6']])}</div>
      <div class="f"><label>Highlight colour</label><div class="row"><input type="color" value="#${(s.highlight_color || o.caption_styles[s.caption_style].highlight || 'FFE600').replace('#', '')}" oninput="set('highlight_color', this.value.slice(1), false)">
        <button class="ghost sm" onclick="set('highlight_color', null)">Style default</button></div></div>`;
  } else if (S.tab === 'fmt') {
    b.innerHTML = `
      <div class="f"><label>Screen size</label>${seg('aspect', [['9:16', '9:16 Phone'], ['4:5', '4:5 Feed'], ['1:1', '1:1'], ['16:9', '16:9 Wide']])}
        <span class="muted small">9:16 fills a phone screen (TikTok, Reels, Shorts).</span></div>
      <div class="f"><label>Framing</label>${seg('framing', [['smart', 'Auto'], ['fit', 'Fit + blur'], ['center', 'Center crop']])}
        <span class="muted small">Auto follows the speaker's face like a camera operator and switches to the full frame for slides, scripture, posts and split screens. Fit + blur always shows the whole frame.</span></div>
      <div class="f"><label>Two people side by side</label>${seg('two_people', [['split', 'Split screen'], ['follow', 'Follow who is talking']])}
        <span class="muted small">Follow cuts to whoever is talking (lip movement matched to the words), like a multi-camera edit.</span></div>
      <div class="f"><label>Gameplay without a facecam</label>${seg('game_view', [['crop', 'Steady crop'], ['fit', 'Full width']])}
        <span class="muted small">Gaming layouts apply when the content type is Gaming (auto-detected from the title, or set it in Re-scan).</span></div>
      <div class="f"><label>Quality</label>${seg('quality', [['1080', '1080p (best)'], ['720', '720p (fast)']])}</div>`;
  } else if (S.tab === 'fx') {
    b.innerHTML = `
      <div class="f"><label>Zoom</label>${seg('zoom', [['off', 'Off'], ['subtle', 'Subtle'], ['smooth', 'Smooth'], ['punchy', 'Punchy']])}
        <span class="muted small">The camera eases in on moments like "Do you see?", "Listen…", laughs and big emphasis, holds, then eases back. Punchy snaps in quickly. ${S.fx ? `<b>${S.fx.zooms.length} zoom${S.fx.zooms.length === 1 ? '' : 's'} in this clip.</b>` : ''}</span></div>
      <div class="f"><label>Tighten</label>${tog('tighten', 'Remove pauses and "um / uh" (jump cuts)')}
        <span class="muted small">Laughter and applause are never cut. ${S.fx && s.tighten ? `<b>${S.fx.segments.length - (S.fx.teaser ? 1 : 0)} pieces, ${Math.round(S.fx.total)}s total.</b>` : ''}</span></div>
      <div class="f"><label>Audio</label>${tog('clean_audio', 'Clean audio (reduce background noise and hum)')}</div>
      <div class="f"><label>Logo / watermark</label>
        <select onchange="set('logo', this.value)"><option value="">None</option>${(S.options.logos || []).map(m => `<option ${s.logo === m ? 'selected' : ''}>${esc(m)}</option>`).join('')}</select>
        ${s.logo ? seg('logo_pos', [['tl', 'Top left'], ['tr', 'Top right'], ['bl', 'Bottom left'], ['br', 'Bottom right']]) + rng('logo_size', 'Size', 0.08, 0.35, 0.01) : ''}
        <span class="muted small">Put PNG logos (transparent background works best) in <span class="mono">${esc(S.options.brand_dir || 'brand')}</span> and reload.</span></div>
      <div class="f"><label>Sound effects</label>${seg('sfx', [['off', 'Off'], ['subtle', 'Subtle'], ['bold', 'Bold']])}
        <span class="muted small">A soft whoosh on each zoom punch and on the teaser cut.</span></div>
      <div class="f"><label>Background music</label>
        <select onchange="set('music', this.value)"><option value="">None</option>${(S.options.music || []).map(m => `<option ${s.music === m ? 'selected' : ''}>${esc(m)}</option>`).join('')}</select>
        ${s.music ? rng('music_volume', 'Volume', 0.05, 0.6, 0.01) : ''}
        <span class="muted small">Drop royalty-free tracks into <span class="mono">${esc(S.options.music_dir || 'music')}</span> and reload. Music ducks automatically under speech.</span></div>
      <div class="f"><label>Progress bar</label><div class="row">${tog('progress_bar', 'Show')}<input type="color" value="#${s.progress_color}" oninput="set('progress_color', this.value.slice(1), false)"></div></div>
      <div class="f"><label>Text overlays</label>
        ${(s.texts || []).map((t, i) => `<div class="txrow">
          <input value="${esc(t.text)}" placeholder="Text" oninput="setText(${i},'text',this.value)">
          <input type="number" step="0.5" value="${t.start}" title="start (s)" oninput="setText(${i},'start',+this.value)">
          <input type="number" step="0.5" value="${t.end}" title="end (s)" oninput="setText(${i},'end',+this.value)">
          <button class="ghost sm" onclick="delText(${i})">✕</button>
          <select onchange="setText(${i},'position',this.value)">${['top', 'center', 'bottom'].map(p => `<option ${t.position === p ? 'selected' : ''}>${p}</option>`).join('')}</select>
          <input type="color" value="#${t.color || 'FFFFFF'}" oninput="setText(${i},'color',this.value.slice(1))">
        </div>`).join('')}
        <button class="ghost" onclick="addText()">+ Add text</button>
        <span class="muted small">Times are seconds from the start of the short.</span></div>`;
  } else if (S.tab === 'color') {
    b.innerHTML = `
      <div class="f"><label>Look</label><div class="tiles">${Object.entries(o.grades).map(([k, l]) => `
        <div class="tile ${s.grade === k ? 'on' : ''}" onclick="set('grade','${k}')"><span style="width:100%;height:26px;border-radius:6px;background:linear-gradient(90deg,#c97b4a,#5a8fbf);filter:${cssGrade(k)}"></span><small>${l}</small></div>`).join('')}</div></div>
      ${rng('brightness', 'Brightness', -0.2, 0.2, 0.01)}${rng('contrast', 'Contrast', 0.7, 1.4, 0.01)}
      ${rng('saturation', 'Saturation', 0, 2, 0.01)}${rng('warmth', 'Warmth', -1, 1, 0.05)}
      <button class="ghost sm" onclick="Object.assign(S.settings,{brightness:0,contrast:1,saturation:1,warmth:0});saveGlobal();applyPreview();renderTab()">Reset sliders</button>`;
  } else if (S.tab === 'trim') {
    const dur = (s.end - s.start);
    b.innerHTML = `
      <div class="f"><label>Start</label><div class="row"><button class="ghost sm" onclick="nudge('start',-0.5)">−0.5s</button><input type="number" step="0.1" value="${(+s.start).toFixed(2)}" onchange="set('start', +this.value)"><button class="ghost sm" onclick="nudge('start',0.5)">+0.5s</button><button class="ghost sm" onclick="setFromPlayhead('start')">Set to playhead</button></div></div>
      <div class="f"><label>End</label><div class="row"><button class="ghost sm" onclick="nudge('end',-0.5)">−0.5s</button><input type="number" step="0.1" value="${(+s.end).toFixed(2)}" onchange="set('end', +this.value)"><button class="ghost sm" onclick="nudge('end',0.5)">+0.5s</button><button class="ghost sm" onclick="setFromPlayhead('end')">Set to playhead</button></div></div>
      <div class="muted">Length: <b>${dur.toFixed(1)}s</b></div>
      <button class="ghost" onclick="set('start', S.clip.start); set('end', S.clip.end)">Reset to suggested cut</button>`;
  }
}
function nudge(k, d) { set(k, Math.max(0, +(S.settings[k] + d).toFixed(2))); if (k === 'start') seekClip(0) }
function setFromPlayhead(k) { set(k, +$('#vid').currentTime.toFixed(2)) }
function addText() { S.settings.texts = [...(S.settings.texts || []), { text: 'WAIT FOR IT', start: 0.5, end: 3, position: 'center', color: 'FFE600' }]; renderTab(); applyPreview() }
function delText(i) { S.settings.texts.splice(i, 1); renderTab(); applyPreview() }
function setText(i, k, v) { S.settings.texts[i][k] = v; applyPreview() }

// ---------------- live preview ----------------
function cssGrade(k) {
  return ({ none: 'none', vibrant: 'saturate(1.3) contrast(1.06)', cinematic: 'contrast(1.1) saturate(1.05) sepia(.12) hue-rotate(-8deg)',
    warm: 'sepia(.22) saturate(1.18) contrast(1.03)', cool: 'hue-rotate(8deg) saturate(1.05) brightness(1.02)',
    moody: 'contrast(1.16) saturate(.78) brightness(.93)', bright: 'brightness(1.08) saturate(1.1)',
    film: 'sepia(.15) contrast(1.04) saturate(.88)', bw: 'grayscale(1) contrast(1.22)' })[k] || 'none';
}
function applyPreview() {
  const s = S.settings; if (!S.clip) return;
  const ph = $('#phone');
  ph.className = 'phone ' + ({ '9:16': 'r916', '4:5': 'r45', '1:1': 'r11', '16:9': 'r169', '3:4': 'r34' }[s.aspect] || 'r916') + (s.framing === 'fit' ? ' fit' : '');
  let f = cssGrade(s.grade);
  f = (f === 'none' ? '' : f) + ` brightness(${1 + s.brightness * 1.5}) contrast(${s.contrast}) saturate(${s.saturation})` + (s.warmth > 0 ? ` sepia(${s.warmth * 0.35})` : s.warmth < 0 ? ` hue-rotate(${s.warmth * -12}deg)` : '');
  $('#cv').style.filter = f;
  // hook
  const hs = S.options.hook_styles[s.hook_style] || {};
  const hk = $('#ov_hook');
  hk.innerHTML = s.hook_on && s.hook_text ? `<span style="font-family:'${hs.font}';background:${hs.box ? '#' + hs.box : 'transparent'};color:#${hs.text};${hs.box ? '' : '-webkit-text-stroke:.5cqw #000;paint-order:stroke fill'}">${esc(s.hook_text)}</span>` : '';
  $('#ov_bar i').style.background = '#' + s.progress_color;
  $('#ov_bar').style.display = s.progress_bar ? 'block' : 'none';
  const cap = $('#ov_cap'); cap.className = 'ov-cap ' + (s.caption_position === 'bottom' ? '' : s.caption_position);
  tick();
}
// output timeline: [teaser?] + main
function timeline() {
  const s = S.settings, c = S.clip; const segs = [];
  if (S.fx && S.fx.segments && S.fx.segments.length) return S.fx.segments;
  if (s.hook_mode === 'teaser' && c.teaser) segs.push([c.teaser.start, c.teaser.end]);
  segs.push([+s.start, +s.end]); return segs;
}
let segIdx = 0;
function seekClip(t0) { const v = $('#vid'); segIdx = 0; const sg = timeline(); v.currentTime = sg[0][0] + (t0 || 0); syncBg(); tick() }
function syncBg() {}   // (the blurred background is drawn from the same video now)
function togglePlay() { const v = $('#vid'); if (v.paused) { const sg = timeline(); if (v.currentTime < sg[0][0] || v.currentTime > sg[sg.length - 1][1]) seekClip(0); v.play() } else pauseVid() }
function pauseVid() { const v = $('#vid'); if (!v) return; v.pause() }
function chunkWords(ws, maxw) {
  const out = []; let cur = [];
  ws.forEach(w => {
    if (cur.length) {
      const prev = cur[cur.length - 1], gap = w.start - prev.end, dur = w.end - cur[0].start;
      if (cur.length >= maxw || gap > 0.45 || /[.!?…]$/.test(prev.text) || (/[,;:]$/.test(prev.text) && cur.length >= 2) || dur > 1.9) { out.push(cur); cur = [] }
    }
    cur.push(w);
  });
  if (cur.length) out.push(cur); return out;
}
let lastSrcT = -1;
function tick() {
  const v = $('#vid'), s = S.settings, c = S.clip; if (!c) return;
  const sg = timeline(); const t = v.currentTime;
  if (!v.paused) {
    const [a, b] = sg[segIdx] || sg[0];
    if (t >= b - 0.03) { if (segIdx + 1 < sg.length) { segIdx++; v.currentTime = sg[segIdx][0]; syncBg() } else { pauseVid(); segIdx = 0; v.currentTime = sg[0][0] } }
  }
  let outT = 0; for (let i = 0; i < segIdx; i++) outT += sg[i][1] - sg[i][0];
  outT += Math.max(0, t - sg[segIdx][0]);
  const total = sg.reduce((a, [x, y]) => a + y - x, 0);
  $('#pv_time').textContent = `${fmt(outT)} / ${fmt(total)}`;
  $('#ov_bar i').style.width = Math.min(100, outT / total * 100) + '%';
  $('#ov_hook').style.opacity = (!s.hook_duration || outT < s.hook_duration) ? 1 : 0;
  $('#playbtn').style.display = v.paused ? 'block' : 'none'; $('#pp').textContent = v.paused ? 'Play' : 'Pause';
  // captions
  const st = S.options.caption_styles[s.caption_style] || {};
  const cap = $('#ov_cap');
  if (!s.captions) { cap.innerHTML = '' } else {
    const [a, b] = sg[segIdx];
    const ws = S.words.filter(w => w.start >= a - 0.05 && w.start < b);
    const maxw = s.caption_words || ({ bold_pop: 3, neon: 3, comic: 3, boxed: 4, karaoke: 4, clean: 6 }[s.caption_style] || 3);
    const chunks = chunkWords(ws, maxw);
    const ch = chunks.find((k, i) => t >= k[0].start - 0.02 && t < (chunks[i + 1] ? chunks[i + 1][0].start : k[k.length - 1].end + 0.25));
    if (!ch) cap.innerHTML = ''; else {
      const sizeBase = ({ bold_pop: 8.6, neon: 9.8, comic: 8.2, boxed: 10, karaoke: 7.6, clean: 5.6 }[s.caption_style] || 8.6) * s.caption_size;
      const unit = s.aspect === '16:9' ? 'cqh' : 'cqw';
      const hl = '#' + (s.highlight_color || st.highlight || st.color);
      cap.innerHTML = `<div style="font-family:'${st.font}';font-size:${sizeBase}${unit};color:#${st.color};${st.box ? 'background:#000;display:inline-block;padding:.05em .25em' : '-webkit-text-stroke:.7cqw #000;paint-order:stroke fill'}">` +
        ch.map(w => { const on = t >= w.start && t < w.end + 0.05; let txt = st.upper ? w.text.toUpperCase().replace(/[,.;:]+$/, '') : w.text;
          const col = s.caption_style === 'karaoke' ? (t >= w.start ? '#fff' : '#9a9a9a') : (on && st.highlight ? hl : '');
          return `<span class="w" style="${col ? 'color:' + col + ';' : ''}${on && st.highlight && s.caption_style !== 'karaoke' ? 'transform:scale(1.08)' : ''}">${esc(txt)}</span>` }).join('') + '</div>';
    }
  }
  // text overlays
  $('#ov_texts').innerHTML = (s.texts || []).filter(x => x.text && outT >= x.start && outT < x.end).map(x =>
    `<div class="ov-text" style="color:#${x.color || 'fff'};${x.position === 'top' ? 'top:20%' : x.position === 'bottom' ? 'bottom:20%' : 'top:50%;transform:translateY(-50%)'}">${esc(x.text)}</div>`).join('');
  if (Math.abs(t - lastSrcT) > 0.5) syncBg(); lastSrcT = t;
}
setInterval(() => { if (S.clip && !$('#project').classList.contains('hidden')) tick() }, 50);
(function frameLoop() {  // framing every display frame, so pans are smooth in the preview too
  try { if (S.clip && !$('#project').classList.contains('hidden')) applyFraming($('#vid').currentTime) } catch (e) {}
  requestAnimationFrame(frameLoop);
})();

// ---------------- rendering ----------------
function cleanSettings() { const s = { ...S.settings }; s.texts = (s.texts || []).filter(t => t.text); return s }
async function renderClip() {
  if (!S.clip) return;
  try { const j = await api(`/api/projects/${S.pid}/clips/${S.clip.id}/render`, { method: 'POST', body: { settings: cleanSettings() } }); S.jobs[j.id] = j; renderJobs(); toast('Rendering clip #' + S.clip.rank) }
  catch (e) { toast(e.message) }
}
async function renderTop() {
  const n = +$('#topn').value || 5; const s = cleanSettings();
  delete s.start; delete s.end; delete s.hook_text; delete s.texts;
  try { const js = await api(`/api/projects/${S.pid}/render_all`, { method: 'POST', body: { settings: s, top: n } }); js.forEach(j => S.jobs[j.id] = j); renderJobs(); toast(`Rendering the top ${n} clips`) }
  catch (e) { toast(e.message) }
}
function renderJobs() {
  const js = Object.values(S.jobs).filter(j => j.pid === S.pid && (j.status !== 'done' || Date.now() / 1000 - j.created < 8)).sort((a, b) => a.created - b.created);
  $('#jobs').innerHTML = js.map(j => {
    const c = (S.project.clips || []).find(x => x.id === j.cid);
    return `<div class="job ${j.status === 'error' ? 'err' : ''}">#${c ? c.rank : '?'} · ${esc(j.status === 'error' ? 'Failed: ' + j.message : j.message)}${j.status !== 'error' ? `<div class="bar"><i style="width:${(j.progress * 100).toFixed(0)}%"></i></div>` : ''}</div>`;
  }).join('');
}
function renderRenders() {
  const rs = S.project.renders || [];
  $('#renders').innerHTML = rs.length ? rs.map(r => {
    const u = `/api/projects/${S.pid}/renders/${encodeURIComponent(r.name)}`;
    return `<div class="rend"><video src="${u}#t=0.5" preload="metadata" muted onclick="openRender('${u}')"></video>
      <div><div class="n">${esc(r.name)}</div><div class="muted small">${(r.size / 1e6).toFixed(1)} MB</div>
      <div class="a"><a class="dl" href="${u}?download=1">Download</a><button onclick="openRender('${u}')">Watch</button>${r.srt ? `<a href="/api/projects/${S.pid}/renders/${encodeURIComponent(r.srt)}">SRT</a>` : ''}${S.me && S.me.local ? `<button onclick="reveal('${encodeURIComponent(r.name)}')">Show in folder</button>` : ''}</div></div></div>`;
  }).join('') : '<div class="muted small">Renders show up here.</div>';
}
function openRender(u) {
  pauseVid();
  $('#modalcard').innerHTML = `<video src="${u}" controls autoplay style="max-height:78vh;width:100%;border-radius:10px;background:#000"></video>
    <div class="actions"><button class="btn ghost" onclick="closeModal()">Close</button><a class="btn primary" style="text-decoration:none" href="${u}?download=1">Download</a></div>`;
  $('#modal').classList.remove('hidden');
}
async function reveal(n) { const r = await api(`/api/projects/${S.pid}/renders/${n}/reveal`, { method: 'POST' }); toast(r.path, 5000) }
function closeModal() { $('#modal').classList.add('hidden'); $('#modalcard').innerHTML = '' }
document.addEventListener('keydown', e => { if (e.key === 'Escape') { closeMenu(); if (!$('#modal').classList.contains('hidden')) closeModal() } });

// ---------------- modals ----------------
function openRescan() {
  const o = S.project.opts || {};
  $('#modalcard').innerHTML = `<h3>Re-scan for clips</h3><p class="muted">Uses the saved transcript and audio, so this is quick.</p>
    <div class="adv-grid" style="grid-template-columns:1fr 1fr">
      <label>Min length (s)<input id="r_min" type="number" value="${o.min_len || 15}"></label>
      <label>Max length (s)<input id="r_max" type="number" value="${o.max_len || 60}"></label>
      <label>Max clips<input id="r_n" type="number" value="${o.max_clips || 20}"></label>
      <label>Content type<select id="r_profile">${[['auto', 'Auto-detect'], ['general', 'General'], ['podcast', 'Podcast / interview'], ['sermon', 'Sermon / church'], ['gaming', 'Gaming']].map(([v, l]) => `<option value="${v}" ${(o.profile || 'auto') === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
    <p class="muted small">Detected for this video: <b>${esc(S.project.profile || 'general')}</b></p>
    <div class="f"><label>Find moments about (optional)</label><input id="r_focus" value="${esc(o.focus || '')}" placeholder="e.g. faith, marriage, money, healing"></div>
    <div class="actions"><button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn primary" onclick="doRescan()">Re-scan</button></div>`;
  $('#modal').classList.remove('hidden');
}
async function doRescan() {
  const body = { min_len: +$('#r_min').value, max_len: +$('#r_max').value, max_clips: +$('#r_n').value, profile: $('#r_profile').value, focus: $('#r_focus').value.trim() };
  const before = (S.project.clips || []).map(c => c.start + '-' + c.end).join();
  $('#modalcard').innerHTML = `<h3>Re-scanning...</h3><div class="bar"><i class="indet"></i></div>
    <p class="muted">Scoring every moment again${body.focus ? ` with a focus on <b>${esc(body.focus)}</b>` : ''}${body.profile === 'sermon' ? ' in sermon mode' : ''}. This uses the saved transcript, so it usually takes a few seconds (longer with the AI editor on).</p>`;
  const btn = document.querySelector('.proj-head button[onclick="openRescan()"]'); if (btn) { btn.disabled = true; btn.textContent = 'Re-scanning...' }
  try {
    const r = await api(`/api/projects/${S.pid}/rescan`, { method: 'POST', body });
    S.clip = null; S.track = null; await loadProject();
    const after = (r.clips || []).map(c => c.start + '-' + c.end).join();
    const top = (r.clips || [])[0];
    $('#modalcard').innerHTML = `<h3>Re-scan finished</h3>
      <p>Found <b>${r.clips.length} clips</b> in ${r.seconds}s${top ? `. Best: <b>${top.score}</b> “${esc(top.title)}”` : ''}.</p>
      <p class="muted">${before === after ? 'Same moments as before (scores and titles may have changed).' : 'The clip list has been updated.'} Framing for the new clips is being prepared in the background.</p>
      <div class="actions"><button class="btn primary" onclick="closeModal()">Done</button></div>`;
  } catch (e) { $('#modalcard').innerHTML = `<h3>Re-scan failed</h3><p class="error">${esc(e.message)}</p><div class="actions"><button class="btn ghost" onclick="closeModal()">Close</button></div>` }
  if (btn) { btn.disabled = false; btn.textContent = 'Re-scan' }
}
function copyPost() {
  const c = S.clip; if (!c || !c.post) return;
  const txt = `${(S.settings.hook_on && S.settings.hook_text) || c.post.caption}\n\n${c.post.hashtags}`;
  navigator.clipboard.writeText(c.post.caption + '\n\n' + c.post.hashtags).then(() => toast('Caption copied'), () => toast('Could not copy'));
}
async function openSettings() {
  const c = await api('/api/config'); const h = await api('/api/health').catch(() => ({ ollama: [] }));
  const l = c.llm || {};
  $('#modalcard').innerHTML = `<h3>Settings</h3>
    <div class="f"><label>AI editor (optional second opinion + punchier hook titles)</label>
      <select id="s_prov">${[['none', 'Off (built-in scoring only)'], ['ollama', 'Ollama (local, free)'], ['anthropic', 'Anthropic (Claude API key)'], ['openai', 'OpenAI (API key)']].map(([v, t]) => `<option value="${v}" ${l.provider === v ? 'selected' : ''}>${t}</option>`).join('')}</select></div>
    <div class="f"><label>Model</label><input id="s_model" value="${esc(l.model || '')}" placeholder="${h.ollama && h.ollama.length ? 'Ollama models: ' + h.ollama.join(', ') : 'e.g. llama3.1 / claude-haiku-5-5 / gpt-4o-mini'}"></div>
    <div class="f"><label>Anthropic API key</label><input id="s_ak" type="password" value="${esc(l.anthropic_key || '')}"></div>
    <div class="f"><label>OpenAI API key</label><input id="s_ok" type="password" value="${esc(l.openai_key || '')}"></div>
    <span class="fine">${S.me && S.me.local ? 'Keys are stored only on this computer.' : 'Keys are stored on the server. Only the admin can see this page.'}</span>
    <div class="f"><label>Laughter detector</label><label class="toggle"><input id="s_yam" type="checkbox" ${c.use_yamnet ? 'checked' : ''}> Use the AI sound classifier (YAMNet, downloads 4 MB once)</label></div>
    <div class="f"><label>Use cookies from browser (only if YouTube asks you to sign in)</label>
      <select id="s_ck">${['', 'firefox', 'edge', 'chrome', 'brave', 'opera'].map(b => `<option value="${b}" ${c.cookies_browser === b ? 'selected' : ''}>${b || 'Off'}</option>`).join('')}</select></div>
    <div id="s_gpu"></div>
    ${S.app && S.app.stats_available ? `<div class="f"><label>Usage stats</label><label class="toggle"><input id="s_stats" type="checkbox" ${S.app.stats_consent ? 'checked' : ''}> Send anonymous usage numbers (never your videos, titles or links)</label></div>` : ''}
    ${S.app && S.app.data_dir ? `<div class="f"><label>Your projects, music and logos</label><div class="row"><span class="fine" style="word-break:break-all">${esc(S.app.data_dir)}</span>${window.pywebview ? `<button class="btn ghost sm" onclick="window.pywebview.api.open_folder(S.app.data_dir)">Open folder</button>` : ''}</div></div>` : ''}
    <div class="actions"><span class="fine" style="margin-right:auto;align-self:center">ClipForge ${esc((S.app && S.app.version) || '')}</span><button class="btn ghost" onclick="closeModal()">Cancel</button><button class="btn primary" onclick="saveSettings()">Save settings</button></div>`;
  $('#modal').classList.remove('hidden');
  renderGpu();
}
async function renderGpu() {
  const el = $('#s_gpu'); if (!el) return;
  let g; try { g = await api('/api/gpu') } catch (e) { return }
  if (!g.supported || !g.nvidia) { el.innerHTML = ''; return }
  if (g.ready) { el.innerHTML = `<div class="f"><label>GPU acceleration</label><span class="small" style="color:var(--good)">On: transcription uses your NVIDIA GPU.</span></div>`; return }
  el.innerHTML = `<div class="f"><label>GPU acceleration</label>
    <span class="fine">Your computer has an NVIDIA GPU. Download NVIDIA's GPU pack (about 1.3 GB, once) and transcription gets around 10x faster.</span>
    ${g.running ? `<div class="bar"><i style="width:${(g.progress * 100).toFixed(1)}%"></i></div><span class="fine">${esc(g.message)}</span>`
      : `<div class="row"><button class="btn ghost sm" onclick="installGpu()">Download GPU pack</button>${g.error ? `<span class="small" style="color:var(--bad)">${esc(g.error)}</span>` : ''}</div>`}</div>`;
  if (g.running) setTimeout(renderGpu, 1500);
  else if (g.message === 'GPU pack installed') toast('GPU pack installed. Your next video will use the GPU.');
}
async function installGpu() { await api('/api/gpu/install', { method: 'POST' }); renderGpu() }
async function saveSettings() {
  await api('/api/config', { method: 'POST', body: { use_yamnet: $('#s_yam').checked, cookies_browser: $('#s_ck').value, llm: { provider: $('#s_prov').value, model: $('#s_model').value.trim(), anthropic_key: $('#s_ak').value.trim(), openai_key: $('#s_ok').value.trim() } } });
  const st = $('#s_stats');
  if (st && S.app && st.checked !== !!S.app.stats_consent) { await api('/api/app/stats', { method: 'POST', body: { yes: st.checked } }); S.app.stats_consent = st.checked }
  closeModal(); toast('Saved. Applies to new scans (use Re-scan on existing projects).');
}
$('#vid').addEventListener('pause', () => tick());
boot();
