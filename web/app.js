const $ = sel => document.querySelector(sel);
const fmtDDMMYY = s => s; // backend already returns DD-MM-YY
const toDateInput = ddmmyy => {
  if (!ddmmyy) return '';
  const [d,m,y] = ddmmyy.split('-');
  const yy = parseInt(y,10);
  const full = 2000 + (yy%100);
  return `${full}-${m}-${d}`;
};
const fromDateInput = v => {
  if (!v) return '';
  const [Y,M,D] = v.split('-');
  return `${D}-${M}-${Y.slice(2)}`;
};

function fileBadgeCls(kind){
  if (!kind) return '';
  if (kind === 'SUCCESS') return 's';
  if (kind === 'FAILED') return 'f';
  if (kind.startsWith('SKIPPED')) return 'w';
  return '';
}

function openModal(){ $('#preview-modal').hidden = false; }
function closeModal(){ $('#preview-modal').hidden = true; }

async function updatePerf(){
  try{
    const p = await window.pywebview.api.get_perf();
  const cpuBar = document.getElementById('bar-cpu');
  const ramBar = document.getElementById('bar-ram');
  const cpuPctEl = document.getElementById('cpu-pct');
  const ramPctEl = document.getElementById('ram-pct');
  if (!p || p.cpu == null || !cpuBar || !ramBar) return;
  const cpu = Math.max(0, Math.min(100, Number(p.cpu) || 0));
  const ramPct = p.total ? Math.max(0, Math.min(100, Math.round((p.ram / p.total) * 100))) : 0;
  cpuBar.style.width = cpu + '%';
  ramBar.style.width = ramPct + '%';
  // static colors: <=60 green, 60-80 orange, >80 red
  const colorCls = (v) => v > 80 ? 'danger' : (v >= 60 ? 'warn' : '');
  cpuBar.className = colorCls(cpu);
  ramBar.className = colorCls(ramPct);
  if (cpuPctEl) cpuPctEl.textContent = `${cpu.toFixed(0)}%`;
  if (ramPctEl) ramPctEl.textContent = `${ramPct.toFixed(0)}%`;
  }catch(e){}
}

let statsMode = 'files';
let runMode = 'MANUAL';
let autoRefreshTimer = null;
let lastTick = -1;
let manualTimer = null;
let manualFileIdForPreview = null;
// Global history cache for filters
let __historyCache = [];
// Small helpers
const debounce = (fn, d=250) => { let t; return (...a) => { clearTimeout(t); t=setTimeout(()=>fn(...a), d); }; };
// Keep previous stats to animate from previous value to new value
const prevStats = {
  files: { MANUAL: { Total: 0, Success: 0, Failed: 0, 'Warning/Skipped': 0 }, AUTOMATIC: { Total: 0, Success: 0, Failed: 0, 'Warning/Skipped': 0 } },
  rows: { MANUAL: { Total: 0, Success: 0, Failed: 0, 'Warning/Skipped': 0 }, AUTOMATIC: { Total: 0, Success: 0, Failed: 0, 'Warning/Skipped': 0 } },
};

function getGlobalFilterState(){
  const q = (document.getElementById('gf-text')?.value||'').toLowerCase();
  const st = (document.getElementById('gf-status')?.value||'').toUpperCase();
  const ext = (document.getElementById('gf-ext')?.value||'');
  const minRows = parseInt(document.getElementById('gf-minrows')?.value||'0', 10) || 0;
  const maxRowsRaw = document.getElementById('gf-maxrows')?.value;
  const maxRows = maxRowsRaw ? (parseInt(maxRowsRaw,10) || 0) : 0;
  const from = document.getElementById('gf-from')?.value;
  const to = document.getElementById('gf-to')?.value;
  const inRange = (iso) => {
    if (!from && !to) return true;
    try{
      const d = new Date((iso||'').replace(' ','T'));
      if (from){ const df = new Date(from+'T00:00:00'); if (d < df) return false; }
      if (to){ const dt = new Date(to+'T23:59:59'); if (d > dt) return false; }
      return true;
    }catch(e){ return true; }
  };
  const any = !!(q || st || ext || minRows || maxRows || from || to);
  return { q, st, ext, minRows, maxRows, from, to, inRange, any };
}

function applyGlobalFilters(sessions){
  try{
    const { q, st, ext, minRows, from, to, inRange } = getGlobalFilterState();
    return (sessions||[]).map(s => ({...s})).filter(sess => {
      const name = (sess.name||'').toLowerCase();
      if (q && !name.includes(q)){
        // allow matching children
        const kids = sess.children||[];
        const anyChild = kids.some(k => (k.name||'').toLowerCase().includes(q) || (k.path||'').toLowerCase().includes(q));
        if (!anyChild) return false;
      }
      if (!inRange((sess.date||'').replace('T',' '))) return false;
      // child-level filters
      const kids = (sess.children||[]).filter(k => {
        if (ext && (k.ext||'') !== ext) return false;
        if (minRows && Number(k.rows||0) < minRows) return false;
        if (maxRows && Number(k.rows||0) > maxRows) return false;
        if (st){
          const tag = k.overall==='SUCCESS' ? 'SUCCESS' : (k.overall==='FAILED'?'FAILED':((k.overall||'').startsWith('SKIPPED')?'WARN':''));
          if (tag !== st) return false;
        }
        if (q){
          const nm = (k.name||'').toLowerCase();
          const pp = (k.path||'').toLowerCase();
          if (!nm.includes(q) && !pp.includes(q)) return false;
        }
        return true;
      });
      // If filters eliminate all children, hide session
      if (kids.length === 0 && (q || st || ext || minRows || from || to)) return false;
      return true;
    });
  }catch(e){ return sessions||[]; }
}

function animateValue(el, to){
  const from = Number(el.textContent.replace(/[^0-9.-]/g,'')) || 0;
  const start = performance.now();
  const dur = 350;
  function step(t){
    const k = Math.min(1, (t - start)/dur);
    const v = Math.round(from + (to - from)*k);
    el.textContent = String(v);
    if (k < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

function renderStats(sessions){
  const c = $('#stats-cards');
  if (!c) return;
  const filtered = sessions.filter(x => (runMode === 'MANUAL' ? x.mode === 'MANUAL' : x.mode === 'AUTOMATIC'));
  let tot=0, s=0, f=0, w=0;
  if (statsMode === 'files'){
    filtered.forEach(x => {
      const kids = x.children || [];
      tot += kids.length;
      kids.forEach(k => {
        if (k.overall === 'SUCCESS') s += 1;
        else if (k.overall === 'FAILED') f += 1;
        else if ((k.overall || '').startsWith('SKIPPED')) w += 1;
      });
    });
  } else {
    filtered.forEach(x => {
      tot += x.rows; s += x.S; f += x.F; w += x.W;
    });
  }
  c.innerHTML = '';
  const cards = [
    {label: 'Total', value: tot},
    {label: 'Success', value: s},
    {label: 'Failed', value: f},
    {label: 'Warning/Skipped', value: w},
  ];
  const prev = prevStats[statsMode][runMode];
  cards.forEach(k => {
    const el = document.createElement('div'); el.className = 'card-kpi';
    // Start from previous value (default 0 on first render) and animate to new
    const prevVal = Number(prev[k.label] || 0);
    el.innerHTML = `<div class="label">${k.label}</div><div class="value">${prevVal}</div>`;
    c.appendChild(el);
    const vEl = el.querySelector('.value');
    animateValue(vEl, k.value);
  });
  // Save as new previous values
  prevStats[statsMode][runMode] = { Total: tot, Success: s, Failed: f, 'Warning/Skipped': w };
}

async function refreshHistory(){
  try{
    // get detailed with children
    const sessions = await window.pywebview.api.get_history_detailed();
    __historyCache = sessions || [];
  const sRoot = $('#sessions'); sRoot.innerHTML = '';
    renderStats(sessions);
  (applyGlobalFilters(__historyCache))
      .filter(x => (runMode === 'MANUAL' ? x.mode === 'MANUAL' : x.mode === 'AUTOMATIC'))
      .forEach(sess => {
  const div = document.createElement('div');
  div.className = 'session';
  try{ div.dataset.sid = String(sess.session_id || ''); }catch(e){}
      const header = document.createElement('div');
      header.className = 'header';
        const sVals = statsMode === 'files'
          ? {S: (sess.children||[]).filter(k=>k.overall==='SUCCESS').length,
             F: (sess.children||[]).filter(k=>k.overall==='FAILED').length,
             W: (sess.children||[]).filter(k=> (k.overall||'').startsWith('SKIPPED')).length}
          : {S: sess.S, F: sess.F, W: sess.W};
        const totalVal = statsMode === 'files' ? (sess.children||[]).length : sess.rows;
        header.innerHTML = `
        <div>
          <strong>${sess.name}</strong> <span class="muted">${sess.date}</span>
        </div>
        <div>
          <span class="badge s">S ${sVals.S}</span>
          <span class="badge f">F ${sVals.F}</span>
          <span class="badge w">W ${sVals.W}</span>
        </div>`;
      div.appendChild(header);

      const children = document.createElement('div');
      children.className = 'children';
      const gf = getGlobalFilterState();
      const filteredKids = (sess.children||[]).filter(f => {
        if (gf.ext && (f.ext||'') !== gf.ext) return false;
        if (gf.minRows && Number(f.rows||0) < gf.minRows) return false;
        if (gf.maxRows && Number(f.rows||0) > gf.maxRows) return false;
        if (gf.st){
          const tag = f.overall==='SUCCESS' ? 'SUCCESS' : (f.overall==='FAILED'?'FAILED':((f.overall||'').startsWith('SKIPPED')?'WARN':''));
          if (tag !== gf.st) return false;
        }
        if (gf.q){
          const nm = (f.name||'').toLowerCase();
          const pp = (f.path||'').toLowerCase();
          if (!nm.includes(gf.q) && !pp.includes(gf.q)) return false;
        }
        return true;
      });
  filteredKids.forEach(f => {
        const row = document.createElement('div');
        const dot = fileBadgeCls(f.overall);
        row.className = `file ${dot}${f.latest ? ' latest' : ''}`;
        row.innerHTML = `
          <div>
            <div class="name">${f.name}</div>
            <div class="meta">${f.mtime} • ${f.ext} • Rows ${f.rows}</div>
          </div>
          <div class="meta">
            <span class="badge ${fileBadgeCls(f.overall)}">${f.overall}</span>
          </div>`;
        row.addEventListener('click', async () => {
          $('#status').textContent = 'Loading preview…';
          // remember preview context and pre-fill overall status selector
          manualFileIdForPreview = f.id;
          const selOverall = document.getElementById('preview-status');
          if (selOverall){
            selOverall.value = (f.overall || 'UNKNOWN');
            applyStatusSelectColor(selOverall);
          }
          // Set meta using already-fetched history details
          try{ $('#modal-meta').textContent = `${f.path} • Rows ${f.rows} • S:${f.S} F:${f.F} W:${f.W}`; }catch(e){}
          const cont = $('#preview-lines'); cont.innerHTML = '';
          // Virtualized incremental preview using range API
          const state = { fileId: f.id, offset: 0, limit: 800, total: null, loading: false, done: false, index: [] };
          const renderLines = (lines) => {
            for (const l of (lines||[])){
              const r = document.createElement('div'); r.className = 'row';
              const k = (l.kind || 'INFO');
              const cls = k === 'SUCCESS' ? 's' : (k === 'FAILED' ? 'f' : (k && String(k).startsWith('SKIPPED') ? 'w' : ''));
              const ln = (typeof l.ln === 'number' ? l.ln : '');
              const safe = String(l.text||'').replace(/</g,'&lt;');
              r.innerHTML = `<div class="gutter">${ln}</div><div class="code"><span class="line-badge ${cls}">${k}</span> <span class="line-text">${safe}</span></div>`;
              cont.appendChild(r);
              state.index.push({ ln, kind: k, el: r, text: String(l.text||'') });
            }
          };
          const loadMore = async () => {
            if (state.loading || state.done) return;
            state.loading = true;
            try{
              const res = await window.pywebview.api.preview_file_range(state.fileId, state.offset, state.limit);
              if (res && res.error){ $('#status').textContent = res.error; state.done = true; return; }
              if (state.total == null && res && typeof res.total === 'number') state.total = res.total;
              renderLines(res && res.lines || []);
              state.offset += state.limit;
              if (state.total != null && state.offset >= state.total){ state.done = true; }
            }catch(e){ /* ignore */ }
            finally{ state.loading = false; $('#status').textContent=''; }
          };
          const ensureScrollable = async () => {
            // Preload until scrollable or done, without blocking UI
            const need = () => cont.scrollHeight <= cont.clientHeight && !state.done;
            let guard = 0;
            while (need() && guard < 5){ // cap preloads
              await loadMore();
              await new Promise(r => setTimeout(r, 10));
              guard++;
            }
          };
          // Attach infinite scroll
          const onScroll = async () => {
            const nearBottom = cont.scrollTop + cont.clientHeight >= cont.scrollHeight - 64;
            if (nearBottom){ await loadMore(); }
          };
          cont.removeEventListener('scroll', cont._onScroll || (()=>{}));
          cont._onScroll = onScroll;
          cont.addEventListener('scroll', onScroll);
          // Wire jump-to-line
          const jumpInput = document.getElementById('preview-jump');
          const jumpGo = document.getElementById('preview-jump-go');
          const jumpStart = document.getElementById('preview-jump-start');
          const jumpEnd = document.getElementById('preview-jump-end');
          const getTotal = async () => {
            if (typeof state.total === 'number' && state.total > 0) return state.total;
            try{ const meta = await window.pywebview.api.preview_file_range(state.fileId, 0, 0); if (meta && typeof meta.total === 'number') state.total = meta.total; }catch(e){}
            return state.total || 0;
          };
          const doJump = async () => {
            const requested = Math.max(1, parseInt(jumpInput.value||'1',10));
            const total = await getTotal();
            if (!total) return;
            const target = Math.min(requested, total);
            const page = Math.max(0, Math.floor((target - 1) / state.limit));
            const newOffset = page * state.limit;
            // Reset view to avoid heavy preload
            cont.innerHTML = '';
            state.offset = newOffset;
            state.done = false;
            state.loading = false;
            state.index = [];
            // Load one or two pages around target
            await loadMore();
            if (!state.index.find(x => Number(x.ln) === target)){
              await loadMore();
            }
            const item = state.index.find(x => Number(x.ln) === target);
            if (item){
              item.el.scrollIntoView({ behavior: 'smooth', block: 'center' });
              try{ item.el.classList.add('highlight'); setTimeout(()=>item.el.classList.remove('highlight'), 1200); }catch(e){}
            }
          };
          if (jumpGo && jumpInput){
            jumpGo.onclick = doJump;
            jumpInput.onkeydown = (ev) => { if (ev.key === 'Enter') doJump(); };
          }
          if (jumpStart){ jumpStart.onclick = async () => { if (jumpInput) jumpInput.value = '1'; await doJump(); }; }
          if (jumpEnd){
            jumpEnd.onclick = async () => {
              const t = await getTotal();
              if (t && jumpInput){ jumpInput.value = String(t); await doJump(); }
            };
          }
          // Quick filters (toggle chips) & text search with live highlighting and match counter
          const chipS = document.getElementById('pf-s');
          const chipF = document.getElementById('pf-f');
          const chipW = document.getElementById('pf-w');
          const chipI = document.getElementById('pf-i');
          [chipS,chipF,chipW,chipI].forEach((b,i) => { if(b){ b.classList.add('active'); }});
          const txt = document.getElementById('preview-search');
          const prevBtn = document.getElementById('preview-find-prev');
          const nextBtn = document.getElementById('preview-find-next');
          const counter = document.getElementById('find-counter');
          let lastHitIdx = -1;
          function currentKinds(){
            return {
              S: !!chipS?.classList.contains('active'),
              F: !!chipF?.classList.contains('active'),
              W: !!chipW?.classList.contains('active'),
              I: !!chipI?.classList.contains('active'),
            };
          }
          function highlightMatches(){
            const q = (txt?.value||'').toLowerCase();
            // clear previous current markers
            cont.querySelectorAll('.line-text .hl').forEach(el => el.classList.remove('cur'));
            let matches = [];
            state.index.forEach(it => {
              const node = it.el.querySelector('.line-text');
              if (!node) return;
              if (!q){ node.innerHTML = escapeHtml(it.text); return; }
              const src = it.text;
              const low = src.toLowerCase();
              let html = '';
              let i=0, found=0; const qlen = q.length;
              while(true){
                const j = low.indexOf(q, i);
                if (j === -1){ html += escapeHtml(src.slice(i)); break; }
                html += escapeHtml(src.slice(i, j));
                html += '<span class="hl">' + escapeHtml(src.slice(j, j+qlen)) + '</span>';
                i = j + qlen; found++;
              }
              node.innerHTML = html;
              if (found>0 && it.el.style.display !== 'none') {
                matches = matches.concat(Array.from(node.querySelectorAll('.hl')));
              }
            });
            // set first as current
            if (matches.length){
              lastHitIdx = 0;
              matches[0].classList.add('cur');
            }
            if (counter){ counter.textContent = `${matches.length? (lastHitIdx+1) : 0}/${matches.length}`; }
            prevBtn && (prevBtn.disabled = matches.length===0);
            nextBtn && (nextBtn.disabled = matches.length===0);
            return matches;
          }
          function escapeHtml(s){ return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }
          function applyFilters(){
            const kinds = currentKinds();
            const q = (txt?.value||'').toLowerCase();
            state.index.forEach(it => {
              const k = it.kind||'INFO';
              const byKind = (k==='SUCCESS'&&kinds.S) || (k==='FAILED'&&kinds.F) || (k.startsWith('SKIPPED')&&kinds.W) || (k==='INFO'&&kinds.I);
              const byText = !q || it.text.toLowerCase().includes(q);
              it.el.style.display = (byKind && byText) ? '' : 'none';
            });
            lastHitIdx = -1;
            highlightMatches();
          }
          function findStep(dir){
            const q = (txt?.value||'').toLowerCase();
            if (!q){ return; }
            const matches = Array.from(cont.querySelectorAll('.line-text .hl')).filter(el => {
              const row = el.closest('.row');
              return row && row.style.display !== 'none';
            });
            if (!matches.length){ return; }
            lastHitIdx = (lastHitIdx + (dir||1) + matches.length) % matches.length;
            matches.forEach(m => m.classList.remove('cur'));
            const cur = matches[lastHitIdx];
            cur.classList.add('cur');
            const row = cur.closest('.row');
            if (row) row.scrollIntoView({ behavior:'smooth', block:'center' });
            if (counter){ counter.textContent = `${lastHitIdx+1}/${matches.length}`; }
          }
          [chipS,chipF,chipW,chipI].forEach(chip => chip && (chip.onclick = () => { chip.classList.toggle('active'); applyFilters(); }));
          if (txt){ txt.oninput = () => { applyFilters(); }; }
          if (prevBtn) prevBtn.onclick = () => findStep(-1);
          if (nextBtn) nextBtn.onclick = () => findStep(1);
          // export removed
          // Initial batches
          await loadMore();
          await ensureScrollable();
          openModal();
          // Ensure toggle chips reflect default active style
          applyFilters();
        });
  // gentle appear animation
  row.style.opacity = '0';
  row.style.transform = 'translateY(6px)';
  setTimeout(() => { row.style.transition = 'all .25s ease'; row.style.opacity = '1'; row.style.transform = 'translateY(0)'; }, 0);
  children.appendChild(row);
      });
      div.appendChild(children);
      sRoot.appendChild(div);
    });
  }catch(e){ /* ignore until backend ready */ }
}

async function pickSrc(){
  const path = await window.pywebview.api.pick_source_dir();
  if (path){
    $('#src').value = path;
    const range = await window.pywebview.api.get_date_range(path);
    $('#date-from').value = toDateInput(range.from);
    $('#date-to').value = toDateInput(range.to);
  }
}

async function pickOut(){
  const path = await window.pywebview.api.pick_success_dir();
  if (path){ $('#out').value = path; }
}

async function runOnce(){
  const src = $('#src').value.trim();
  const out = $('#out').value.trim();
  const df = fromDateInput($('#date-from').value);
  const dt = fromDateInput($('#date-to').value);
  const res = await window.pywebview.api.manual_start(src, out, df, dt);
  const status = $('#status');
  if (res && res.error){ status.textContent = res.error; return; }
  status.textContent = 'Working…';
  $('#run').disabled = true; $('#pause').disabled = false; $('#stop-def').disabled = false; $('#resume').disabled = true;
  startManualTicker();
}

function startManualTicker(){
  const status = $('#status');
  const btnRun = $('#run'); const btnPause = $('#pause'); const btnResume = $('#resume'); const btnStop = $('#stop-def');
  if (manualTimer) clearInterval(manualTimer);
  manualTimer = setInterval(async () => {
    try{
      const st = await window.pywebview.api.manual_status();
      if (!st) return;
      const proc = st.processed||0, tot= st.total||0;
      const elapsed = st.elapsed||0; const eta = st.eta;
      const fmt = (sec) => {
        const s = Math.max(0, Math.round(sec));
        const m = Math.floor(s/60), ss = s%60; const h = Math.floor(m/60), mm = m%60;
        return h>0? `${h}h ${mm}m ${ss}s` : (m>0? `${m}m ${ss}s` : `${ss}s`);
      };
      let colorCls = '';
      if (st.state === 'working') colorCls = 'blink green';
      else if (st.state === 'paused') colorCls = 'blink orange';
      else if (st.state === 'done') colorCls = 'green';
      else colorCls = '';
      status.className = `status small ${colorCls}`;
      const etaTxt = eta!=null? ` | ETA: ${fmt(eta)}`: '';
      status.textContent = `${st.state.toUpperCase()} ${proc}/${tot} | Elapsed: ${fmt(elapsed)}${etaTxt}`;
      if (st.state === 'working'){
        btnRun.disabled = true; btnPause.disabled = false; btnResume.disabled = true; btnStop.disabled = false;
      } else if (st.state === 'paused'){
        btnRun.disabled = true; btnPause.disabled = true; btnResume.disabled = false; btnStop.disabled = false;
      } else if (st.state === 'done'){
        btnRun.disabled = false; btnPause.disabled = true; btnResume.disabled = true; btnStop.disabled = true;
        clearInterval(manualTimer); manualTimer = null; refreshHistory();
      }
    }catch(e){}
  }, 500);
}

window.addEventListener('pywebviewready', () => {
  // Close confirm modal API (called from Python on window close)
  window.__showCloseConfirm = (autoOn) => {
    try{
      const modal = document.getElementById('close-modal');
      const msg = document.getElementById('close-modal-msg');
      const btnCancel = document.getElementById('close-cancel');
      const btnOk = document.getElementById('close-confirm');
      const dont = document.getElementById('close-dont');
      if (!modal || !btnCancel || !btnOk) return;
      if (localStorage.getItem('close_no_confirm') === '1'){
        try{ window.pywebview.api.confirm_close_now(); }catch(e){}
        return;
      }
      if (msg){
        msg.textContent = autoOn
          ? 'Automatic mode is ON. Closing will turn it OFF. Do you want to quit?'
          : 'Do you want to quit the application?';
      }
      modal.hidden = false;
      const onCancel = () => { modal.hidden = true; cleanup(); };
      const onOk = async () => {
        if (dont && dont.checked){ localStorage.setItem('close_no_confirm','1'); }
        try{ await window.pywebview.api.confirm_close_now(); }catch(e){}
        modal.hidden = true;
        cleanup();
        // Now close the window
        try{ window.close(); }catch(e){}
      };
      function cleanup(){
        btnCancel.removeEventListener('click', onCancel);
        btnOk.removeEventListener('click', onOk);
      }
      btnCancel.addEventListener('click', onCancel);
      btnOk.addEventListener('click', onOk);
    }catch(e){}
  };

  // Tabs (Manual / Automatic)
  const tabManual = document.getElementById('tab-manual');
  const tabAuto = document.getElementById('tab-auto');
  const panelManual = document.getElementById('panel-manual');
  const panelAuto = document.getElementById('panel-auto');
  if (tabManual && tabAuto && panelManual && panelAuto){
    tabManual.addEventListener('click', () => {
      tabManual.classList.add('active'); tabAuto.classList.remove('active');
      panelManual.hidden = false; panelAuto.hidden = true;
    });
    tabAuto.addEventListener('click', () => {
      tabAuto.classList.add('active'); tabManual.classList.remove('active');
      panelAuto.hidden = false; panelManual.hidden = true;
    });
  }
  $('#pick-src').addEventListener('click', pickSrc);
  $('#pick-out').addEventListener('click', pickOut);
  $('#run').addEventListener('click', runOnce);
  $('#pause').addEventListener('click', async () => { await window.pywebview.api.manual_pause(); });
  $('#resume').addEventListener('click', async () => { await window.pywebview.api.manual_resume(); });
  $('#stop-def').addEventListener('click', async () => {
    const doStop = async () => {
      await window.pywebview.api.manual_stop();
      if (manualTimer) { clearInterval(manualTimer); manualTimer=null; }
      $('#status').textContent='Stopped.'; $('#run').disabled=false; $('#pause').disabled=true; $('#resume').disabled=true; $('#stop-def').disabled=true;
    };
    const skip = localStorage.getItem('stopdef_no_confirm') === '1';
    if (skip){ await doStop(); return; }
    const modal = document.getElementById('stopdef-modal');
    const ok = document.getElementById('stopdef-ok');
    const cancel = document.getElementById('stopdef-cancel');
    const dont = document.getElementById('stopdef-dont');
    function cleanup(){ ok.removeEventListener('click', onOk); cancel.removeEventListener('click', onCancel); modal.hidden = true; }
    async function onOk(){ if (dont && dont.checked){ localStorage.setItem('stopdef_no_confirm','1'); } cleanup(); await doStop(); }
    function onCancel(){ cleanup(); }
    modal.hidden = false; ok.addEventListener('click', onOk); cancel.addEventListener('click', onCancel);
  });
  // Automatic mode UI
  const autoList = document.getElementById('auto-sources');
  const autoAdd = document.getElementById('auto-add');
  const autoPickOut = document.getElementById('auto-pick-out');
  const autoOut = document.getElementById('auto-out');
  const autoStart = document.getElementById('auto-start');
  const autoStop = document.getElementById('auto-stop');
  const autoStatus = document.getElementById('auto-status');
  const renderAutoList = (items) => {
    autoList.innerHTML = '';
    items.forEach((p, idx) => {
  const row = document.createElement('div'); row.className = 'row auto-sources-row';
      row.innerHTML = `
        <input type="text" value="${p}" readonly>
        <button class="btn" data-idx="${idx}" data-action="browse">Browse</button>
        <button class="btn danger" data-idx="${idx}" data-action="remove">Remove</button>`;
      autoList.appendChild(row);
    });
  };
  const autoState = { sources: [] };
  renderAutoList(autoState.sources);
  // Hydrate from backend
  (async () => {
    try{
      const cfg = await window.pywebview.api.auto_get_config();
      if (cfg){
        autoState.sources = Array.isArray(cfg.sources) ? cfg.sources : [];
        renderAutoList(autoState.sources);
        if (cfg.out) autoOut.value = cfg.out;
      }
    }catch(e){ /* ignore */ }
  })();
  async function persistAuto(){
    try{ await window.pywebview.api.auto_set_config(autoOut.value || null, autoState.sources); }catch(e){}
  }
  if (autoAdd){
    autoAdd.addEventListener('click', async () => {
      const p = await window.pywebview.api.pick_source_dir();
      if (p){ autoState.sources.push(p); renderAutoList(autoState.sources); persistAuto(); }
    });
  }
  if (autoList){
    autoList.addEventListener('click', async (e) => {
      const btn = e.target.closest('button'); if (!btn) return;
      const idx = Number(btn.getAttribute('data-idx'));
      const action = btn.getAttribute('data-action');
      if (action === 'browse'){
        const p = await window.pywebview.api.pick_source_dir();
        if (p){ autoState.sources[idx] = p; renderAutoList(autoState.sources); persistAuto(); }
      } else if (action === 'remove'){
        autoState.sources.splice(idx,1); renderAutoList(autoState.sources); persistAuto();
      }
    });
  }
  if (autoPickOut){
    autoPickOut.addEventListener('click', async () => {
      const p = await window.pywebview.api.pick_success_dir();
      if (p){ autoOut.value = p; persistAuto(); }
    });
  }
  if (autoStart){
    autoStart.addEventListener('click', async () => {
      if (!autoOut.value){ autoStatus.textContent = 'Pick SUCCESS folder'; return; }
      if (!autoState.sources.length){ autoStatus.textContent = 'Add at least one source'; return; }
      autoStatus.textContent = 'Starting…';
      try{
        const res = await window.pywebview.api.auto_start({ sources: autoState.sources, out: autoOut.value });
        if (res && res.error){ autoStatus.textContent = res.error; return; }
        autoStatus.textContent = 'Automatic mode: WORKING';
        autoStart.textContent = 'Working…';
        autoStart.disabled = true;
      }catch(e){ autoStatus.textContent = 'Failed to start'; }
    });
  }
  if (autoStop){
    autoStop.addEventListener('click', async () => {
      try{ await window.pywebview.api.auto_stop(); autoStatus.textContent = 'Stopped.'; }catch(e){}
      autoStart.textContent = 'Start'; autoStart.disabled = false;
    });
  }
  $('#clear-db').addEventListener('click', async () => {
    if (!confirm('Clear all history?')) return;
    try{ await window.pywebview.api.clear_db(); }catch(e){}
    $('#status').textContent = 'DB cleared.';
    refreshHistory();
  });
  $('#modal-close').addEventListener('click', closeModal);
  // Expand/restore preview modal size
  const expandBtn = document.getElementById('modal-expand');
  if (expandBtn){
    expandBtn.addEventListener('click', () => {
      const content = document.querySelector('#preview-modal .modal-content');
      if (!content) return;
      content.classList.toggle('expanded');
    });
  }
  // Global keyboard shortcuts
  window.addEventListener('keydown', (e) => {
    try{
      // Ctrl+F opens preview find box when modal visible
      if (e.ctrlKey && e.key.toLowerCase() === 'f'){
        const modal = document.getElementById('preview-modal');
        if (modal && !modal.hidden){
          e.preventDefault();
          const box = document.getElementById('preview-search');
          if (box){ box.focus(); box.select(); }
        }
      }
      // Alt+Up/Alt+Down navigate find
      if (e.altKey && (e.key === 'ArrowUp' || e.key === 'ArrowDown')){
        const modal = document.getElementById('preview-modal');
        if (modal && !modal.hidden){
          e.preventDefault();
          const btn = document.getElementById(e.key === 'ArrowUp' ? 'preview-find-prev' : 'preview-find-next');
          if (btn && !btn.disabled) btn.click();
        }
      }
      // Enter confirms active dialog buttons if present
      const openModals = ['preview-confirm-modal','stopdef-modal','close-modal'].map(id => document.getElementById(id)).filter(m => m && !m.hidden);
      if (openModals.length && e.key === 'Enter'){
        const okBtn = openModals[0].querySelector('button.btn.primary, button.btn.danger, #close-confirm, #stopdef-ok, #preview-ok');
        if (okBtn){ e.preventDefault(); okBtn.click(); }
      }
      // Tab naturally navigates; no override required
    }catch(err){}
  });
  // Preview save/discard
  const prevSave = document.getElementById('preview-save');
  const prevDiscard = document.getElementById('preview-discard');
  if (prevSave){
    prevSave.addEventListener('click', async () => {
      const sel = document.getElementById('preview-status');
      if (!sel || !manualFileIdForPreview) return;
      const v = sel.value;
      try{
        const pref = await window.pywebview.api.get_preview_confirm_pref();
        const doConfirm = !(pref && pref.noConfirm);
        const applyChange = async () => {
          const res = await window.pywebview.api.update_file_status(manualFileIdForPreview, v);
          if (res && res.ok){ closeModal(); refreshHistory(); }
        };
        if (doConfirm){
          const modal = document.getElementById('preview-confirm-modal');
          const ok = document.getElementById('preview-ok');
          const cancel = document.getElementById('preview-cancel');
          const dont = document.getElementById('preview-dont');
          function cleanup(){ ok.removeEventListener('click', onOk); cancel.removeEventListener('click', onCancel); modal.hidden = true; }
          async function onOk(){ if (dont && dont.checked){ try{ await window.pywebview.api.set_preview_confirm_pref(true); }catch(e){} } cleanup(); await applyChange(); }
          function onCancel(){ cleanup(); }
          modal.hidden = false; ok.addEventListener('click', onOk); cancel.addEventListener('click', onCancel);
        } else {
          await applyChange();
        }
      }catch(e){}
    });
  }
  if (prevDiscard){
    prevDiscard.addEventListener('click', () => { closeModal(); });
  }
  // Colorize status dropdown by value
  const applyStatusSelectColor = (el) => {
    if (!el) return;
    const v = (el.value||'').toUpperCase();
    el.classList.remove('success','failed','warn','unknown');
    if (v === 'SUCCESS') el.classList.add('success');
    else if (v === 'FAILED') el.classList.add('failed');
    else if (v.startsWith('SKIPPED')) el.classList.add('warn');
    else el.classList.add('unknown');
  };
  window.applyStatusSelectColor = applyStatusSelectColor;
  const selOverallInit = document.getElementById('preview-status');
  if (selOverallInit){ applyStatusSelectColor(selOverallInit); selOverallInit.addEventListener('change', () => applyStatusSelectColor(selOverallInit)); }
  $('#preview-modal').addEventListener('click', (e) => {
    if (e.target.classList.contains('modal-backdrop')) closeModal();
  });
  const filesBtn = $('#stats-mode-files');
  const rowsBtn = $('#stats-mode-rows');
  const manualBtn = $('#mode-manual');
  const autoBtn = $('#mode-auto');
  filesBtn.addEventListener('click', () => { statsMode='files'; filesBtn.classList.add('active'); rowsBtn.classList.remove('active'); refreshHistory(); });
  rowsBtn.addEventListener('click', () => { statsMode='rows'; rowsBtn.classList.add('active'); filesBtn.classList.remove('active'); refreshHistory(); });
  manualBtn.addEventListener('click', () => { runMode='MANUAL'; manualBtn.classList.add('active'); autoBtn.classList.remove('active'); refreshHistory(); });
  autoBtn.addEventListener('click', () => { runMode='AUTOMATIC'; autoBtn.classList.add('active'); manualBtn.classList.remove('active'); refreshHistory(); });
  // Global filters wiring
  const gfText = document.getElementById('gf-text');
  const gfStatus = document.getElementById('gf-status');
  const gfExt = document.getElementById('gf-ext');
  const gfMinRows = document.getElementById('gf-minrows');
  const gfMaxRows = document.getElementById('gf-maxrows');
  const gfFrom = document.getElementById('gf-from');
  const gfTo = document.getElementById('gf-to');
  const gfApply = document.getElementById('gf-apply');
  const gfClear = document.getElementById('gf-clear');
  // export removed
  if (gfApply){ gfApply.onclick = () => refreshHistory(); }
  if (gfClear){ gfClear.onclick = () => { if (gfText) gfText.value=''; if (gfStatus) gfStatus.value=''; if (gfExt) gfExt.value=''; if (gfMinRows) gfMinRows.value=''; if (gfFrom) gfFrom.value=''; if (gfTo) gfTo.value=''; refreshHistory(); }; }
  // Live filtering (debounced)
  const trigger = debounce(() => refreshHistory(), 200);
  [gfText, gfStatus, gfExt, gfMinRows, gfMaxRows, gfFrom, gfTo].forEach(el => {
    if (!el) return;
    el.addEventListener('input', trigger);
    el.addEventListener('change', trigger);
  });
  refreshHistory();
  updatePerf(); setInterval(updatePerf, 1500);
  // Auto refresh only when procession occurs (tick changes)
  autoRefreshTimer = setInterval(async () => {
    try{
      const t = await window.pywebview.api.get_tick();
      const cur = t && typeof t.tick === 'number' ? t.tick : 0;
      if (cur !== lastTick){
        lastTick = cur;
        refreshHistory();
      }
    }catch(e){}
  }, 1200);
  // Highlight paused session in history
  setInterval(async () => {
    try{
      const st = await window.pywebview.api.manual_status();
      const sid = st && st.sid; const paused = st && st.state === 'paused';
      document.querySelectorAll('.session').forEach(el => el.classList.remove('blink-session'));
      if (sid && paused){
        const el = document.querySelector(`.session[data-sid="${sid}"]`);
        if (el) el.classList.add('blink-session');
      }
    }catch(e){}
  }, 1000);
  // Responsive: ensure tabs panel content stays visible when layout stacks
  const tabs = document.querySelector('.tabs');
  const manualPanel = document.getElementById('panel-manual');
  const autoPanel = document.getElementById('panel-auto');
  function handleResize(){
    const singleColumn = window.innerWidth <= 1100;
    if (singleColumn){
      // Keep current tab content visible explicitly
      if (document.getElementById('tab-manual').classList.contains('active')){
        manualPanel.hidden = false; autoPanel.hidden = true;
      } else {
        manualPanel.hidden = true; autoPanel.hidden = false;
      }
    }
  }
  window.addEventListener('resize', handleResize);
  handleResize();
});
