
let _appNoticeTimer = null;
function showAppNotice(msg, kind = 'error', durationMs = 7000) {
  if (!msg) return;
  let banner = document.getElementById('appNoticeBanner');
  if (!banner) {
    banner = document.createElement('div');
    banner.id = 'appNoticeBanner';
    banner.className = 'app-notice-banner hidden';
    banner.innerHTML = `<span class="notice-icon"></span><span class="notice-text"></span><button type="button" class="notice-close" aria-label="Close">✕</button>`;
    banner.querySelector('.notice-close').addEventListener('click', () => banner.classList.add('hidden'));
    document.body.appendChild(banner);
  }
  banner.classList.remove('hidden', 'is-ok', 'is-warn');
  if (kind === 'ok') banner.classList.add('is-ok');
  else if (kind === 'warn') banner.classList.add('is-warn');
  banner.querySelector('.notice-icon').textContent = kind === 'ok' ? '✅' : '⚠️';
  banner.querySelector('.notice-text').textContent = msg;
  if (_appNoticeTimer) clearTimeout(_appNoticeTimer);
  if (durationMs > 0) {
    _appNoticeTimer = setTimeout(() => banner.classList.add('hidden'), durationMs);
  }
}

const ICONS = {
  lock: '<svg class="ico-sm" viewBox="0 0 24 24"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>',
  unlock: '<svg class="ico-sm" viewBox="0 0 24 24"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/></svg>',
  grip: '<svg class="ico-sm" viewBox="0 0 24 24"><circle cx="9" cy="6" r="1.5"/><circle cx="15" cy="6" r="1.5"/><circle cx="9" cy="12" r="1.5"/><circle cx="15" cy="12" r="1.5"/><circle cx="9" cy="18" r="1.5"/><circle cx="15" cy="18" r="1.5"/></svg>',
  download: '<svg class="ico-sm" viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
  cancel: '<svg class="ico-sm" viewBox="0 0 24 24"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>',
  pause: '<svg class="ico-sm" viewBox="0 0 24 24"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>',
  play: '<svg class="ico-sm" viewBox="0 0 24 24"><polygon points="6 4 20 12 6 20 6 4"/></svg>',
  trash: '<svg class="ico-sm" viewBox="0 0 24 24"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>',
};

const state = {
  jobs: [],
  activeJobId: null,
  activeSegments: [],
  lastQueueHtml: '',
  lastSubtitleKey: '',
  locked: localStorage.getItem('queueLocked') === 'true',
  draggedJobId: null,
  selectedIds: new Set(),
  selectMode: false,
  isDragSelecting: false,
  dragSelectAction: 'add',
  subViewMode: 'both',
  showAllFiles: false,
  editedSegmentsByJob: {},
  dirtyJobIds: new Set(),
  lastTransTotal: 0,
  isRefreshing: false,
  isUploading: false,
  offlineStreak: 0,
};

const el = (id) => document.getElementById(id);

function naturalCompare(a, b) {
  const ax = a.split(/(\d+)/);
  const bx = b.split(/(\d+)/);
  const len = Math.min(ax.length, bx.length);
  for (let i = 0; i < len; i++) {
    const p1 = ax[i], p2 = bx[i];
    if (/^\d+$/.test(p1) && /^\d+$/.test(p2)) {
      const diff = Number(p1) - Number(p2);
      if (diff !== 0) return diff;
    } else {
      const diff = p1.toLowerCase().localeCompare(p2.toLowerCase());
      if (diff !== 0) return diff;
    }
  }
  return ax.length - bx.length;
}

function formatSrtTime(sec) {
  sec = Math.max(0, Number(sec || 0));
  const totalMs = Math.round(sec * 1000);
  const ms = String(totalMs % 1000).padStart(3, '0');
  const totalSec = Math.floor(totalMs / 1000);
  const s = String(totalSec % 60).padStart(2, '0');
  const m = String(Math.floor((totalSec % 3600) / 60)).padStart(2, '0');
  const h = String(Math.floor(totalSec / 3600)).padStart(2, '0');
  return `${h}:${m}:${s},${ms}`;
}

function formatBytes(bytes) {
  if (!bytes) return '0 MB';
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}



// --- Auto Lock (1..10) & Natural Sort ---
function updateLockUI() {
  const btn = el('btnAutoLock');
  const sortBtn = el('btnSortNatural');
  if (!btn) return;
  if (state.locked) {
    btn.innerHTML = `${ICONS.lock}<span>Locked (1..10)</span>`;
    btn.classList.add('locked');
    btn.classList.remove('unlocked');
    if (sortBtn) sortBtn.disabled = true;
  } else {
    btn.innerHTML = `${ICONS.unlock}<span>Unlocked (Drag)</span>`;
    btn.classList.remove('locked');
    btn.classList.add('unlocked');
    if (sortBtn) sortBtn.disabled = false;
  }
}

const _btnAutoLock = el('btnAutoLock');
if (_btnAutoLock) {
  _btnAutoLock.addEventListener('click', async (e) => {
    e.preventDefault();
    e.stopPropagation();
    state.locked = !state.locked;
    try { localStorage.setItem('queueLocked', String(state.locked)); } catch (_) {}
    updateLockUI();
    renderQueueTable(true);
    if (state.locked) {
      try {
        await fetch('/api/queue/sort-natural', { method: 'POST' });
        await refreshJobs();
      } catch (_) {}
    }
  });
}

el('btnSortNatural').addEventListener('click', async () => {
  await fetch('/api/queue/sort-natural', { method: 'POST' });
  await refreshJobs();
});

// --- Dropzone & Unlimited Natural-Ordered Upload ---
const dropzone = el('dropzone');
const fileInput = el('fileInput');

async function openAddFilesDialog() {
  if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.pick_files === 'function') {
    try {
      const paths = await window.pywebview.api.pick_files();
      if (!paths || paths.length === 0) return;
      state.isUploading = true;
      el('statusLabel').textContent = `Adding ${paths.length} file(s)...`;
      const res = await fetch('/api/jobs/enqueue-paths', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          paths,
          source_lang: el('sourceLang').value,
          target_lang: el('targetLang').value,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      if (data.jobs && data.jobs.length > 0 && !state.activeJobId) {
        state.activeJobId = data.jobs[0].id;
      }
      if (state.locked) {
        await fetch('/api/queue/sort-natural', { method: 'POST' });
      }
      state.isUploading = false;
      await refreshJobs();
      el('statusLabel').textContent = `Added ${(data.jobs || []).length} file(s) in order`;
      return;
    } catch (err) {
      state.isUploading = false;
      el('statusLabel').innerHTML = `<span style="color:#fca5a5">Add error: ${err.message}</span>`;
      return;
    }
  }
  fileInput.click();
}
dropzone.addEventListener('click', openAddFilesDialog);
dropzone.addEventListener('dragover', (e) => {
  e.preventDefault();
  dropzone.classList.add('dragover');
});
dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragover'));
dropzone.addEventListener('drop', (e) => {
  e.preventDefault();
  dropzone.classList.remove('dragover');
  uploadSequentially(Array.from(e.dataTransfer.files || []));
});
fileInput.addEventListener('change', (e) => {
  uploadSequentially(Array.from(e.target.files || []));
  fileInput.value = '';
});

async function uploadSequentially(rawFiles) {
  if (rawFiles.length === 0) return;
  state.isUploading = true;
  // Sort selected batch 1, 2, 3... 10 (#1 on top) before uploading
  const files = [...rawFiles].sort((a, b) => naturalCompare(a.name, b.name));

  let added = 0;
  for (let i = 0; i < files.length; i++) {
    const f = files[i];
    el('statusLabel').textContent = `Adding ${i + 1}/${files.length}: ${f.name}...`;
    const form = new FormData();
    form.append('files', f);
    form.append('source_lang', el('sourceLang').value);
    form.append('target_lang', el('targetLang').value);

    try {
      const res = await fetch('/api/jobs/upload', { method: 'POST', body: form });
      if (!res.ok) throw new Error(await res.text());
      const data = await res.json();
      added += 1;
      if (data.jobs && data.jobs.length > 0 && !state.activeJobId) {
        state.activeJobId = data.jobs[0].id;
      }
    } catch (err) {
      state.isUploading = false;
      el('statusLabel').innerHTML =
        `<span style="color:#fca5a5">Could not add files (${err.message})</span>`;
      return;
    }
  }
  if (state.locked) {
    await fetch('/api/queue/sort-natural', { method: 'POST' });
  }
  state.isUploading = false;
  await refreshJobs();
  el('statusLabel').textContent = `Added ${added} file(s) in order`;
}

// --- Separate Buttons: Auto Caption & Auto Translation ---
async function triggerAutoCaption() {
  try {
    el('statusLabel').textContent = 'Starting Auto Caption...';
    const res = await fetch('/api/queue/auto-caption', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_lang: el('sourceLang').value }),
    });
    if (!res.ok) throw new Error('Server offline');
    const data = await res.json();
    el('statusLabel').textContent =
      data.queued_count > 0 ? `Auto Caption queued (${data.queued_count} file)` : 'No new files to caption';
    refreshJobs();
  } catch (_) {
    el('statusLabel').innerHTML = '<span style="color:#fca5a5">Connection lost — please reopen the app</span>';
  }
}

async function triggerAutoTranslation() {
  try {
    el('statusLabel').textContent = 'Starting Auto Translation...';
    const res = await fetch('/api/queue/auto-translation', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target_lang: el('targetLang').value }),
    });
    if (!res.ok) throw new Error('Server offline');
    const data = await res.json();
    el('statusLabel').textContent =
      data.queued_count > 0 ? `Auto Translation queued (${data.queued_count} file)` : 'Run Auto Caption first';
    refreshJobs();
  } catch (_) {
    el('statusLabel').innerHTML = '<span style="color:#fca5a5">Connection lost — please reopen the app</span>';
  }
}

el('btnAutoCaption').addEventListener('click', triggerAutoCaption);
el('btnAutoTranslate').addEventListener('click', triggerAutoTranslation);

// --- Queue Polling & Drag-and-Drop Row Reordering ---
async function refreshJobs() {
  if (state.isRefreshing || state.isUploading) return;
  state.isRefreshing = true;
  try {
    const res = await fetch('/api/jobs', { cache: 'no-store' });
    if (!res.ok) throw new Error('Server offline');
    const data = await res.json();
    if (state.offlineStreak > 0) {
      state.offlineStreak = 0;
      el('statusLabel').textContent = 'Ready';
    }
    state.jobs = data.jobs || [];
    const s = data.summary || { total: 0, completed: 0, processing: 0, waiting: 0 };

    const validIds = new Set(state.jobs.map((j) => j.id));
    for (const id of Array.from(state.selectedIds)) {
      if (!validIds.has(id)) state.selectedIds.delete(id);
    }
    for (const id of Array.from(state.dirtyJobIds)) {
      if (!validIds.has(id)) state.dirtyJobIds.delete(id);
    }
    if (state.editedSegmentsByJob) {
      for (const id of Object.keys(state.editedSegmentsByJob)) {
        if (!validIds.has(id)) delete state.editedSegmentsByJob[id];
      }
    }
    if (state.activeJobId && !validIds.has(state.activeJobId)) {
      state.activeJobId = null;
      state.activeSegments = [];
      state.lastSubtitleKey = '';
    }
    updateSelectionUI();
    updateTtsFilesSummary();

    el('queueSummary').textContent =
      `Total: ${s.total} files  |  Overall: ${s.overall_progress ?? 0}%  |  Completed: ${s.completed}  |  Processing: ${s.processing}  |  Waiting: ${s.waiting}`;

    if (s.total > 0 && s.processing === 0 && s.waiting === 0 && s.completed === s.total) {
      el('statusLabel').innerHTML = '<span style="color:#4ade80;font-weight:700;">Success! All ' + s.total + ' files completed (100%)</span>';
    }

    renderQueueTable();

    const inSubInput = document.activeElement && document.activeElement.classList.contains('sub-input');
    if (!state.activeJobId && state.jobs.length > 0) {
      selectJob(state.jobs[0].id);
    } else if (state.jobs.length === 0) {
      state.activeJobId = null;
      state.activeSegments = [];
      state.lastSubtitleKey = '';
      updateActiveSubtitleView(null);
    } else if (state.activeJobId && !inSubInput) {
      let active = state.jobs.find((j) => j.id === state.activeJobId);
      if (active && (!active.segments || active.segments.length === 0)) {
        const readyJob = state.jobs.find((j) => j.segments && j.segments.length > 0);
        if (readyJob) {
          state.activeJobId = readyJob.id;
          active = readyJob;
        }
      }
      updateActiveSubtitleView(active || null);
    } else if (state.showAllFiles && !inSubInput) {
      updateActiveSubtitleView(null);
    }
  } catch (_) {
    state.offlineStreak += 1;
    if (state.offlineStreak >= 3) {
      el('statusLabel').innerHTML =
        '<span style="color:#fca5a5">Connection lost — please reopen the app</span>';
    }
  } finally {
    state.isRefreshing = false;
  }
}

function renderQueueTable(force = false) {
  const tbody = el('queueBody');
  const qKey = `${state.selectMode}:${state.sortLocked}:${state.activeJobId}:${state.selectedIds.size}:` +
    state.jobs.map((j) => `${j.id}:${j.status}:${Math.round(Number(j.progress || 0))}:${j.stage || ''}:${j.error || ''}`).join('|');
  if (!force && qKey === state.lastQueueKey) return;
  state.lastQueueKey = qKey;
  let html = '';
  if (state.jobs.length === 0) {
    html = '<tr><td colspan="6" class="empty-row">Queue is empty. Add MOV, MP4, MP3, WAV, or M4A files above.</td></tr>';
  } else {
    html = state.jobs
      .map((j, idx) => {
        const pct = Math.min(100, Math.max(0, Math.round(Number(j.progress || 0))));
        const fillCls = (j.status === 'completed' || j.status === 'captioned') ? 'done' : j.status === 'failed' ? 'fail' : '';
        const isActive = (!state.selectMode && j.id === state.activeJobId) ? 'active-row' : '';
        const isSelected = state.selectedIds.has(j.id) ? 'selected-row' : '';
        const draggableAttr = (state.locked || state.selectMode) ? 'false' : 'true';
        const gripClass = (state.locked || state.selectMode) ? 'drag-handle disabled' : 'drag-handle';
        const canPause = ['processing', 'waiting_caption', 'waiting_translate'].includes(j.status);
        const isPaused = j.status === 'paused';
        return `
          <tr class="${isActive} ${isSelected}" data-job-id="${j.id}" draggable="${draggableAttr}" onclick="onRowClick(event, '${j.id}')" style="cursor:pointer;">
            <td onclick="event.stopPropagation()" title="${state.locked ? 'Locked' : 'Drag row up or down'}">
              <span class="${gripClass}">${ICONS.grip}</span>
            </td>
            <td><strong>${idx + 1}</strong></td>
            <td><strong>${j.filename}</strong><br/><span style="font-size:11px;color:var(--muted)">${formatBytes(j.file_size_bytes)} • ${j.source_lang} → ${j.target_lang}</span></td>
            <td style="text-align:center;">
              ${j.status === 'queued' ? '' : `
              <div class="ring-wrap ${j.status === 'processing' ? 'spinning' : ''} ${fillCls}">
                <svg class="ring-svg" viewBox="0 0 44 44">
                  <circle class="ring-bg" cx="22" cy="22" r="18" />
                  <circle class="ring-fg" cx="22" cy="22" r="18" style="stroke-dashoffset:${(113.1 * (1 - pct / 100)).toFixed(1)}" />
                </svg>
                <span class="ring-pct">${pct}%</span>
              </div>`}
            </td>
            <td><span class="status-pill ${j.status}">${j.stage || j.status}</span>${j.error ? `<br/><span style="font-size:11px;color:#fca5a5">${j.error}</span>` : ''}</td>
            <td onclick="event.stopPropagation()">
              ${canPause ? `<button class="mini-btn pause-btn" onclick="pauseJob('${j.id}')" title="Pause this file">${ICONS.pause}</button>` : ''}
              ${isPaused ? `<button class="mini-btn resume-btn" onclick="resumeJob('${j.id}')" title="Resume this file">${ICONS.play}</button>` : ''}
              ${j.srt_path ? `<button class="mini-btn" onclick="downloadJobSrt('${j.id}')" title="Save SRT">${ICONS.download}<span>SRT</span></button>` : ''}
              ${j.status === 'processing'
                ? `<button class="mini-btn" onclick="cancelJob('${j.id}')" title="Cancel">${ICONS.cancel}</button>`
                : `<button class="mini-btn" onclick="deleteJob('${j.id}')" title="Delete">${ICONS.trash}</button>`}
            </td>
          </tr>
        `;
      })
      .join('');
  }
  if (!force && state.jobs.length > 0) {
    const existingRows = tbody.querySelectorAll('tr[data-job-id]');
    const sameOrder =
      existingRows.length === state.jobs.length &&
      Array.from(existingRows).every((r, i) => r.dataset.jobId === state.jobs[i].id);
    if (sameOrder) {
      state.jobs.forEach((j, idx) => {
        const row = existingRows[idx];
        const pct = Math.min(100, Math.max(0, Math.round(Number(j.progress || 0))));
        const fillCls = (j.status === 'completed' || j.status === 'captioned') ? 'done' : j.status === 'failed' ? 'fail' : '';
        const isActive = (!state.selectMode && j.id === state.activeJobId);
        const isSelected = state.selectedIds.has(j.id);
        row.classList.toggle('active-row', isActive);
        row.classList.toggle('selected-row', isSelected);

        const tds = row.children;
        if (tds[3]) {
          if (j.status === 'queued') {
            if (tds[3].innerHTML.trim() !== '') tds[3].innerHTML = '';
          } else {
            const wrap = tds[3].querySelector('.ring-wrap');
            if (wrap) {
              wrap.className = `ring-wrap ${j.status === 'processing' ? 'spinning' : ''} ${fillCls}`;
              const fg = wrap.querySelector('.ring-fg');
              if (fg) fg.style.strokeDashoffset = (113.1 * (1 - pct / 100)).toFixed(1);
              const pctEl = wrap.querySelector('.ring-pct');
              if (pctEl && pctEl.textContent !== `${pct}%`) pctEl.textContent = `${pct}%`;
            } else {
              tds[3].innerHTML = `<div class="ring-wrap ${j.status === 'processing' ? 'spinning' : ''} ${fillCls}"><svg class="ring-svg" viewBox="0 0 44 44"><circle class="ring-bg" cx="22" cy="22" r="18" /><circle class="ring-fg" cx="22" cy="22" r="18" style="stroke-dashoffset:${(113.1 * (1 - pct / 100)).toFixed(1)}" /></svg><span class="ring-pct">${pct}%</span></div>`;
            }
          }
        }
        if (tds[4]) {
          const stHtml = `<span class="status-pill ${j.status}">${j.stage || j.status}</span>${j.error ? `<br/><span style="font-size:11px;color:#fca5a5">${j.error}</span>` : ''}`;
          if (tds[4].innerHTML !== stHtml) tds[4].innerHTML = stHtml;
        }
        if (tds[5]) {
          const canPause = ['processing', 'waiting_caption', 'waiting_translate'].includes(j.status);
          const isPaused = j.status === 'paused';
          const actHtml =
            `${canPause ? `<button class="mini-btn pause-btn" onclick="pauseJob('${j.id}')" title="Pause this file">${ICONS.pause}</button>` : ''}` +
            `${isPaused ? `<button class="mini-btn resume-btn" onclick="resumeJob('${j.id}')" title="Resume this file">${ICONS.play}</button>` : ''}` +
            `${j.srt_path ? `<button class="mini-btn" onclick="downloadJobSrt('${j.id}')" title="Save SRT">${ICONS.download}<span>SRT</span></button>` : ''}` +
            `${j.status === 'processing' ? `<button class="mini-btn" onclick="cancelJob('${j.id}')" title="Cancel">${ICONS.cancel}</button>` : `<button class="mini-btn" onclick="deleteJob('${j.id}')" title="Delete">${ICONS.trash}</button>`}`;
          if (tds[5].innerHTML !== actHtml) tds[5].innerHTML = actHtml;
        }
      });
      state.lastQueueHtml = html;
      return;
    }
  }
  if (force || html !== state.lastQueueHtml) {
    tbody.innerHTML = html;
    state.lastQueueHtml = html;
    bindRowDragEvents();
  }
}

function bindRowDragEvents() {
  const rows = el('queueBody').querySelectorAll('tr[data-job-id]');
  if (state.selectMode) {
    rows.forEach((row) => {
      row.addEventListener('mousedown', (e) => {
        if (e.target.closest('button')) return;
        e.preventDefault();
        const jid = row.dataset.jobId;
        state.isDragSelecting = true;
        const willSelect = !state.selectedIds.has(jid);
        state.dragSelectAction = willSelect ? 'add' : 'remove';
        if (willSelect) state.selectedIds.add(jid);
        else state.selectedIds.delete(jid);
        row.classList.toggle('selected-row', willSelect);
        updateSelectionUI();
      });
      row.addEventListener('mouseenter', () => {
        if (!state.isDragSelecting) return;
        const jid = row.dataset.jobId;
        const add = state.dragSelectAction === 'add';
        if (add) state.selectedIds.add(jid);
        else state.selectedIds.delete(jid);
        row.classList.toggle('selected-row', add);
        updateSelectionUI();
      });
    });
    return;
  }
  if (state.locked) return;
  rows.forEach((row) => {
    row.addEventListener('dragstart', (e) => {
      state.draggedJobId = row.dataset.jobId;
      e.dataTransfer.effectAllowed = 'move';
    });
    row.addEventListener('dragover', (e) => {
      e.preventDefault();
      row.classList.add('drag-over-row');
    });
    row.addEventListener('dragleave', () => {
      row.classList.remove('drag-over-row');
    });
    row.addEventListener('drop', async (e) => {
      e.preventDefault();
      row.classList.remove('drag-over-row');
      const targetId = row.dataset.jobId;
      if (!state.draggedJobId || state.draggedJobId === targetId) return;

      const ids = state.jobs.map((j) => j.id);
      const fromIdx = ids.indexOf(state.draggedJobId);
      const toIdx = ids.indexOf(targetId);
      if (fromIdx === -1 || toIdx === -1) return;

      const [moved] = ids.splice(fromIdx, 1);
      ids.splice(toIdx, 0, moved);
      state.draggedJobId = null;

      await fetch('/api/queue/reorder', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ordered_ids: ids }),
      });
      await refreshJobs();
    });
  });
}

window.selectJob = (jobId) => {
  const job = state.jobs.find((j) => j.id === jobId);
  if (!job) return;
  state.activeJobId = jobId;
  if (state.showAllFiles) {
    renderQueueTable(true);
    const grp = document.getElementById(`sub-group-${jobId}`);
    if (grp) grp.scrollIntoView({ behavior: 'smooth', block: 'start' });
    if (el('btnDownloadSrt')) el('btnDownloadSrt').disabled = !job.srt_path;
    return;
  }
  state.lastSubtitleKey = '';
  updateActiveSubtitleView(job);
  renderQueueTable(true);
};

function updateActiveSubtitleView(job) {
  const targetJobs = state.showAllFiles
    ? state.jobs.filter((j) => j.segments && j.segments.length > 0)
    : (job && job.segments && job.segments.length > 0 ? [job] : []);

  const titleSpan = el('activeFileTitle').querySelector('span');
  if (titleSpan) {
    if (state.showAllFiles) {
      titleSpan.textContent = `Subtitles: All Files (${targetJobs.length} files)`;
    } else {
      titleSpan.textContent = job ? `Subtitles: ${job.filename}` : 'Subtitles: Select a file below';
    }
  }

  const activeJobObj = job || state.jobs.find((j) => j.id === state.activeJobId);
  if (el('btnDownloadSrt')) el('btnDownloadSrt').disabled = !(activeJobObj && activeJobObj.srt_path);

  const totalSegs = targetJobs.reduce((acc, j) => acc + (j.segments ? j.segments.length : 0), 0);
  el('btnSaveEdits').disabled = totalSegs === 0;
  el('btnCopyAll').disabled = totalSegs === 0;

  const totalTrans = targetJobs.reduce(
    (acc, j) => acc + (j.segments || []).filter((s) => (s.translated_text || '').trim().length > 0).length,
    0
  );
  if (totalTrans > 0 && state.lastTransTotal === 0) {
    setSubViewMode('translated');
  }
  state.lastTransTotal = totalTrans;

  const key = `${state.showAllFiles}:` + targetJobs
    .map((j) => {
      const tc = (j.segments || []).filter((s) => (s.translated_text || '').trim().length > 0).length;
      return `${j.id}:${j.segments.length}:${tc}:${j.updated_at}`;
    })
    .join('|');

  if (key === state.lastSubtitleKey) return;
  state.lastSubtitleKey = key;

  const wrap = document.querySelector('.subtitle-table-wrap');
  const prevScroll = wrap ? wrap.scrollTop : 0;

  const tbody = el('subtitleBody');
  if (targetJobs.length === 0) {
    state.activeSegments = [];
    tbody.innerHTML = '<tr><td colspan="4" class="empty-row">No captions yet. Add files and click Auto Caption.</td></tr>';
    return;
  }

  state.activeSegments = targetJobs[0] ? JSON.parse(JSON.stringify(targetJobs[0].segments || [])) : [];
  let rowsHtml = '';

  const MAX_ALL_FILES_RENDER = 3;
  const renderList = state.showAllFiles ? targetJobs.slice(0, MAX_ALL_FILES_RENDER) : targetJobs;
  renderList.forEach((j) => {
    const segs = j.segments || [];
    if (!state.dirtyJobIds.has(j.id)) {
      state.editedSegmentsByJob[j.id] = segs;
    }
    const qNum = state.jobs.findIndex((x) => x.id === j.id) + 1;
    if (state.showAllFiles) {
      rowsHtml += `
        <tr class="file-group-row" id="sub-group-${j.id}">
          <td colspan="4">
            <div class="file-group-bar">
              <div><strong>#${qNum} ${escapeHtml(j.filename)}</strong><span class="file-group-meta">${segs.length} lines • ${j.source_lang} → ${j.target_lang}</span></div>
              ${j.srt_path ? `<button class="mini-btn" onclick="downloadJobSrt('${j.id}')">${ICONS.download}<span>Save SRT</span></button>` : ''}
            </div>
          </td>
        </tr>
      `;
    }
    rowsHtml += segs
      .map(
        (s, i) => `
        <tr>
          <td>${i + 1}</td>
          <td class="time-cell">${formatSrtTime(s.start)}<br/>--> ${formatSrtTime(s.end)}</td>
          <td class="col-orig"><textarea class="sub-input" rows="2" data-job-id="${j.id}" data-idx="${i}" data-field="text">${escapeHtml(s.text || '')}</textarea></td>
          <td class="col-trans"><textarea class="sub-input" rows="2" data-job-id="${j.id}" data-idx="${i}" data-field="translated_text" placeholder="Pending translation...">${escapeHtml(s.translated_text || '')}</textarea></td>
        </tr>
      `
      )
      .join('');
  });

  if (state.showAllFiles && targetJobs.length > MAX_ALL_FILES_RENDER) {
    rowsHtml += `<tr><td colspan="4" class="empty-row" style="color:#94a3b8;">Showing first ${MAX_ALL_FILES_RENDER} of ${targetJobs.length} files for smooth speed — click any file on the left (or <b>1 File</b>) to view &amp; edit.</td></tr>`;
  }
  tbody.innerHTML = rowsHtml;
  if (wrap && prevScroll > 0) wrap.scrollTop = prevScroll;

  tbody.querySelectorAll('.sub-input').forEach((inp) => {
    inp.addEventListener('input', (e) => {
      const jid = e.target.dataset.jobId;
      const idx = Number(e.target.dataset.idx);
      const field = e.target.dataset.field;
      if (state.editedSegmentsByJob[jid] && state.editedSegmentsByJob[jid][idx]) {
        state.editedSegmentsByJob[jid][idx][field] = e.target.value;
        state.dirtyJobIds.add(jid);
      }
      if (jid === state.activeJobId && state.activeSegments[idx]) {
        state.activeSegments[idx][field] = e.target.value;
      }
      scheduleAutoSave();
    });
  });
}

function escapeHtml(str) {
  return String(str).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

el('btnCopyAll').addEventListener('click', async () => {
  const targetJobs = state.showAllFiles
    ? state.jobs.filter((j) => j.segments && j.segments.length > 0)
    : state.jobs.filter((j) => j.id === state.activeJobId && j.segments && j.segments.length > 0);
  if (!targetJobs.length) return;

  const text = targetJobs
    .map((j) => {
      const segs = state.editedSegmentsByJob[j.id] || j.segments || [];
      const body = segs
        .map((s, i) => `${i + 1}\n${formatSrtTime(s.start)} --> ${formatSrtTime(s.end)}\n${s.translated_text || s.text}`)
        .join('\n\n');
      return state.showAllFiles ? `=== ${j.filename} ===\n${body}` : body;
    })
    .join('\n\n\n');

  await navigator.clipboard.writeText(text);
  el('statusLabel').textContent = `Copied subtitles (${targetJobs.length} file${targetJobs.length > 1 ? 's' : ''}) to clipboard!`;
});

let autoSaveTimer = null;
let autoSaveInFlight = false;
const PROJECT_STATE_KEY = 'ai_subtitle_studio_project_state_v1';

function saveProjectState() {
  try {
    const payload = {
      sourceLang: el('sourceLang') ? el('sourceLang').value : 'auto',
      targetLang: el('targetLang') ? el('targetLang').value : 'km',
      mainAsrEngine: el('mainAsrEngine') ? el('mainAsrEngine').value : 'sensevoice',
      activeJobId: state.activeJobId || null,
      subViewMode: state.subViewMode || 'both',
      showAllFiles: Boolean(state.showAllFiles),
    };
    localStorage.setItem(PROJECT_STATE_KEY, JSON.stringify(payload));
  } catch (_) {}
}

function restoreProjectState() {
  try {
    const raw = localStorage.getItem(PROJECT_STATE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (saved.sourceLang && el('sourceLang')) el('sourceLang').value = saved.sourceLang;
    if (saved.targetLang && el('targetLang')) el('targetLang').value = saved.targetLang;
    if (saved.mainAsrEngine && el('mainAsrEngine')) el('mainAsrEngine').value = saved.mainAsrEngine;
    if (saved.activeJobId) state.activeJobId = saved.activeJobId;
    if (typeof saved.showAllFiles === 'boolean') {
      state.showAllFiles = saved.showAllFiles;
      if (el('tabScopeAllFiles')) el('tabScopeAllFiles').classList.toggle('active', state.showAllFiles);
      if (el('tabScopeSingle')) el('tabScopeSingle').classList.toggle('active', !state.showAllFiles);
    }
    if (saved.subViewMode === 'translated' || saved.subViewMode === 'both') {
      state.subViewMode = saved.subViewMode;
      const panel = document.querySelector('.subtitle-panel');
      if (panel) panel.classList.toggle('translated-only', state.subViewMode === 'translated');
      if (el('tabViewBoth')) el('tabViewBoth').classList.toggle('active', state.subViewMode === 'both');
      if (el('tabViewTranslated')) el('tabViewTranslated').classList.toggle('active', state.subViewMode === 'translated');
    }
  } catch (_) {}
}

function scheduleAutoSave() {
  if (autoSaveTimer) clearTimeout(autoSaveTimer);
  el('statusLabel').textContent = 'Unsaved changes — auto-saving...';
  autoSaveTimer = setTimeout(() => {
    saveCurrentEdits({ silent: true });
  }, 1500);
}

async function saveCurrentEdits(opts = {}) {
  const silent = Boolean(opts && opts.silent);
  if (autoSaveInFlight) return;
  const idsToSave = state.dirtyJobIds.size > 0
    ? Array.from(state.dirtyJobIds)
    : (!silent && state.activeJobId ? [state.activeJobId] : []);
  if (!idsToSave.length) {
    saveProjectState();
    return;
  }

  autoSaveInFlight = true;
  try {
    for (const jid of idsToSave) {
      const segs = state.editedSegmentsByJob[jid];
      if (!segs) continue;
      await fetch(`/api/jobs/${jid}/segments`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ segments: segs }),
        keepalive: true,
      });
    }
    state.dirtyJobIds.clear();
    saveProjectState();
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, '0');
    const mm = String(now.getMinutes()).padStart(2, '0');
    const ss = String(now.getSeconds()).padStart(2, '0');
    el('statusLabel').textContent = silent
      ? `Auto-saved ${hh}:${mm}:${ss}`
      : `Saved project (${hh}:${mm}:${ss})`;
    if (!silent) refreshJobs();
  } catch (_) {
    if (!silent) el('statusLabel').textContent = 'Save failed — retrying automatically';
  } finally {
    autoSaveInFlight = false;
  }
}

window.addEventListener('beforeunload', () => {
  saveProjectState();
  if (state.dirtyJobIds.size > 0) {
    for (const jid of Array.from(state.dirtyJobIds)) {
      const segs = state.editedSegmentsByJob[jid];
      if (!segs) continue;
      fetch(`/api/jobs/${jid}/segments`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ segments: segs }),
        keepalive: true,
      }).catch(() => {});
    }
  }
});

// Safety auto-save loop every 15 seconds + persist dropdown changes immediately
setInterval(() => {
  if (state.dirtyJobIds.size > 0) saveCurrentEdits({ silent: true });
}, 15000);
['sourceLang', 'targetLang', 'mainAsrEngine'].forEach((id) => {
  if (el(id)) el(id).addEventListener('change', saveProjectState);
});
el('btnSaveEdits').addEventListener('click', saveCurrentEdits);

function setSubScope(showAll) {
  state.showAllFiles = showAll;
  state.lastSubtitleKey = '';
  const bAll = el('tabScopeAllFiles');
  const bSingle = el('tabScopeSingle');
  if (bAll) bAll.classList.toggle('active', showAll);
  if (bSingle) bSingle.classList.toggle('active', !showAll);
  const active = state.jobs.find((j) => j.id === state.activeJobId);
  updateActiveSubtitleView(active);
}

if (el('tabScopeAllFiles')) {
  el('tabScopeAllFiles').addEventListener('click', () => setSubScope(true));
}
if (el('tabScopeSingle')) {
  el('tabScopeSingle').addEventListener('click', () => setSubScope(false));
}

async function triggerDownload(relUrl, defaultName, fileTypeLabel = 'All Files (*.*)') {
  if (window.pywebview && window.pywebview.api && typeof window.pywebview.api.save_download === 'function') {
    const res = await window.pywebview.api.save_download(relUrl, defaultName, fileTypeLabel);
    if (res && res.ok) {
      el('statusLabel').textContent = `Saved: ${res.path}`;
    } else if (res && res.error) {
      el('statusLabel').innerHTML = `<span style="color:#fca5a5">Save failed: ${res.error}</span>`;
    }
    return;
  }
  window.location.href = relUrl;
}

window.downloadJobSrt = async (jobId) => {
  if (state.dirtyJobIds.has(jobId)) {
    await saveCurrentEdits();
  }
  const j = state.jobs.find((x) => x.id === jobId);
  const stem = j ? j.filename.replace(/\.[^/.]+$/, '') : 'subtitle';
  await triggerDownload(`/api/jobs/${jobId}/download/srt`, `${stem}.srt`, 'Subtitle Files (*.srt)');
};

window.cancelJob = async (jobId) => {
  await fetch(`/api/jobs/${jobId}/cancel`, { method: 'POST' });
  refreshJobs();
};

window.deleteJob = async (jobId) => {
  await fetch(`/api/jobs/${jobId}`, { method: 'DELETE' });
  state.jobs = state.jobs.filter((j) => j.id !== jobId);
  state.selectedIds.delete(jobId);
  state.dirtyJobIds.delete(jobId);
  if (state.editedSegmentsByJob) delete state.editedSegmentsByJob[jobId];
  if (state.activeJobId === jobId) {
    state.activeJobId = null;
    state.activeSegments = [];
    state.lastSubtitleKey = '';
    updateActiveSubtitleView(null);
  }
  updateSelectionUI();
  updateTtsFilesSummary();
  renderQueueTable(true);
  await refreshJobs();
};

if (el('btnDownloadSrt')) el('btnDownloadSrt').addEventListener('click', async () => {
  if (!state.activeJobId) return;
  if (state.activeSegments && state.activeSegments.length > 0) {
    await saveCurrentEdits();
  }
  const aj = state.jobs.find((x) => x.id === state.activeJobId);
  const astem = aj ? aj.filename.replace(/\.[^/.]+$/, '') : 'subtitle';
  await triggerDownload(`/api/jobs/${state.activeJobId}/download/srt`, `${astem}.srt`, 'Subtitle Files (*.srt)');
});

if (el('btnMergeSrt')) el('btnMergeSrt').addEventListener('click', async () => {
  if (state.dirtyJobIds.size > 0) {
    await saveCurrentEdits();
  }
  const readyJobs = state.jobs.filter((j) => j.segments && j.segments.length > 0);
  if (!readyJobs.length) {
    el('statusLabel').textContent = 'No subtitle files ready to merge yet.';
    return;
  }
  el('statusLabel').textContent = `Merging ${readyJobs.length} video(s) into 1 continuous SRT timeline...`;
  await triggerDownload('/api/download-merged-srt?translated_only=1', 'AI_Subtitle_Studio_Merged.srt', 'Subtitle Files (*.srt)');
});

el('btnDownloadAll').addEventListener('click', async () => {
  if (state.dirtyJobIds.size > 0) {
    await saveCurrentEdits();
  }
  const readyJobs = state.jobs.filter((j) => (j.segments && j.segments.length > 0) || j.srt_path);
  if (!readyJobs.length) {
    el('statusLabel').textContent = 'No subtitle files ready to save yet.';
    return;
  }
  const translatedJobs = readyJobs.filter(
    (j) => j.status === 'completed' || (j.segments && j.segments.some((s) => (s.translated_text || '').trim()))
  );
  const untranslatedCount = readyJobs.length - translatedJobs.length;
  if (translatedJobs.length > 0) {
    if (untranslatedCount > 0) {
      el('statusLabel').textContent = `Saving ${translatedJobs.length} translated SRT(s) (${untranslatedCount} file(s) not translated yet).`;
    } else {
      el('statusLabel').textContent = `Saving ${translatedJobs.length} translated SRT file(s) as ZIP...`;
    }
    await triggerDownload('/api/download-all?translated_only=1', 'AI_Subtitle_Studio_SRTs.zip', 'ZIP Archive (*.zip)');
  } else {
    el('statusLabel').textContent = `Saving ${readyJobs.length} captioned SRT file(s) (not translated yet)...`;
    await triggerDownload('/api/download-all', 'AI_Subtitle_Studio_SRTs.zip', 'ZIP Archive (*.zip)');
  }
});

// --- Settings & Help Modals ---
async function openSettingsModal() {
  const res = await fetch('/api/settings');
  const s = await res.json();
  if (el('setAsrEngine')) el('setAsrEngine').value = s.asr_engine || 'sensevoice';
  if (el('setDeepgramKey')) el('setDeepgramKey').value = s.deepgram_api_key || '';
  if (el('setGroqKey')) el('setGroqKey').value = s.groq_api_keys || '';
  if (el('setAutoChain')) el('setAutoChain').checked = s.auto_translate_after_caption !== false;
  el('setModel').value = s.preferred_model;
  el('setCompute').value = s.compute_mode;
  el('setBeam').value = s.beam_size;
  el('setProvider').value = s.translation_provider || 'auto';
  el('setApiKey').value = s.google_translate_api_key || '';
  el('setGeminiKeys').value = s.gemini_api_keys || '';
  el('setOpenaiKeys').value = s.openai_api_keys || '';
  el('setDeeplKeys').value = s.deepl_api_keys || '';
  el('setWhisperX').checked = s.enable_whisperx;
  el('setVad').checked = s.vad_filter;
  el('settingsModal').classList.remove('hidden');
}

el('btnSettings').addEventListener('click', openSettingsModal);
el('closeSettings').addEventListener('click', () => el('settingsModal').classList.add('hidden'));
el('btnHelp').addEventListener('click', () => el('helpModal').classList.remove('hidden'));
el('closeHelp').addEventListener('click', () => el('helpModal').classList.add('hidden'));

el('btnSaveSettings').addEventListener('click', async () => {
  await fetch('/api/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      asr_engine: el('setAsrEngine') ? el('setAsrEngine').value : 'sensevoice',
    deepgram_api_key: el('setDeepgramKey') ? el('setDeepgramKey').value.trim() : '',
    groq_api_keys: el('setGroqKey') ? el('setGroqKey').value.trim() : '',
    auto_translate_after_caption: el('setAutoChain') ? el('setAutoChain').checked : true,
    preferred_model: el('setModel').value,
      compute_mode: el('setCompute').value,
      beam_size: Number(el('setBeam').value),
      translation_provider: el('setProvider').value,
      google_translate_api_key: el('setApiKey').value,
      gemini_api_keys: el('setGeminiKeys').value,
      openai_api_keys: el('setOpenaiKeys').value,
      deepl_api_keys: el('setDeeplKeys').value,
      enable_whisperx: el('setWhisperX').checked,
      vad_filter: el('setVad').checked,
    }),
  });
  el('settingsModal').classList.add('hidden');
  el('statusLabel').textContent = 'Settings & API key pool saved!';
});

// --- Global Computer Keyboard Shortcuts ---
document.addEventListener('keydown', async (e) => {
  const tag = (document.activeElement?.tagName || '').toLowerCase();
  const inText = tag === 'input' || tag === 'textarea' || tag === 'select';

  if (e.ctrlKey && e.key.toLowerCase() === 'o') {
    e.preventDefault();
    openAddFilesDialog();
  } else if (e.ctrlKey && e.key === '1') {
    e.preventDefault();
    triggerAutoCaption();
  } else if (e.ctrlKey && e.key === '2') {
    e.preventDefault();
    triggerAutoTranslation();
  } else if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === 's') {
    e.preventDefault();
    await triggerDownload('/api/download-all', 'AI_Subtitle_Studio_SRTs.zip', 'ZIP Archive (*.zip)');
  } else if (e.ctrlKey && e.key.toLowerCase() === 's') {
    e.preventDefault();
    if (inText && state.activeJobId) {
      saveCurrentEdits();
    } else if (state.activeJobId) {
      const aj = state.jobs.find((x) => x.id === state.activeJobId);
  const astem = aj ? aj.filename.replace(/\.[^/.]+$/, '') : 'subtitle';
  await triggerDownload(`/api/jobs/${state.activeJobId}/download/srt`, `${astem}.srt`, 'Subtitle Files (*.srt)');
    }
  } else if (e.ctrlKey && e.key.toLowerCase() === 'l') {
    e.preventDefault();
    el('btnAutoLock').click();
  } else if (e.ctrlKey && e.key === ',') {
    e.preventDefault();
    openSettingsModal();
  } else if (e.key === 'Escape') {
    el('settingsModal').classList.add('hidden');
    el('helpModal').classList.add('hidden');
  } else if (!inText && (e.key === 'ArrowDown' || e.key === 'ArrowUp') && state.jobs.length > 0) {
    e.preventDefault();
    const curIdx = state.jobs.findIndex((j) => j.id === state.activeJobId);
    const nextIdx =
      e.key === 'ArrowDown'
        ? Math.min(state.jobs.length - 1, curIdx + 1)
        : Math.max(0, curIdx - 1);
    selectJob(state.jobs[nextIdx].id);
  }
});

// Init
restoreProjectState();
updateLockUI();
refreshJobs();
setInterval(refreshJobs, 2200);

// --- Learn More Toggle in Settings ---
const btnLearnMore = el('btnLearnMore');
if (btnLearnMore) {
  btnLearnMore.addEventListener('click', () => {
    const box = el('learnMoreBox');
    const isHidden = box.classList.toggle('hidden');
    btnLearnMore.textContent = isHidden ? 'Learn more...' : 'Hide guide';
  });
}



document.addEventListener('mouseup', () => {
  state.isDragSelecting = false;
});

window.onRowClick = (e, jobId) => {
  if (state.selectMode) return;
  selectJob(jobId);
};

window.pauseJob = async (jobId) => {
  await fetch(`/api/jobs/${jobId}/pause`, { method: 'POST' });
  refreshJobs();
};

window.resumeJob = async (jobId) => {
  await fetch(`/api/jobs/${jobId}/resume`, { method: 'POST' });
  refreshJobs();
};

function updateSelectionUI() {
  const count = state.selectedIds.size;
  const total = state.jobs.length;
  const btnMode = el('btnSelectMode');
  const lblMode = el('selectModeLabel');
  const group = el('selectActionsGroup');
  const btnDel = el('btnDeleteSelected');
  const lblDel = el('delSelectedLabel');
  const btnPauseSel = el('btnPauseSelected');
  const btnResumeSel = el('btnResumeSelected');
  const btnAll = el('btnSelectAll');
  const qSection = el('queueSection');

  if (btnMode) btnMode.classList.toggle('active', state.selectMode);
  if (lblMode) lblMode.textContent = state.selectMode ? 'Done' : 'Select';
  if (group) group.classList.toggle('hidden', !state.selectMode);
  if (qSection) qSection.classList.toggle('select-mode-active', state.selectMode);

  if (lblDel) lblDel.textContent = `Delete (${count})`;
  if (btnDel) btnDel.disabled = count === 0;
  if (btnPauseSel) btnPauseSel.disabled = count === 0;
  if (btnResumeSel) btnResumeSel.disabled = count === 0;

  if (btnAll) {
    const span = btnAll.querySelector('span');
    if (span) span.textContent = (total > 0 && count === total) ? 'Deselect All' : 'Select All';
  }
}

function toggleSelectMode() {
  state.selectMode = !state.selectMode;
  if (!state.selectMode) {
    state.selectedIds.clear();
  }
  updateSelectionUI();
  renderQueueTable(true);
}

function toggleSelectAll() {
  const total = state.jobs.length;
  if (total === 0) return;
  const selectAll = state.selectedIds.size < total;
  state.selectedIds.clear();
  if (selectAll) {
    state.jobs.forEach((j) => state.selectedIds.add(j.id));
  }
  updateSelectionUI();
  renderQueueTable(true);
}

if (el('btnSelectMode')) {
  el('btnSelectMode').addEventListener('click', toggleSelectMode);
}
if (el('btnSelectAll')) {
  el('btnSelectAll').addEventListener('click', toggleSelectAll);
}
if (el('btnPauseSelected')) {
  el('btnPauseSelected').addEventListener('click', async () => {
    const ids = Array.from(state.selectedIds);
    if (ids.length === 0) return;
    await fetch('/api/jobs/batch-pause', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job_ids: ids }),
    });
    refreshJobs();
  });
}
if (el('btnResumeSelected')) {
  el('btnResumeSelected').addEventListener('click', async () => {
    const ids = Array.from(state.selectedIds);
    if (ids.length === 0) return;
    await fetch('/api/jobs/batch-resume', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job_ids: ids }),
    });
    refreshJobs();
  });
}
if (el('btnDeleteSelected')) {
  el('btnDeleteSelected').addEventListener('click', async () => {
    const ids = Array.from(state.selectedIds);
    if (ids.length === 0) return;
    await fetch('/api/jobs/batch-delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job_ids: ids }),
    });
    const delSet = new Set(ids);
    state.jobs = state.jobs.filter((j) => !delSet.has(j.id));
    for (const jid of ids) {
      state.dirtyJobIds.delete(jid);
      if (state.editedSegmentsByJob) delete state.editedSegmentsByJob[jid];
    }
    if (ids.includes(state.activeJobId) || state.jobs.length === 0 || state.showAllFiles) {
      if (ids.includes(state.activeJobId) || state.jobs.length === 0) state.activeJobId = null;
      state.activeSegments = [];
      state.lastSubtitleKey = '';
      updateActiveSubtitleView(null);
    }
    state.selectedIds.clear();
    updateSelectionUI();
    updateTtsFilesSummary();
    renderQueueTable(true);
    await refreshJobs();
  });
}


function setSubViewMode(mode) {
  state.subViewMode = mode;
  const panel = document.querySelector('.subtitle-panel');
  const bBoth = el('tabViewBoth');
  const bTrans = el('tabViewTranslated');
  if (panel) panel.classList.toggle('translated-only', mode === 'translated');
  if (bBoth) bBoth.classList.toggle('active', mode === 'both');
  if (bTrans) bTrans.classList.toggle('active', mode === 'translated');
}

if (el('tabViewBoth')) {
  el('tabViewBoth').addEventListener('click', () => setSubViewMode('both'));
}
if (el('tabViewTranslated')) {
  el('tabViewTranslated').addEventListener('click', () => setSubViewMode('translated'));
}


async function loadMainAsrEngine() {
  try {
    const res = await fetch('/api/settings');
    const s = await res.json();
    if (el('mainAsrEngine')) el('mainAsrEngine').value = s.asr_engine || 'sensevoice';
  } catch (_) {}
}

if (el('mainAsrEngine')) {
  el('mainAsrEngine').addEventListener('change', async (e) => {
    const val = e.target.value;
    await fetch('/api/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ asr_engine: val }),
    });
    if (el('setAsrEngine')) el('setAsrEngine').value = val;
    el('statusLabel').textContent = `Auto Caption Engine: ${e.target.options[e.target.selectedIndex].text}`;
  });
}
loadMainAsrEngine();


if (el('navHome')) {
  el('navHome').addEventListener('click', () => {
    document.querySelectorAll('.nav-item').forEach((n) => n.classList.remove('active'));
    el('navHome').classList.add('active');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });
}
if (el('navBatch')) {
  el('navBatch').addEventListener('click', () => {
    document.querySelectorAll('.nav-item').forEach((n) => n.classList.remove('active'));
    el('navBatch').classList.add('active');
    el('queueSection').scrollIntoView({ behavior: 'smooth' });
  });
}
if (el('navAbout')) {
  el('navAbout').addEventListener('click', () => el('helpModal').classList.remove('hidden'));
}


// --- AI Khmer Voice (TTS) Studio ---
const ttsState = {
  edge_voices: [],
  gemini_voices: [],
  gemini_styles: [],
  has_azure: false,
  has_gemini: false,
  pollTimer: null,
  lastTextUrl: '',
};

function setTtsTab(tab) {
  const tabs = [
    ['ttsTabFiles', 'ttsPanelFiles', tab === 'files'],
    ['ttsTabText', 'ttsPanelText', tab === 'text'],
    ['ttsTabKeys', 'ttsPanelKeys', tab === 'keys'],
  ];
  tabs.forEach(([bid, pid, on]) => {
    const b = el(bid);
    const p = el(pid);
    if (b) b.classList.toggle('active', on);
    if (p) p.classList.toggle('hidden', !on);
  });
  const grid = el('ttsControlsGrid');
  if (grid) grid.classList.toggle('hidden', tab === 'keys');
}

function populateTtsVoices(engine) {
  const isGem = engine === 'gemini';
  const wrap = el('ttsStyleWrap');
  if (wrap) wrap.classList.toggle('hidden', !isGem);
  const badge = el('ttsServerBadge');
  if (badge) {
    badge.textContent =
      engine === 'gemini' ? 'Gemini TTS (Google AI)' : engine === 'azure' ? 'Azure AI Speech' : 'Edge TTS (Free)';
  }
  const vSel = el('ttsVoice');
  if (vSel) {
    const list = isGem ? ttsState.gemini_voices : ttsState.edge_voices;
    vSel.innerHTML = '';
    list.forEach((v) => {
      const opt = document.createElement('option');
      opt.value = v;
      opt.textContent = v;
      vSel.appendChild(opt);
    });
  }
  const sSel = el('ttsStyle');
  if (sSel && sSel.options.length === 0 && ttsState.gemini_styles.length > 0) {
    ttsState.gemini_styles.forEach((st) => {
      const opt = document.createElement('option');
      opt.value = st;
      opt.textContent = st;
      sSel.appendChild(opt);
    });
  }
}

function updateTtsFilesSummary() {
  const sumEl = el('ttsFilesSummary');
  if (!sumEl) return;
  const totalCount = state.jobs.length;
  const readyCount = state.jobs.filter((j) => j.segments && j.segments.length > 0).length;
  if (totalCount === 0) {
    sumEl.textContent = 'អត់មាន Files ទេ! មិនអាចបង្កើតសំឡេងបាន (សូមបញ្ចូល Files ឬចុច Ctrl+Z ដើម្បីទាញយកវិញ)។';
    sumEl.style.color = '#fca5a5';
  } else if (readyCount === 0) {
    sumEl.textContent = `មាន ${totalCount} file(s) តែមិនទាន់មាន Subtitle ទេ! សូមចុច Auto Caption / Translation ជាមុនសិន។`;
    sumEl.style.color = '#fde68a';
  } else {
    sumEl.textContent = `Ready: ${readyCount} file(s) with subtitles — will generate synced Khmer MP3 matching exact video duration.`;
    sumEl.style.color = '';
  }
}

async function openTtsModal() {
  try {
    const res = await fetch('/api/tts/options');
    const data = await res.json();
    ttsState.edge_voices = data.edge_voices || [];
    ttsState.gemini_voices = data.gemini_voices || [];
    ttsState.gemini_styles = data.gemini_styles || [];
    ttsState.has_azure = !!data.has_azure;
    ttsState.has_gemini = !!data.has_gemini;
    if (el('ttsEngine')) el('ttsEngine').value = data.engine || 'edge';
    populateTtsVoices(data.engine || 'edge');
    if (data.engine === 'gemini' && data.gemini_voice && el('ttsVoice')) el('ttsVoice').value = data.gemini_voice;
    if (data.engine !== 'gemini' && data.voice && el('ttsVoice')) el('ttsVoice').value = data.voice;
    if (data.gemini_style && el('ttsStyle')) el('ttsStyle').value = data.gemini_style;
    if (el('ttsSpeed')) { el('ttsSpeed').value = data.speed || 0; el('ttsSpeedVal').textContent = `${data.speed || 0}%`; }
    if (el('ttsPitch')) { el('ttsPitch').value = data.pitch || 0; el('ttsPitchVal').textContent = `${data.pitch || 0}%`; }
    if (el('ttsVol')) { el('ttsVol').value = data.volume || 150; el('ttsVolVal').textContent = `${data.volume || 150}%`; }
    if (el('ttsAzRegion')) el('ttsAzRegion').value = data.azure_region || 'southeastasia';
  } catch (_) {}

  updateTtsFilesSummary();
  el('ttsModal').classList.remove('hidden');
  pollTtsStatus();
}

function renderTtsOutputs(outputs) {
  const list = el('ttsOutputList');
  if (!list) return;
  if (!outputs || outputs.length === 0) {
    list.innerHTML = '';
    if (el('btnTtsDownloadAll')) el('btnTtsDownloadAll').disabled = true;
    return;
  }
  if (el('btnTtsDownloadAll')) el('btnTtsDownloadAll').disabled = false;
  list.innerHTML = outputs
    .map(
      (o) => `
      <div class="tts-output-row">
        <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${o.name}</span>
        <div style="display:flex;gap:6px;flex-shrink:0;">
          <button class="mini-btn" onclick="playTtsFile('${o.url}')">Play</button>
          <button class="mini-btn" onclick="downloadTtsFile('${o.url}', '${o.name.replace(/'/g, '')}')">Save MP3</button>
        </div>
      </div>`
    )
    .join('');
}

window.playTtsFile = (url) => {
  const au = el('ttsBatchAudio');
  if (!au) return;
  au.src = url;
  au.classList.remove('hidden');
  au.play().catch(() => {});
};

window.downloadTtsFile = async (url, name) => {
  await triggerDownload(url, name, 'MP3 Audio (*.mp3)');
};

async function pollTtsStatus() {
  try {
    const res = await fetch('/api/tts/status');
    const st = await res.json();
    const b = st.batch || {};
    const t = st.text || {};

    updateTtsFilesSummary();
    if (el('ttsBatchBar')) el('ttsBatchBar').style.width = `${b.pct || 0}%`;
    if (el('ttsBatchMsg')) {
      el('ttsBatchMsg').textContent = b.msg || 'Ready';
      el('ttsBatchMsg').style.color = b.ok === false ? '#fca5a5' : b.ok === true ? '#4ade80' : 'var(--muted)';
    }
    if (!b.running && b.ok === false && (b.code === 'no_files' || b.code === 'empty_text' || (b.msg || '').includes('អត់មាន Files'))) {
      if (ttsState.lastAlertMsg !== b.msg) {
        ttsState.lastAlertMsg = b.msg;
        showAppNotice(b.msg, 'error', 9000);
      }
    } else if (b.running) {
      ttsState.lastAlertMsg = '';
    }
    if (el('btnTtsStartAll')) el('btnTtsStartAll').disabled = !!b.running;
    if (el('btnTtsStopAll')) el('btnTtsStopAll').disabled = !b.running;
    if (b.outputs && b.outputs.length > 0) renderTtsOutputs(b.outputs);

    if (el('ttsTextBar')) el('ttsTextBar').style.width = `${t.pct || 0}%`;
    if (el('ttsTextMsg')) {
      el('ttsTextMsg').textContent = t.msg || 'Ready';
      el('ttsTextMsg').style.color = t.ok === false ? '#fca5a5' : t.ok === true ? '#4ade80' : 'var(--muted)';
    }
    if (el('btnTtsStartText')) el('btnTtsStartText').disabled = !!t.running;
    if (el('btnTtsStopText')) el('btnTtsStopText').disabled = !t.running;
    if (t.audio_url) {
      ttsState.lastTextUrl = t.audio_url;
      if (el('btnTtsDownloadText')) el('btnTtsDownloadText').disabled = false;
      const au = el('ttsTextAudio');
      if (au && au.dataset.src !== t.audio_url) {
        au.dataset.src = t.audio_url;
        au.src = t.audio_url;
        au.classList.remove('hidden');
      }
    }

    if (b.running || t.running) {
      if (!ttsState.pollTimer) {
        ttsState.pollTimer = setInterval(pollTtsStatus, 600);
      }
    } else if (ttsState.pollTimer) {
      clearInterval(ttsState.pollTimer);
      ttsState.pollTimer = null;
    }
  } catch (_) {}
}

if (el('btnOpenTts')) el('btnOpenTts').addEventListener('click', openTtsModal);
if (el('closeTts')) el('closeTts').addEventListener('click', () => el('ttsModal').classList.add('hidden'));
if (el('ttsTabFiles')) el('ttsTabFiles').addEventListener('click', () => setTtsTab('files'));
if (el('ttsTabText')) el('ttsTabText').addEventListener('click', () => setTtsTab('text'));
if (el('ttsTabKeys')) el('ttsTabKeys').addEventListener('click', () => setTtsTab('keys'));
if (el('ttsEngine')) {
  el('ttsEngine').addEventListener('change', (e) => {
    const eng = e.target.value;
    populateTtsVoices(eng);
    if ((eng === 'azure' && !ttsState.has_azure) || (eng === 'gemini' && !ttsState.has_gemini)) {
      setTtsTab('keys');
    }
  });
}
if (el('ttsSpeed')) el('ttsSpeed').addEventListener('input', (e) => { el('ttsSpeedVal').textContent = `${e.target.value}%`; });
if (el('ttsPitch')) el('ttsPitch').addEventListener('input', (e) => { el('ttsPitchVal').textContent = `${e.target.value}%`; });
if (el('ttsVol')) el('ttsVol').addEventListener('input', (e) => { el('ttsVolVal').textContent = `${e.target.value}%`; });

if (el('btnTtsStartAll')) {
  el('btnTtsStartAll').addEventListener('click', async () => {
    if (state.dirtyJobIds.size > 0) await saveCurrentEdits();
    const res = await fetch('/api/tts/start-all', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        engine: el('ttsEngine').value,
        voice: el('ttsVoice').value,
        gemini_style: el('ttsStyle').value,
        speed: Number(el('ttsSpeed').value),
        pitch: Number(el('ttsPitch').value),
        volume: Number(el('ttsVol').value),
      }),
    });
    const data = await res.json();
    if (!data.ok) {
      const errMsg = data.error || 'Could not start voice generation.';
      if (el('ttsBatchMsg')) {
        el('ttsBatchMsg').textContent = errMsg;
        el('ttsBatchMsg').style.color = '#fca5a5';
      }
      showAppNotice(errMsg, 'error', 8000);
      if (data.need_key) setTtsTab('keys');
      return;
    }
    pollTtsStatus();
  });
}

if (el('btnTtsDownloadAll')) {
  el('btnTtsDownloadAll').addEventListener('click', async () => {
    await triggerDownload('/api/tts/download-all', 'AI_Khmer_Voices_MP3.zip', 'ZIP Archive (*.zip)');
  });
}

if (el('btnTtsStartText')) {
  el('btnTtsStartText').addEventListener('click', async () => {
    const res = await fetch('/api/tts/text', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text: el('ttsTextInput').value,
        engine: el('ttsEngine').value,
        voice: el('ttsVoice').value,
        gemini_style: el('ttsStyle').value,
        speed: Number(el('ttsSpeed').value),
        pitch: Number(el('ttsPitch').value),
        volume: Number(el('ttsVol').value),
      }),
    });
    const data = await res.json();
    if (!data.ok) {
      if (el('ttsTextMsg')) {
        el('ttsTextMsg').textContent = data.error || 'Could not generate audio.';
        el('ttsTextMsg').style.color = '#fca5a5';
      }
      if (data.need_key) setTtsTab('keys');
      return;
    }
    pollTtsStatus();
  });
}

if (el('btnTtsDownloadText')) {
  el('btnTtsDownloadText').addEventListener('click', async () => {
    if (!ttsState.lastTextUrl) return;
    await triggerDownload(ttsState.lastTextUrl, 'khmer_voice.mp3', 'MP3 Audio (*.mp3)');
  });
}

if (el('btnTtsVerifyKeys')) {
  el('btnTtsVerifyKeys').addEventListener('click', async () => {
    const msg = el('ttsKeyMsg');
    msg.style.color = 'var(--muted)';
    msg.textContent = 'Verifying API keys...';
    const res = await fetch('/api/tts/verify-keys', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        azure_key: el('ttsAzKey').value.trim(),
        azure_region: el('ttsAzRegion').value.trim() || 'southeastasia',
        gemini_key: el('ttsGmKey').value.trim(),
      }),
    });
    const data = await res.json();
    if (!data.ok) {
      msg.style.color = '#fca5a5';
      msg.textContent = (data.errors || ['Verification failed']).join(' | ');
      return;
    }
    ttsState.has_azure = !!data.has_azure;
    ttsState.has_gemini = !!data.has_gemini;
    msg.style.color = '#4ade80';
    msg.textContent = 'Verified & saved successfully!';
  });
}


// --- TTS Stop Buttons ---
if (el('btnTtsStopAll')) {
  el('btnTtsStopAll').addEventListener('click', async () => {
    el('btnTtsStopAll').disabled = true;
    if (el('ttsBatchMsg')) el('ttsBatchMsg').textContent = 'Stopping...';
    await fetch('/api/tts/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: 'batch' }),
    });
  });
}
if (el('btnTtsStopText')) {
  el('btnTtsStopText').addEventListener('click', async () => {
    el('btnTtsStopText').disabled = true;
    if (el('ttsTextMsg')) el('ttsTextMsg').textContent = 'Stopping...';
    await fetch('/api/tts/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: 'text' }),
    });
  });
}

// ---------------------------------------------------------------------------
// Video Studio (Batch 9:16/16:9, Text, Watermark, System Font, Image, 480p-4K)
// ---------------------------------------------------------------------------
const vsState = {
  removeVoice: false,
  cleanBgReadyIds: new Set(),
  aspectRatio: '9:16',
  textX: 0.5,
  textY: 0.82,
  wmX: 0.5,
  wmY: 0.10,
  imageX: 0.82,
  imageY: 0.15,
  imageScale: 0.20,
  imageOpacity: 0.90,
  imagePath: '',
  imageUrl: '',
  imageName: '',
  fontsLoaded: false,
  pollTimer: null,
  activeJobId: null,
  assetsByJob: {},
  subsByJob: {},
  subY: 0.88,
  audioModeAutoSet: false,
  blurX: 0.5,
  blurY: 0.86,
  blurW: 0.85,
  blurH: 0.12,
  blurStrength: 18,
};

function vsFormatTime(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, '0')}`;
}

function vsIsVideoJob(j) {
  const name = (j.filename || '').toLowerCase();
  return /\.(mp4|mov|mkv|avi|webm|m4v)$/.test(name) || j.media_type === 'video';
}

function vsGetQueuedJobs() {
  return (state.jobs || []).filter(j => j && j.id && vsIsVideoJob(j));
}

async function vsRefreshJobAssets() {
  try {
    const res = await fetch('/api/video/job-assets');
    const data = await res.json();
    const map = {};
    let srtReady = 0;
    let mp3Ready = 0;
    const list = data.jobs || [];
    list.forEach(item => {
      map[item.id] = item;
      if (item.has_srt) srtReady++;
      if (item.has_mp3) mp3Ready++;
    });
    vsState.assetsByJob = map;

    const total = vsGetQueuedJobs().length;
    const bSrt = el('vsBadgeSrt');
    const bMp3 = el('vsBadgeMp3');
    if (bSrt) {
      bSrt.textContent = `SRT: ${srtReady}/${total}`;
      bSrt.classList.toggle('ready', srtReady > 0);
    }
    if (bMp3) {
      bMp3.textContent = `AI MP3: ${mp3Ready}/${total}`;
      bMp3.classList.toggle('ready', mp3Ready > 0);
    }

    // Auto-select connected AI Voice & SRT on first open if already generated
    if (!vsState.audioModeAutoSet) {
      vsState.audioModeAutoSet = true;
      if (mp3Ready > 0 && el('vsVideoVol') && el('vsAiVol')) { el('vsVideoVol').value = '0'; if (el('vsVideoVolVal')) el('vsVideoVolVal').textContent = '0%'; el('vsAiVol').value = '100'; if (el('vsAiVolVal')) el('vsAiVolVal').textContent = '100%'; }
      if (srtReady > 0 && el('vsBurnSubs')) {
        el('vsBurnSubs').checked = true;
        if (el('vsSubControls')) el('vsSubControls').classList.remove('hidden');
      }
    }
    vsPopulateJobsLabels();
    vsSyncPreviewAudioSrc();
    vsUpdateLiveSubCue();
  } catch (e) {
    // ignore
  }
}

function vsPopulateJobsLabels() {
  const listEl = el('vsLayerFilesList');
  if (!listEl) return;
  const jobs = vsGetQueuedJobs();
  listEl.innerHTML = '';
  if (!jobs.length) {
    const empty = document.createElement('div');
    empty.style.cssText = 'font-size:11px;color:#94a3b8;padding:4px 2px;';
    empty.textContent = 'No video files in queue';
    listEl.appendChild(empty);
    return;
  }
  jobs.forEach((j, idx) => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'vs-layer-file-item' + (j.id === vsState.activeJobId ? ' active' : '');
    const nameSpan = document.createElement('span');
    nameSpan.className = 'vs-layer-file-name';
    nameSpan.textContent = `${idx + 1}. ${j.filename}`;
    btn.appendChild(nameSpan);
    const a = vsState.assetsByJob[j.id];
    const flags = [];
    if (a?.has_srt) flags.push('SRT✓');
    if (a?.has_mp3) flags.push('MP3✓');
    if (flags.length) {
      const bSpan = document.createElement('span');
      bSpan.className = 'vs-layer-file-badges';
      bSpan.textContent = flags.join(' ');
      btn.appendChild(bSpan);
    }
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      vsLoadPreview(j.id);
      vsPopulateJobsLabels();
    });
    listEl.appendChild(btn);
  });
}

async function vsLoadJobSubtitles(jobId) {
  if (!jobId) return;
  try {
    const res = await fetch(`/api/video/subtitles/${encodeURIComponent(jobId)}`);
    const data = await res.json();
    vsState.subsByJob[jobId] = data.segments || [];
    vsUpdateLiveSubCue();
  } catch (e) {
    vsState.subsByJob[jobId] = [];
  }
}

function vsSyncPreviewAudioSrc() {
  const aud = el('vsPreviewAudio');
  const bgAud = el('vsPreviewCleanBgAudio');
  const vid = el('vsPreviewVideo');
  const voiceTrack = el('vsTrackVoiceBar');
  if (!aud || !vid) return;
  const vPct = parseInt(el('vsVideoVol')?.value ?? '100', 10);
  const aPct = parseInt(el('vsAiVol')?.value ?? '100', 10);
  const vGain = Math.max(0, Math.min(2, vPct / 100));
  const aGain = Math.max(0, Math.min(2, aPct / 100));

  const hasCleanBg = !!(vsState.activeJobId && vsState.cleanBgReadyIds && vsState.cleanBgReadyIds.has(vsState.activeJobId));
  if (hasCleanBg && bgAud) {
    vid.muted = true; // Silence original vocals completely during preview!
    const bgUrl = `/api/video/clean-bg/${encodeURIComponent(vsState.activeJobId)}`;
    if (!bgAud.getAttribute('src') || !bgAud.getAttribute('src').startsWith(bgUrl)) {
      bgAud.setAttribute('src', `${bgUrl}?v=${Date.now().toString(36).slice(-4)}`);
      bgAud.load();
    }
    bgAud.onerror = () => {
      vid.muted = (vGain <= 0.001);
      vid.volume = Math.min(1.0, vGain);
    };
    bgAud.muted = (vGain <= 0.001);
    bgAud.volume = Math.min(1.0, vGain);
    if (!vid.paused && vGain > 0.001) {
      bgAud.currentTime = vid.currentTime || 0;
      bgAud.play().catch(() => {});
    }
  } else {
    if (bgAud) { bgAud.pause(); bgAud.removeAttribute('src'); }
    vid.muted = (vGain <= 0.001);
    vid.volume = Math.min(1.0, vGain);
  }

  const a = vsState.assetsByJob[vsState.activeJobId];
  const hasMp3 = !!(a && a.has_mp3);
  if (hasMp3 && aGain > 0.001) {
    const url = `${a.mp3_url}?v=${Date.now().toString(36).slice(-4)}`;
    if (!aud.getAttribute('src') || !aud.getAttribute('src').startsWith(a.mp3_url)) {
      aud.setAttribute('src', url);
      aud.load();
    }
    aud.muted = false;
    aud.volume = Math.min(1.0, aGain);
    if (voiceTrack) voiceTrack.textContent = `Video ${vPct}% • AI Audio ${aPct}%`;
  } else {
    aud.pause();
    aud.removeAttribute('src');
    if (voiceTrack) voiceTrack.textContent = `Video ${vPct}% • AI Audio ${hasMp3 ? 'Muted' : 'No MP3'}`;
  }
}

function vsUpdateLiveSubCue() {
  const subEl = el('vsOverlaySub');
  const subTrack = el('vsTrackSubBar');
  const vid = el('vsPreviewVideo');
  if (!subEl) return;
  const enabled = !!el('vsBurnSubs')?.checked;
  if (!enabled) {
    subEl.classList.add('hidden');
    if (subTrack) subTrack.textContent = 'Off';
    return;
  }
  const segs = vsState.subsByJob[vsState.activeJobId] || [];
  if (subTrack) subTrack.textContent = segs.length ? `${segs.length} lines (Burn SRT)` : 'No SRT yet';
  const t = vid ? (vid.currentTime || 0) : 0;
  const source = el('vsSubSource')?.value || 'translated';
  let activeTxt = '';
  for (let i = 0; i < segs.length; i++) {
    const s = segs[i];
    if (t >= (s.start || 0) && t <= (s.end || 0)) {
      activeTxt = source === 'original' ? (s.text || '') : ((s.translated_text || '').trim() || s.text || '');
      break;
    }
  }
  if (!activeTxt && segs.length && t === 0) {
    const s0 = segs[0];
    activeTxt = source === 'original' ? (s0.text || '') : ((s0.translated_text || '').trim() || s0.text || '');
  }
  if (!activeTxt) {
    subEl.classList.add('hidden');
    return;
  }
  const stage = el('vsStage');
  const stageH = (stage && stage.clientHeight) ? stage.clientHeight : 460;
  const sz = parseInt(el('vsSubSize')?.value || '24', 10);
  subEl.textContent = activeTxt;
  subEl.style.left = '50%';
  subEl.style.top = `${vsState.subY * 100}%`;
  subEl.style.fontSize = `${Math.max(10, Math.round(sz * (stageH / 1080.0)))}px`;
  subEl.style.color = el('vsSubColor')?.value || '#ffffff';
  subEl.classList.remove('hidden');
}

function vsApplyVideoFilters() {
  const vid = el('vsPreviewVideo');
  const aud = el('vsPreviewAudio');
  if (!vid) return;
  const fit = el('vsFitMode')?.value || 'fit';
  const flip = !!el('vsFlipH')?.checked;
  const spd = parseFloat(el('vsVideoSpeed')?.value || '1');
  const br = 1 + parseFloat(el('vsBright')?.value || '0') / 100;
  const co = parseFloat(el('vsContrast')?.value || '100') / 100;
  const sa = parseFloat(el('vsSat')?.value || '100') / 100;
  vid.style.objectFit = fit === 'fill' ? 'cover' : 'contain';
  const zm = Math.max(1.0, parseFloat(el('vsVideoZoom')?.value || '100') / 100);
  vid.style.transform = `${flip ? 'scaleX(-1) ' : ''}scale(${zm.toFixed(2)})`;
  vid.style.filter = `brightness(${br.toFixed(2)}) contrast(${co.toFixed(2)}) saturate(${sa.toFixed(2)})`;
  vid.playbackRate = spd;
  if (aud) aud.playbackRate = spd;
}


async function vsApplySelectedFont() {
  const sel = el('vsFontSelect');
  const fontPath = sel ? sel.value : '';
  const targets = [el('vsOverlayText'), el('vsOverlayWm'), el('vsOverlaySub')];
  if (!fontPath) {
    targets.forEach(t => { if (t) t.style.fontFamily = ''; });
    return;
  }
  const famName = 'VSUserFont_' + btoa(unescape(encodeURIComponent(fontPath))).replace(/[^a-zA-Z0-9]/g, '').slice(-16);
  try {
    if (!document.fonts || !Array.from(document.fonts).some(f => f.family === famName && f.status === 'loaded')) {
      const ff = new FontFace(famName, `url("/api/video/font-file?path=${encodeURIComponent(fontPath)}")`);
      await ff.load();
      document.fonts.add(ff);
    }
    targets.forEach(t => { if (t) t.style.fontFamily = `"${famName}", "Noto Sans Khmer", sans-serif`; });
  } catch (e) {
    const opt = sel.options[sel.selectedIndex];
    const fallbackName = opt ? opt.textContent : '';
    targets.forEach(t => { if (t) t.style.fontFamily = fallbackName ? `"${fallbackName}", "Noto Sans Khmer", sans-serif` : ''; });
  }
}


async function vsUploadImageFile(file) {
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file, file.name || 'pasted_image.png');
  if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Loading image...';
  try {
    const res = await fetch('/api/video/upload-image', { method: 'POST', body: fd });
    const data = await res.json();
    if (data.ok) {
      vsState.imagePath = data.path;
      vsState.imageUrl = data.url;
      vsState.imageName = data.name || 'pasted_image.png';
      if (el('vsImgControls')) el('vsImgControls').classList.remove('hidden');
      if (el('vsBtnClearImage')) el('vsBtnClearImage').classList.remove('hidden');
      vsApplyOverlayPositions();
      if (el('vsStatusMsg')) el('vsStatusMsg').textContent = `Image added: ${vsState.imageName}`;
    } else {
      if (el('vsStatusMsg')) el('vsStatusMsg').textContent = data.detail || 'Failed to load image.';
    }
  } catch (err) {
    if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Failed to load image.';
  }
}

function vsUpdateBlurBox() {
  const bEl = el('vsOverlayBlur');
  const bTrack = el('vsTrackBlurBar');
  const on = !!el('vsBlurEnabled')?.checked;
  if (!bEl) return;
  if (!on) {
    bEl.classList.add('hidden');
    if (bTrack) bTrack.textContent = 'Off';
    return;
  }
  bEl.style.left = `${vsState.blurX * 100}%`;
  bEl.style.top = `${vsState.blurY * 100}%`;
  bEl.style.width = `${Math.round(vsState.blurW * 100)}%`;
  bEl.style.height = `${Math.round(vsState.blurH * 100)}%`;
  const bCol = el('vsBlurColor')?.value || '#0f172a';
  const bOp = parseInt(el('vsBlurOpacity')?.value ?? '22', 10) / 100;
  bEl.style.backgroundColor = vsHexToRgba(bCol, bOp);
  bEl.style.backdropFilter = `blur(${vsState.blurStrength}px)`;
  bEl.style.webkitBackdropFilter = `blur(${vsState.blurStrength}px)`;
  bEl.classList.remove('hidden');
  if (bTrack) bTrack.textContent = `On (${Math.round(vsState.blurW * 100)}% × ${Math.round(vsState.blurH * 100)}%)`;
}


function vsUpdateEstSize() {
  const br = parseFloat(el('vsBitrate')?.value || '0');
  const codec = el('vsCodec')?.value || 'h264';
  const res = el('vsResolution')?.value || '1080p';
  const fps = parseInt(el('vsFps')?.value || '30', 10);
  const spd = Math.max(0.5, parseFloat(el('vsVideoSpeed')?.value || '1'));
  if (el('vsBitrateVal')) el('vsBitrateVal').textContent = br <= 0 ? 'Auto' : `${br} Mbps`;

  const autoMap = { '480p': 2.0, '720p': 4.5, '1080p': 8.0, '2k': 16.0, '4k': 32.0 };
  let effMbps = br > 0 ? br : (autoMap[res] || 8.0) * (fps >= 60 ? 1.45 : 1.0);
  if (br <= 0 && codec === 'h265') effMbps *= 0.62;

  const jobs = vsGetQueuedJobs();
  let totalSec = jobs.reduce((acc, j) => acc + (parseFloat(j.duration_sec || 0) || 0), 0);
  totalSec = totalSec / spd;
  const estMb = totalSec > 0 ? (totalSec * (effMbps + 0.128)) / 8.0 : 0;

  if (el('vsEstSize')) {
    if (totalSec <= 0) {
      el('vsEstSize').textContent = `Rate: ${effMbps.toFixed(1)} Mbps`;
    } else if (estMb >= 1024) {
      el('vsEstSize').textContent = `Est. Size: ~${(estMb / 1024).toFixed(2)} GB (${Math.round(totalSec)}s)`;
    } else {
      el('vsEstSize').textContent = `Est. Size: ~${estMb.toFixed(1)} MB (${Math.round(totalSec)}s)`;
    }
  }
  if (el('vsQualityHint')) {
    if (codec === 'h265') el('vsQualityHint').textContent = 'H.265: Sharp & Small Size';
    else if (br <= 0) el('vsQualityHint').textContent = 'Sharp (Auto CRF 20)';
    else if (br >= 12) el('vsQualityHint').textContent = 'Very High Clarity';
    else if (br >= 6) el('vsQualityHint').textContent = 'High Clarity';
    else el('vsQualityHint').textContent = 'Compact Size';
  }
}


function vsHexToRgba(hex, alpha) {
  const h = (hex || '#000000').replace('#', '');
  const full = h.length === 3 ? h.split('').map(c => c + c).join('') : h.padEnd(6, '0').slice(0, 6);
  const r = parseInt(full.slice(0, 2), 16) || 0;
  const g = parseInt(full.slice(2, 4), 16) || 0;
  const b = parseInt(full.slice(4, 6), 16) || 0;
  return `rgba(${r}, ${g}, ${b}, ${Math.max(0, Math.min(1, alpha)).toFixed(2)})`;
}

function vsRgbToHex(rgb) {
  if (!rgb) return '';
  if (rgb.startsWith('#')) return rgb;
  const mm = rgb.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)/i);
  if (!mm) return '';
  return '#' + [mm[1], mm[2], mm[3]].map(v => Math.max(0, Math.min(255, parseInt(v, 10))).toString(16).padStart(2, '0')).join('');
}

function vsExtractWmRuns() {
  const ed = el('vsWmRichInput');
  if (!ed) return [];
  const defStroke = el('vsWmStrokeColor')?.value || '#ffffff';
  const runs = [];
  const walk = (node, style) => {
    if (node.nodeType === 3) {
      const txt = node.nodeValue || '';
      if (txt) runs.push({ ...style, text: txt });
      return;
    }
    if (node.nodeType !== 1) return;
    const tag = (node.tagName || '').toLowerCase();
    if (tag === 'br') {
      runs.push({ ...style, text: '\n' });
      return;
    }
    const next = { ...style };
    if (node.dataset) {
      if (node.dataset.color) next.color = node.dataset.color;
      if (node.dataset.strokeColor) next.strokeColor = node.dataset.strokeColor;
      if (node.dataset.font) next.font = node.dataset.font;
    }
    if (node.style) {
      if (node.style.color) next.color = vsRgbToHex(node.style.color) || next.color;
      if (node.style.fontFamily) next.font = node.style.fontFamily.replace(/['"]/g, '').trim();
      if (node.style.fontWeight === '700' || node.style.fontWeight === '800' || node.style.fontWeight === 'bold') next.bold = true;
      if (node.style.fontWeight === '400' || node.style.fontWeight === 'normal') next.bold = false;
      if (node.style.fontStyle === 'italic') next.italic = true;
    }
    if (tag === 'b' || tag === 'strong') next.bold = true;
    if (tag === 'i' || tag === 'em') next.italic = true;
    if (node.childNodes) {
      node.childNodes.forEach(c => walk(c, next));
    }
  };
  walk(ed, { color: '#ffffff', strokeColor: defStroke, font: '', bold: true, italic: false });
  return runs;
}

function vsApplyOverlayAnim(node, anim, speed) {
  if (!node) return;
  const spd = Math.max(0.2, Math.min(3.0, parseFloat(speed || '1') || 1));
  const map = {
    float:  ['vsAnimFloat',  3.0, 'ease-in-out'],
    drift:  ['vsAnimDrift',  4.0, 'ease-in-out'],
    fly_lr: ['vsAnimFlyLr',  5.0, 'linear'],
    bounce: ['vsAnimBounce', 1.6, 'ease-in-out'],
    orbit:  ['vsAnimOrbit',  3.5, 'linear'],
    spin:   ['vsAnimSpin',   3.0, 'linear'],
    sway:   ['vsAnimSway',   2.4, 'ease-in-out'],
    pulse:  ['vsAnimPulse',  1.8, 'ease-in-out'],
  };
  const spec = map[anim];
  if (!spec) {
    node.style.animation = 'none';
    return;
  }
  const dur = Math.max(0.25, spec[1] / spd).toFixed(2);
  node.style.animation = `${spec[0]} ${dur}s ${spec[2]} infinite`;
}

function vsSyncOverlays() {
  return vsApplyOverlayPositions();
}

function vsApplyOverlayPositions() {
  const stage = el('vsStage');
  if (!stage) return;
  const stageH = stage.clientHeight || (vsState.aspectRatio === '9:16' ? 460 : 360);
  const scaleRef = stageH / 1080.0;

  // Normal Text
  const textVal = (el('vsTextInput')?.value || '').trim();
  const txtEl = el('vsOverlayText');
  const txtTrack = el('vsTrackTextBar');
  if (txtEl) {
    if (textVal) {
      const sz = parseInt(el('vsTextSize')?.value || '42', 10);
      const op = parseInt(el('vsTextOpacity')?.value || '100', 10) / 100;
      const col = el('vsTextColor')?.value || '#ffffff';
      txtEl.textContent = textVal;
      txtEl.style.left = `${vsState.textX * 100}%`;
      txtEl.style.top = `${vsState.textY * 100}%`;
      txtEl.style.fontSize = `${Math.max(10, Math.round(sz * scaleRef))}px`;
      txtEl.style.color = col;
      txtEl.style.opacity = String(op);
      vsApplyOverlayAnim(txtEl, el('vsTextAnim')?.value || 'none', el('vsTextAnimSpeed')?.value || '1');
      txtEl.classList.remove('hidden');
      if (txtTrack) txtTrack.textContent = textVal;
    } else {
      txtEl.classList.add('hidden');
      if (txtTrack) txtTrack.textContent = 'Off';
    }
  }

  // Unified Rich Text / Watermark (Single Box + Per-Selection Color/Font + Background/Glow/Shadow)
  const wmRuns = vsExtractWmRuns();
  const wmPlain = wmRuns.map(r => r.text).join('').trim();
  const wmEl = el('vsOverlayWm');
  const wmTrack = el('vsTrackWmBar');
  if (wmEl) {
    if (wmPlain) {
      const sz = parseInt(el('vsWmSize')?.value || '34', 10);
      const op = parseInt(el('vsWmOpacity')?.value || '100', 10) / 100;
      const stW = Math.max(0, parseInt(el('vsWmStrokeW')?.value || '3', 10));
      const defStrokeCol = el('vsWmStrokeColor')?.value || '#ffffff';
      const strokePx = stW > 0 ? Math.max(0.5, Math.min(4.5, stW * scaleRef * 0.75)).toFixed(1) : '0';

      const bgOn = !!el('vsWmBgEnabled')?.checked;
      const bgCol = el('vsWmBgColor')?.value || '#000000';
      const bgOp = parseInt(el('vsWmBgOpacity')?.value ?? '65', 10) / 100;

      const glowOn = !!el('vsWmGlowEnabled')?.checked;
      const glowCol = el('vsWmGlowColor')?.value || '#38bdf8';
      const glowBlur = Math.max(2, Math.round(parseInt(el('vsWmGlowBlur')?.value || '12', 10) * scaleRef * 1.2));

      const shadOn = !!el('vsWmShadowEnabled')?.checked;
      const shadCol = el('vsWmShadowColor')?.value || '#000000';
      const shadBlur = Math.max(1, Math.round(parseInt(el('vsWmShadowBlur')?.value || '6', 10) * scaleRef * 1.2));

      const shadows = [];
      if (glowOn) {
        shadows.push(`0 0 ${glowBlur}px ${glowCol}`);
        shadows.push(`0 0 ${Math.round(glowBlur * 1.7)}px ${glowCol}`);
      }
      if (shadOn) {
        const off = Math.max(1, Math.round(shadBlur * 0.45));
        shadows.push(`${off}px ${off}px ${shadBlur}px ${shadCol}`);
      }

      wmEl.innerHTML = '';
      wmRuns.forEach(r => {
        if (r.text === '\n') {
          wmEl.appendChild(document.createElement('br'));
          return;
        }
        const sp = document.createElement('span');
        sp.textContent = r.text;
        sp.style.color = r.color || '#ffffff';
        sp.style.fontWeight = r.bold ? '700' : '400';
        sp.style.lineHeight = '1.35';
        sp.style.fontStyle = r.italic ? 'italic' : 'normal';
        if (r.font) sp.style.fontFamily = `'${r.font}', sans-serif`;
        const sc = r.strokeColor || defStrokeCol;
        if (stW > 0) {
          sp.style.webkitTextStroke = `${strokePx}px ${sc}`;
          sp.style.paintOrder = 'stroke fill';
        } else {
          sp.style.webkitTextStroke = '0px transparent';
        }
        if (shadows.length) sp.style.textShadow = shadows.join(', ');
        wmEl.appendChild(sp);
      });

      if (bgOn) {
        wmEl.style.backgroundColor = vsHexToRgba(bgCol, bgOp);
        wmEl.style.padding = `${Math.max(3, Math.round(6 * scaleRef))}px ${Math.max(6, Math.round(14 * scaleRef))}px`;
        wmEl.style.borderRadius = `${Math.max(4, Math.round(8 * scaleRef))}px`;
      } else {
        wmEl.style.backgroundColor = 'transparent';
        wmEl.style.padding = '0px';
      }

      wmEl.style.left = `${vsState.wmX * 100}%`;
      wmEl.style.top = `${vsState.wmY * 100}%`;
      wmEl.style.fontSize = `${Math.max(10, Math.round(sz * scaleRef))}px`;
      wmEl.style.opacity = String(op);
      wmEl.style.display = 'inline-block';
      wmEl.style.whiteSpace = 'pre';
      vsApplyOverlayAnim(wmEl, el('vsWmAnim')?.value || 'none', el('vsWmAnimSpeed')?.value || '1');
      wmEl.classList.remove('hidden');
      if (wmTrack) wmTrack.textContent = wmPlain.slice(0, 40);
    } else {
      wmEl.classList.add('hidden');
      if (wmTrack) wmTrack.textContent = 'Off';
    }
  }

  // Image Overlay
  const imgEl = el('vsOverlayImg');
  const imgTrack = el('vsTrackImgBar');
  if (imgEl) {
    if (vsState.imageUrl) {
      if (imgEl.getAttribute('src') !== vsState.imageUrl) imgEl.setAttribute('src', vsState.imageUrl);
      imgEl.style.left = `${vsState.imageX * 100}%`;
      imgEl.style.top = `${vsState.imageY * 100}%`;
      imgEl.style.width = `${Math.round(vsState.imageScale * 100)}%`;
      imgEl.style.opacity = String(vsState.imageOpacity);
      vsApplyOverlayAnim(imgEl, el('vsImgAnim')?.value || 'none', el('vsImgAnimSpeed')?.value || '1');
      imgEl.classList.remove('hidden');
      if (imgTrack) imgTrack.textContent = vsState.imageName || 'Image';
    } else {
      imgEl.classList.add('hidden');
      if (imgTrack) imgTrack.textContent = 'Off';
    }
  }
  vsUpdateLiveSubCue();
  vsUpdateBlurBox();
}

function vsPopulateJobs() {
  const jobs = vsGetQueuedJobs();
  if (!jobs.length) {
    vsState.activeJobId = null;
    vsPopulateJobsLabels();
    vsLoadPreview('');
    return;
  }
  const chosen = jobs.some(j => j.id === vsState.activeJobId) ? vsState.activeJobId : jobs[0].id;
  vsState.activeJobId = chosen;
  vsPopulateJobsLabels();
  vsLoadPreview(chosen);
}

function vsLoadPreview(jobId) {
  vsState.activeJobId = jobId || null;
  const vid = el('vsPreviewVideo');
  const aud = el('vsPreviewAudio');
  const empty = el('vsEmptyStage');
  const trackName = el('vsTrackVideoName');
  const job = vsGetQueuedJobs().find(j => j.id === jobId);
  if (!vid) return;
  if (aud) aud.pause();
  vid.pause();
  if (el('vsSeekBar')) el('vsSeekBar').value = '0';
  if (el('vsTimeReadout')) el('vsTimeReadout').textContent = '0:00 / 0:00';
  if (el('vsPlayhead')) el('vsPlayhead').style.left = '0%';
  if (el('vsPlayPauseBtn')) el('vsPlayPauseBtn').textContent = 'Play';
  if (!job) {
    vid.removeAttribute('src');
    vid.load();
    if (empty) {
      empty.textContent = 'Add video files to queue to preview';
      empty.classList.remove('hidden');
    }
    if (trackName) trackName.textContent = '—';
    return;
  }
  if (empty) empty.classList.add('hidden');
  if (trackName) trackName.textContent = job.filename;
  const url = `/api/video/preview/${encodeURIComponent(job.id)}`;
  vid.onerror = () => {
    if (empty) {
      empty.textContent = `Preview failed: ${job.filename} (check codec or file path)`;
      empty.classList.remove('hidden');
    }
  };
  vid.oncanplay = () => {
    if (empty) empty.classList.add('hidden');
  };
  if (vid.getAttribute('src') !== url) {
    vid.setAttribute('src', url);
    vid.currentTime = 0;
    vid.load();
  }
  if (typeof vsApplyVideoFilters === 'function') vsApplyVideoFilters();
  if (typeof vsApplyOverlayPositions === 'function') vsApplyOverlayPositions();
  vsLoadJobSubtitles(job.id);
  vsSyncPreviewAudioSrc();
  vsUpdateEstSize();
}

async function vsLoadSystemFonts() {
  if (vsState.fontsLoaded) return;
  const sel = el('vsFontSelect');
  if (!sel) return;
  try {
    const res = await fetch('/api/video/fonts');
    const data = await res.json();
    const fonts = data.fonts || [];
    fonts.forEach(f => {
      const opt = document.createElement('option');
      opt.value = f.path;
      opt.textContent = f.name;
      sel.appendChild(opt);
    });
    const _popFont = el('vsWmPopFont');
    const _mainFont = el('vsFontSelect');
    if (_popFont && _mainFont) {
      _popFont.innerHTML = '<option value="">Default Font</option>';
      Array.from(_mainFont.options).forEach(opt => {
        if (!opt.value) return;
        const o = document.createElement('option');
        o.value = opt.textContent || opt.value;
        o.textContent = opt.textContent || opt.value;
        _popFont.appendChild(o);
      });
    }
    vsState.fontsLoaded = true;
  } catch (e) {
    // Keep default font option
  }
}

function vsMakeDraggable(node, onMove) {
  if (!node) return;
  let dragging = false;
  node.addEventListener('pointerdown', (ev) => {
    dragging = true;
    node.setPointerCapture(ev.pointerId);
    ev.preventDefault();
  });
  node.addEventListener('pointermove', (ev) => {
    if (!dragging) return;
    const stage = el('vsStage');
    if (!stage) return;
    const r = stage.getBoundingClientRect();
    const nx = Math.max(0.05, Math.min(0.95, (ev.clientX - r.left) / Math.max(1, r.width)));
    const ny = Math.max(0.05, Math.min(0.95, (ev.clientY - r.top) / Math.max(1, r.height)));
    onMove(nx, ny);
    vsApplyOverlayPositions();
  });
  const stopDrag = () => { dragging = false; };
  node.addEventListener('pointerup', stopDrag);
  node.addEventListener('pointercancel', stopDrag);
}

function vsRenderOutputs(outputs) {
  const list = el('vsOutputList');
  if (!list) return;
  list.innerHTML = '';
  (outputs || []).forEach(o => {
    const row = document.createElement('div');
    row.className = 'tts-output-row';
    const nameSpan = document.createElement('span');
    nameSpan.style.overflow = 'hidden';
    nameSpan.style.textOverflow = 'ellipsis';
    nameSpan.style.whiteSpace = 'nowrap';
    nameSpan.textContent = o.name;
    const btn = document.createElement('button');
    btn.className = 'mini-btn';
    btn.textContent = 'Save MP4';
    btn.addEventListener('click', () => triggerDownload(o.url, o.name, 'Video Files (*.mp4)'));
    row.appendChild(nameSpan);
    row.appendChild(btn);
    list.appendChild(row);
  });
}

async function vsPollStatus() {
  try {
    const res = await fetch('/api/video/status');
    const st = await res.json();
    if (el('vsProgressBar')) el('vsProgressBar').style.width = `${st.pct || 0}%`;
    if (el('vsStatusMsg')) el('vsStatusMsg').textContent = st.msg || 'Ready';
    if (el('btnVsExportAll')) el('btnVsExportAll').disabled = !!st.running;
    if (el('btnVsStop')) el('btnVsStop').disabled = !st.running;
    const hasOut = (st.outputs || []).length > 0;
    if (el('btnVsSaveAllZip')) el('btnVsSaveAllZip').disabled = !hasOut;
    if (hasOut) vsRenderOutputs(st.outputs);
    if (!st.running && vsState.pollTimer) {
      clearInterval(vsState.pollTimer);
      vsState.pollTimer = null;
    }
  } catch (e) {
    // ignore transient poll error
  }
}

function vsOpenModal() {
  const modal = el('videoStudioModal');
  if (!modal) return;
  modal.classList.remove('hidden');
  vsPopulateJobs();
  vsRefreshJobAssets();
  vsUpdateEstSize();
  vsLoadSystemFonts();
  vsApplyOverlayPositions();
  vsPollStatus();
}

function vsCloseModal() {
  const modal = el('videoStudioModal');
  if (modal) modal.classList.add('hidden');
  const vid = el('vsPreviewVideo');
  if (vid) vid.pause();
  const aud = el('vsPreviewAudio');
  if (aud) aud.pause();
}

function initVideoStudio() {
  if (!el('btnOpenVideoStudio') || !el('videoStudioModal')) return;

  const bindSlider = (id, labelId, suffix, onVal) => {
    const n = el(id);
    if (!n) return;
    n.addEventListener('input', () => {
      if (el(labelId)) el(labelId).textContent = `${n.value}${suffix}`;
      if (onVal) onVal(parseFloat(n.value));
      vsApplyOverlayPositions();
    });
  };


  el('btnOpenVideoStudio').addEventListener('click', vsOpenModal);
  if (el('closeVideoStudio')) el('closeVideoStudio').addEventListener('click', vsCloseModal);
  el('videoStudioModal').addEventListener('click', (e) => {
    if (e.target === el('videoStudioModal')) vsCloseModal();
  });

  // Aspect Ratio Tool (9:16, 16:9, 1:1, 4:5, 4:3, 21:9)
  const ratioClassMap = { '9:16': 'ratio-916', '16:9': 'ratio-169', '1:1': 'ratio-11', '4:5': 'ratio-45', '4:3': 'ratio-43', '21:9': 'ratio-219' };
  const setRatio = (ratio) => {
    vsState.aspectRatio = ratio;
    const stage = el('vsStage');
    if (stage) {
      Object.values(ratioClassMap).forEach(cls => stage.classList.remove(cls));
      stage.classList.add(ratioClassMap[ratio] || 'ratio-916');
    }
    document.querySelectorAll('.vs-ratio-btn').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.ratio === ratio);
    });
    requestAnimationFrame(vsApplyOverlayPositions);
  };
  document.querySelectorAll('.vs-ratio-btn').forEach(btn => {
    btn.addEventListener('click', () => setRatio(btn.dataset.ratio || '9:16'));
  });
  bindSlider('vsVideoZoom', 'vsVideoZoomVal', '%', () => vsApplyVideoFilters());

  // Layers popover button (single clean binding inside initVideoStudio)
  const layersBtn = el('vsBtnLayers');
  const layersPop = el('vsLayersPopover');
  const layersClose = el('vsCloseLayers');
  if (layersBtn && layersPop) {
    layersBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      const willOpen = layersPop.classList.contains('hidden');
      layersPop.classList.toggle('hidden', !willOpen);
      if (willOpen) vsPopulateJobsLabels();
    });
  }
  if (layersClose && layersPop) {
    layersClose.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopPropagation();
      layersPop.classList.add('hidden');
    });
  }

  // Timeline play/pause & seek
  const vid = el('vsPreviewVideo');
  const seek = el('vsSeekBar');
  const syncDurationUI = () => {
    const dur = isFinite(vid?.duration) ? vid.duration : 0;
    const cur = isFinite(vid?.currentTime) ? vid.currentTime : 0;
    if (el('vsTimeReadout')) el('vsTimeReadout').textContent = `${vsFormatTime(cur)} / ${vsFormatTime(dur)}`;
  };
  if (el('vsPlayPauseBtn') && vid) {
    el('vsPlayPauseBtn').addEventListener('click', (e) => {
      e.stopPropagation();
      if (!vid.getAttribute('src')) {
        const jobs = vsGetQueuedJobs();
        if (jobs.length) vsLoadPreview(jobs[0].id);
        else return;
      }
      if (vid.paused) {
        const p = vid.play();
        if (p && typeof p.then === 'function') {
          p.then(() => {
            el('vsPlayPauseBtn').textContent = 'Pause';
            const aud = el('vsPreviewAudio');
            if (aud && aud.getAttribute('src')) {
              aud.currentTime = vid.currentTime || 0;
              aud.play().catch(() => {});
            }
            const bgAud = el('vsPreviewCleanBgAudio');
            if (bgAud && bgAud.getAttribute('src')) {
              bgAud.currentTime = vid.currentTime || 0;
              bgAud.play().catch(() => {});
            }
          }).catch(() => {
            el('vsPlayPauseBtn').textContent = 'Play';
          });
        } else {
          el('vsPlayPauseBtn').textContent = 'Pause';
        }
      } else {
        vid.pause();
        const aud = el('vsPreviewAudio');
        if (aud) aud.pause();
        const bgAud = el('vsPreviewCleanBgAudio');
        if (bgAud) bgAud.pause();
        el('vsPlayPauseBtn').textContent = 'Play';
      }
    });
  }
  if (vid) {
    vid.addEventListener('timeupdate', () => {
      const dur = isFinite(vid.duration) ? vid.duration : 0;
      const cur = isFinite(vid.currentTime) ? vid.currentTime : 0;
      const pct = dur > 0 ? (cur / dur) * 100 : 0;
      if (seek) seek.value = String(pct);
      if (el('vsTimeReadout')) el('vsTimeReadout').textContent = `${vsFormatTime(cur)} / ${vsFormatTime(dur)}`;
      if (el('vsPlayhead')) el('vsPlayhead').style.left = `${pct}%`;
      vsUpdateLiveSubCue();
    });
    vid.addEventListener('loadedmetadata', syncDurationUI);
    vid.addEventListener('durationchange', syncDurationUI);
    vid.addEventListener('canplay', syncDurationUI);
    vid.addEventListener('play', () => { if (el('vsPlayPauseBtn')) el('vsPlayPauseBtn').textContent = 'Pause'; });
    vid.addEventListener('pause', () => { if (el('vsPlayPauseBtn')) el('vsPlayPauseBtn').textContent = 'Play'; });
    vid.addEventListener('ended', () => {
      if (el('vsPlayPauseBtn')) el('vsPlayPauseBtn').textContent = 'Play';
      const aud = el('vsPreviewAudio');
      if (aud) aud.pause();
    });
  }
  if (seek && vid) {
    seek.addEventListener('input', () => {
      const dur = vid.duration || 0;
      if (dur > 0) {
        const nt = (parseFloat(seek.value) / 100) * dur;
        vid.currentTime = nt;
        const aud = el('vsPreviewAudio');
        if (aud && aud.getAttribute('src')) aud.currentTime = nt;
        const bgAud = el('vsPreviewCleanBgAudio');
        if (bgAud && bgAud.getAttribute('src')) bgAud.currentTime = nt;
        vsUpdateLiveSubCue();
      }
    });
  }

  // Overlay live updates
  ['vsTextInput', 'vsTextColor', 'vsWmInput', 'vsWmColor', 'vsWmStrokeColor', 'vsWmInput2', 'vsWmColor2', 'vsWmStrokeColor2'].forEach(id => {
    const n = el(id);
    if (n) n.addEventListener('input', vsApplyOverlayPositions);
  });
  bindSlider('vsTextSize', 'vsTextSizeVal', 'px');
  bindSlider('vsTextOpacity', 'vsTextOpacityVal', '%');
  bindSlider('vsWmSize', 'vsWmSizeVal', 'px');
  bindSlider('vsWmOpacity', 'vsWmOpacityVal', '%');
  bindSlider('vsImgScale', 'vsImgScaleVal', '%', v => { vsState.imageScale = v / 100; });
  bindSlider('vsImgOpacity', 'vsImgOpacityVal', '%', v => { vsState.imageOpacity = v / 100; });




  // Blur Box toggle, sliders & drag
  if (el('vsBlurEnabled')) {
    el('vsBlurEnabled').addEventListener('change', () => {
      if (el('vsBlurControls')) el('vsBlurControls').classList.toggle('hidden', !el('vsBlurEnabled').checked);
      vsUpdateBlurBox();
    });
  }
  bindSlider('vsBlurW', 'vsBlurWVal', '%', v => { vsState.blurW = v / 100; });
  bindSlider('vsBlurH', 'vsBlurHVal', '%', v => { vsState.blurH = v / 100; });
  bindSlider('vsBlurStr', 'vsBlurStrVal', 'px', v => { vsState.blurStrength = v; });
  vsMakeDraggable(el('vsOverlayBlur'), (x, y) => { vsState.blurX = x; vsState.blurY = y; });

  // Video Transform / Speed / Color live preview bindings
  ['vsFitMode', 'vsFlipH', 'vsVideoSpeed'].forEach(id => {
    const n = el(id);
    if (n) n.addEventListener('change', vsApplyVideoFilters);
  });
  bindSlider('vsBright', 'vsBrightVal', '', () => vsApplyVideoFilters());
  bindSlider('vsContrast', 'vsContrastVal', '%', () => vsApplyVideoFilters());
  bindSlider('vsSat', 'vsSatVal', '%', () => vsApplyVideoFilters());
  if (el('vsBtnResetVideoEdit')) {
    el('vsBtnResetVideoEdit').addEventListener('click', () => {
      if (el('vsFitMode')) el('vsFitMode').value = 'fit';
      if (el('vsVideoSpeed')) el('vsVideoSpeed').value = '1';
      if (el('vsFlipH')) el('vsFlipH').checked = false;
      if (el('vsBright')) { el('vsBright').value = '0'; if (el('vsBrightVal')) el('vsBrightVal').textContent = '0'; }
      if (el('vsContrast')) { el('vsContrast').value = '100'; if (el('vsContrastVal')) el('vsContrastVal').textContent = '100%'; }
      if (el('vsSat')) { el('vsSat').value = '100'; if (el('vsSatVal')) el('vsSatVal').textContent = '100%'; }
      if (el('vsVideoZoom')) { el('vsVideoZoom').value = '100'; if (el('vsVideoZoomVal')) el('vsVideoZoomVal').textContent = '100%'; }
      if (typeof vsApplyVideoFilters === 'function') vsApplyVideoFilters();
      if (typeof vsUpdateEstSize === 'function') vsUpdateEstSize();
    });
  }

  // Connected Tools: SRT + AI Khmer Voice bindings
  if (el('vsBtnJumpTts')) {
    el('vsBtnJumpTts').addEventListener('click', () => {
      vsCloseModal();
      const btnTts = el('btnOpenTts');
      if (btnTts) btnTts.click();
    });
  }
  bindSlider('vsWmStrokeW', 'vsWmStrokeWVal', 'px');
  // Bind Unified Rich Text / Watermark Editor + Select-to-Style Popup
  const wmEd = el('vsWmRichInput');
  const wmPop = el('vsWmStylePop');
  let _savedRange = null;

  function _saveWmSelection() {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0 || !wmEd) return null;
    const range = sel.getRangeAt(0);
    if (!wmEd.contains(range.commonAncestorContainer)) return null;
    if (range.collapsed) return null;
    _savedRange = range.cloneRange();
    return _savedRange;
  }

  function _syncWmPopVisibility() {
    if (!wmPop) return;
    const r = _saveWmSelection();
    if (r) {
      wmPop.classList.remove('hidden');
    } else {
      wmPop.classList.add('hidden');
    }
  }

  function _applyStyleToSelection(styleObj) {
    if (!wmEd) return;
    const sel = window.getSelection();
    const r = _savedRange || (sel && sel.rangeCount ? sel.getRangeAt(0) : null);
    if (!r || r.collapsed || !wmEd.contains(r.commonAncestorContainer)) return;
    const span = document.createElement('span');
    if (styleObj.color) { span.style.color = styleObj.color; span.dataset.color = styleObj.color; }
    if (styleObj.strokeColor) { span.dataset.strokeColor = styleObj.strokeColor; }
    if (styleObj.font !== undefined) {
      if (styleObj.font) { span.style.fontFamily = `'${styleObj.font}', sans-serif`; span.dataset.font = styleObj.font; }
      else { span.style.fontFamily = ''; delete span.dataset.font; }
    }
    if (styleObj.bold !== undefined) { span.style.fontWeight = styleObj.bold ? '800' : '400'; }
    if (styleObj.italic !== undefined) { span.style.fontStyle = styleObj.italic ? 'italic' : 'normal'; }
    try {
      const frag = r.extractContents();
      span.appendChild(frag);
      r.insertNode(span);
      sel.removeAllRanges();
      const nr = document.createRange();
      nr.selectNodeContents(span);
      sel.addRange(nr);
      _savedRange = nr.cloneRange();
    } catch (_) {}
    vsSyncOverlays();
  }

  if (wmEd) {
    wmEd.addEventListener('input', () => vsSyncOverlays());
    wmEd.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        _applyStyleToSelection({ bold: true });
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'i') {
        e.preventDefault();
        _applyStyleToSelection({ italic: true });
      }
    });
    wmEd.addEventListener('mouseup', () => setTimeout(_syncWmPopVisibility, 10));
    wmEd.addEventListener('keyup', () => setTimeout(_syncWmPopVisibility, 10));
    wmEd.addEventListener('paste', (e) => {
      e.preventDefault();
      const txt = (e.clipboardData || window.clipboardData).getData('text/plain');
      document.execCommand('insertText', false, txt);
    });
  }
  document.addEventListener('pointerdown', (e) => {
    if (!wmPop || wmPop.classList.contains('hidden')) return;
    if (e.target && e.target.closest && (e.target.closest('#vsWmStylePop') || e.target.closest('#vsWmRichInput'))) return;
    wmPop.classList.add('hidden');
  });

  if (el('vsWmPopColor')) el('vsWmPopColor').addEventListener('input', (e) => _applyStyleToSelection({ color: e.target.value }));
  if (el('vsWmPopStrokeColor')) el('vsWmPopStrokeColor').addEventListener('input', (e) => _applyStyleToSelection({ strokeColor: e.target.value }));
  if (el('vsWmPopFont')) el('vsWmPopFont').addEventListener('change', (e) => _applyStyleToSelection({ font: e.target.value }));
  if (el('vsWmPopBold')) el('vsWmPopBold').addEventListener('click', () => _applyStyleToSelection({ bold: true }));
  if (el('vsWmPopItalic')) el('vsWmPopItalic').addEventListener('click', () => _applyStyleToSelection({ italic: true }));
  if (el('vsWmPopClear')) el('vsWmPopClear').addEventListener('click', () => {
    if (wmEd) {
      const plain = wmEd.innerText || '';
      wmEd.textContent = plain;
      if (wmPop) wmPop.classList.add('hidden');
      vsSyncOverlays();
    }
  });

  // Effect controls (Background, Glow, Shadow, Stroke Color, Blur Color)
  bindSlider('vsWmBgOpacity', 'vsWmBgOpacityVal', '%');
  bindSlider('vsWmGlowBlur', 'vsWmGlowBlurVal', 'px');
  bindSlider('vsWmShadowBlur', 'vsWmShadowBlurVal', 'px');
  bindSlider('vsBlurOpacity', 'vsBlurOpacityVal', '%', () => vsUpdateBlurBox());
  ['vsWmBgEnabled', 'vsWmBgColor', 'vsWmGlowEnabled', 'vsWmGlowColor', 'vsWmShadowEnabled', 'vsWmShadowColor', 'vsWmStrokeColor'].forEach(id => {
    const n = el(id);
    if (n) {
      n.addEventListener('input', () => vsSyncOverlays());
      n.addEventListener('change', () => vsSyncOverlays());
    }
  });
  if (el('vsBlurColor')) {
    el('vsBlurColor').addEventListener('input', () => vsUpdateBlurBox());
    el('vsBlurColor').addEventListener('change', () => vsUpdateBlurBox());
  }

  const rvBtn = el('vsBtnRemoveVoiceToggle');
  if (rvBtn) {
    let rvPoll = null;
    const pollRv = async () => {
      try {
        const res = await fetch('/api/video/remove-voice/status');
        const st = await res.json();
        const lbl = el('vsRemoveVoiceLabel');
        if (el('vsRvProgressWrap')) el('vsRvProgressWrap').classList.remove('hidden');
        if (el('vsRvProgressBar')) el('vsRvProgressBar').style.width = `${st.pct || 0}%`;
        if (el('vsRvStatusText')) el('vsRvStatusText').textContent = st.msg || '';
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = st.msg || '';
        if (el('vsProgressBar')) el('vsProgressBar').style.width = `${st.pct || 0}%`;
        if (st.running) {
          rvBtn.disabled = true;
          if (lbl) lbl.textContent = `Removing ${st.pct || 0}%...`;
        } else {
          rvBtn.disabled = false;
          rvBtn.classList.add('active');
          if (lbl) lbl.textContent = 'Remove Voice ✓';
          if (el('vsRvStatusText')) el('vsRvStatusText').style.color = '#4ade80';
          if (rvPoll) { clearInterval(rvPoll); rvPoll = null; }
          vsState.removeVoice = true;
          if (Array.isArray(st.done_ids)) {
            st.done_ids.forEach(id => vsState.cleanBgReadyIds.add(id));
          }
          vsSyncPreviewAudioSrc();
        }
      } catch (e) {}
    };
    rvBtn.addEventListener('click', async () => {
      const jobs = vsGetQueuedJobs();
      if (!jobs.length) {
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Add video files first.';
        return;
      }
      rvBtn.disabled = true;
      const lbl = el('vsRemoveVoiceLabel');
      if (lbl) lbl.textContent = 'Removing...';
      if (el('vsRvProgressWrap')) el('vsRvProgressWrap').classList.remove('hidden');
      if (el('vsRvProgressBar')) el('vsRvProgressBar').style.width = '5%';
      if (el('vsRvStatusText')) { el('vsRvStatusText').style.color = '#c4b5fd'; el('vsRvStatusText').textContent = `Starting voice removal (${jobs.length} files)...`; }
      if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Starting voice removal on all files...';
      try {
        const res = await fetch('/api/video/remove-voice', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ job_ids: jobs.map(j => j.id) }),
        });
        const data = await res.json();
        if (!data.ok) {
          rvBtn.disabled = false;
          if (lbl) lbl.textContent = 'Remove Voice';
          if (el('vsStatusMsg')) el('vsStatusMsg').textContent = data.error || 'Could not remove voice.';
          return;
        }
        if (rvPoll) clearInterval(rvPoll);
        rvPoll = setInterval(pollRv, 1000);
        pollRv();
      } catch (err) {
        rvBtn.disabled = false;
        if (lbl) lbl.textContent = 'Remove Voice';
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Request failed.';
      }
    });
  }
  bindSlider('vsVideoVol', 'vsVideoVolVal', '%', () => vsSyncPreviewAudioSrc());
  bindSlider('vsAiVol', 'vsAiVolVal', '%', () => vsSyncPreviewAudioSrc());
  if (el('vsBurnSubs')) {
    el('vsBurnSubs').addEventListener('change', () => {
      if (el('vsSubControls')) el('vsSubControls').classList.toggle('hidden', !el('vsBurnSubs').checked);
      vsUpdateLiveSubCue();
    });
  }
  if (el('vsSubSource')) el('vsSubSource').addEventListener('change', vsUpdateLiveSubCue);
  if (el('vsSubColor')) el('vsSubColor').addEventListener('input', vsUpdateLiveSubCue);
  bindSlider('vsSubSize', 'vsSubSizeVal', 'px');
  vsMakeDraggable(el('vsOverlaySub'), (x, y) => { vsState.subY = y; });

  // Draggable overlays on screen
  vsMakeDraggable(el('vsOverlayText'), (x, y) => { vsState.textX = x; vsState.textY = y; });
  vsMakeDraggable(el('vsOverlayWm'), (x, y) => { vsState.wmX = x; vsState.wmY = y; });
  vsMakeDraggable(el('vsOverlayImg'), (x, y) => { vsState.imageX = x; vsState.imageY = y; });

  // Image Upload
  if (el('vsBtnAddImage') && el('vsImageInput')) {
    el('vsBtnAddImage').addEventListener('click', () => el('vsImageInput').click());
    el('vsImageInput').addEventListener('change', async (e) => {
      const file = e.target.files?.[0];
      if (!file) return;
      await vsUploadImageFile(file);
      e.target.value = '';
    });
  }

  // Paste Image button (reads clipboard image)
  if (el('vsBtnPasteImage')) {
    el('vsBtnPasteImage').addEventListener('click', async () => {
      try {
        if (navigator.clipboard && navigator.clipboard.read) {
          const items = await navigator.clipboard.read();
          for (const item of items) {
            const imgType = item.types.find(t => t.startsWith('image/'));
            if (imgType) {
              const blob = await item.getType(imgType);
              const ext = imgType.includes('jpeg') ? 'jpg' : (imgType.includes('webp') ? 'webp' : 'png');
              await vsUploadImageFile(new File([blob], `pasted_${Date.now()}.${ext}`, { type: imgType }));
              return;
            }
          }
          if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'No image in clipboard — press Ctrl+V after copying an image.';
        } else {
          if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Press Ctrl+V directly inside Video Studio to paste an image.';
        }
      } catch (err) {
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Press Ctrl+V directly inside Video Studio to paste an image.';
      }
    });
  }

  // Global Ctrl+V Copy/Paste support for Image & Text while Video Studio is open
  document.addEventListener('paste', async (ev) => {
    const modal = el('videoStudioModal');
    if (!modal || modal.classList.contains('hidden')) return;
    const cd = ev.clipboardData;
    if (!cd) return;

    // 1. If clipboard contains an image, always upload & show on video screen
    const items = cd.items || [];
    for (let i = 0; i < items.length; i++) {
      const it = items[i];
      if (it.type && it.type.startsWith('image/')) {
        ev.preventDefault();
        const f = it.getAsFile();
        if (f) {
          const ext = it.type.includes('jpeg') ? 'jpg' : (it.type.includes('webp') ? 'webp' : 'png');
          await vsUploadImageFile(new File([f], `pasted_${Date.now()}.${ext}`, { type: it.type }));
        }
        return;
      }
    }

    // 2. If clipboard contains text & user is NOT focused inside an input/textarea, paste into Normal Text
    const tag = (document.activeElement?.tagName || '').toLowerCase();
    if (tag !== 'input' && tag !== 'textarea' && tag !== 'select') {
      const txt = cd.getData('text/plain');
      if (txt && txt.trim() && el('vsTextInput')) {
        ev.preventDefault();
        el('vsTextInput').value = txt.trim();
        vsApplyOverlayPositions();
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Text pasted onto video screen.';
      }
    }
  });

  if (el('vsBtnClearImage')) {
    el('vsBtnClearImage').addEventListener('click', () => {
      vsState.imagePath = '';
      vsState.imageUrl = '';
      vsState.imageName = '';
      if (el('vsImgControls')) el('vsImgControls').classList.add('hidden');
      el('vsBtnClearImage').classList.add('hidden');
      vsApplyOverlayPositions();
    });
  }


  if (el('vsMergeAll') && el('btnVsExportAll')) {
    const syncMergeLbl = () => {
      el('btnVsExportAll').textContent = el('vsMergeAll').checked ? 'Export 1 Merged Video' : 'Export Separate Videos';
    };
    el('vsMergeAll').addEventListener('change', syncMergeLbl);
    syncMergeLbl();
  }


  ['vsResolution', 'vsFps', 'vsFormat', 'vsCodec', 'vsVideoSpeed'].forEach(id => {
    const n = el(id);
    if (n) n.addEventListener('change', vsUpdateEstSize);
  });
  if (el('vsBitrate')) el('vsBitrate').addEventListener('input', vsUpdateEstSize);
  vsUpdateEstSize();

  // Export All Videos

  // Export Location Folder Picker (saves directly into chosen folder on Export)
  const expDirEl = el('vsExportDir');
  try {
    const savedDir = localStorage.getItem('ai_sub_vs_export_dir') || '';
    if (expDirEl && savedDir) expDirEl.value = savedDir;
  } catch (_) {}
  if (expDirEl) {
    expDirEl.addEventListener('change', () => {
      try { localStorage.setItem('ai_sub_vs_export_dir', expDirEl.value.trim()); } catch (_) {}
    });
  }
  if (el('vsBtnPickExportDir')) {
    el('vsBtnPickExportDir').addEventListener('click', async () => {
      try {
        const res = await fetch('/api/video/pick-folder', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ initial: expDirEl?.value || '' }),
        });
        const data = await res.json();
        if (data.ok && data.path) {
          if (expDirEl) expDirEl.value = data.path;
          try { localStorage.setItem('ai_sub_vs_export_dir', data.path); } catch (_) {}
        }
      } catch (err) {
        console.warn('Folder pick error:', err);
      }
    });
  }
  if (el('vsBtnOpenExportDir')) {
    el('vsBtnOpenExportDir').addEventListener('click', async () => {
      try {
        await fetch('/api/video/open-folder', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ path: expDirEl?.value || '' }),
        });
      } catch (_) {}
    });
  }

  if (el('btnVsExportAll')) {
    el('btnVsExportAll').addEventListener('click', async () => {
      const jobs = vsGetQueuedJobs();
      if (!jobs.length) {
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'No video files in queue.';
        return;
      }
      el('btnVsExportAll').disabled = true;
      if (el('btnVsStop')) el('btnVsStop').disabled = false;
      if (el('vsOutputList')) el('vsOutputList').innerHTML = '';
      const payload = {
        job_ids: jobs.map(j => j.id),
        aspect_ratio: vsState.aspectRatio,
        resolution: el('vsResolution')?.value || '1080p',
        fps: parseInt(el('vsFps')?.value || '30', 10),
        text: '',
        text_x: vsState.textX,
        text_y: vsState.textY,
        text_size: parseInt(el('vsTextSize')?.value || '42', 10),
        text_color: el('vsTextColor')?.value || '#ffffff',
        text_opacity: parseInt(el('vsTextOpacity')?.value || '100', 10) / 100,
        watermark: '',
        watermarks: Array.isArray(vsState.watermarks) ? vsState.watermarks : [],
        wm_text2: '',
        wm_runs: [],
        wm_bg_enabled: !!el('vsWmBgEnabled')?.checked,
        wm_bg_color: el('vsWmBgColor')?.value || '#000000',
        wm_bg_opacity: parseInt(el('vsWmBgOpacity')?.value ?? '65', 10) / 100,
        wm_glow_enabled: !!el('vsWmGlowEnabled')?.checked,
        wm_glow_color: el('vsWmGlowColor')?.value || '#38bdf8',
        wm_glow_blur: parseInt(el('vsWmGlowBlur')?.value || '12', 10),
        wm_shadow_enabled: !!el('vsWmShadowEnabled')?.checked,
        wm_shadow_color: el('vsWmShadowColor')?.value || '#000000',
        wm_shadow_blur: parseInt(el('vsWmShadowBlur')?.value || '6', 10),
        wm_x: vsState.wmX,
        wm_y: vsState.wmY,
        wm_size: parseInt(el('vsWmSize')?.value || '28', 10),
        wm_color: el('vsWmColor')?.value || '#000000',
        wm_stroke_color: el('vsWmStrokeColor')?.value || '#ffffff',
        wm_color2: el('vsWmColor2')?.value || '#dc2626',
        wm_stroke_color2: el('vsWmStrokeColor2')?.value || '#ffffff',
        wm_stroke_w: parseInt(el('vsWmStrokeW')?.value || '3', 10),
        wm_anim: el('vsWmAnim')?.value || 'none',
        wm_anim_speed: parseFloat(el('vsWmAnimSpeed')?.value || '1.0'),
        text_anim: el('vsTextAnim')?.value || 'none',
        text_anim_speed: parseFloat(el('vsTextAnimSpeed')?.value || '1.0'),
        img_anim: el('vsImgAnim')?.value || 'none',
        img_anim_speed: parseFloat(el('vsImgAnimSpeed')?.value || '1.0'),
        wm_opacity: parseInt(el('vsWmOpacity')?.value || '100', 10) / 100,
        remove_voice: !!vsState.removeVoice,
        font_path: el('vsFontSelect')?.value || '',
        image_path: vsState.imagePath || '',
        image_x: vsState.imageX,
        image_y: vsState.imageY,
        image_scale: vsState.imageScale,
        image_opacity: vsState.imageOpacity,
        burn_subtitles: !!el('vsBurnSubs')?.checked,
        subtitle_source: el('vsSubSource')?.value || 'translated',
        subtitle_size: parseInt(el('vsSubSize')?.value || '24', 10),
        subtitle_color: el('vsSubColor')?.value || '#ffffff',
        subtitle_y: vsState.subY,
        audio_mode: 'mix_vol',
        original_mix_vol: 0.18,
        video_vol: parseInt(el('vsVideoVol')?.value ?? '100', 10) / 100,
        ai_audio_vol: parseInt(el('vsAiVol')?.value ?? '100', 10) / 100,
        fit_mode: el('vsFitMode')?.value || 'fit',
        video_zoom: Math.max(1.0, parseFloat(el('vsVideoZoom')?.value || '100') / 100),
        flip_h: !!el('vsFlipH')?.checked,
        video_speed: parseFloat(el('vsVideoSpeed')?.value || '1'),
        brightness: parseFloat(el('vsBright')?.value || '0') / 100,
        contrast: parseFloat(el('vsContrast')?.value || '100') / 100,
        saturation: parseFloat(el('vsSat')?.value || '100') / 100,
        blur_enabled: !!el('vsBlurEnabled')?.checked,
        blur_x: vsState.blurX,
        blur_y: vsState.blurY,
        blur_w: vsState.blurW,
        blur_h: vsState.blurH,
        blur_strength: vsState.blurStrength,
        blur_color: el('vsBlurColor')?.value || '#0f172a',
        blur_opacity: parseInt(el('vsBlurOpacity')?.value ?? '22', 10) / 100,
        merge_all: el('vsMergeAll') ? !!el('vsMergeAll').checked : true,
        export_dir: (el('vsExportDir')?.value || '').trim(),
        export_name: (el('vsExportName')?.value || 'AI_Subtitle_Studio').trim() || 'AI_Subtitle_Studio',
        out_format: el('vsFormat')?.value || 'mp4',
        codec: el('vsCodec')?.value || 'h264',
        bitrate_mbps: parseFloat(el('vsBitrate')?.value || '0'),
      };
      try {
        const res = await fetch('/api/video/export', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!data.ok) {
          if (el('vsStatusMsg')) el('vsStatusMsg').textContent = data.error || 'Could not start export.';
          el('btnVsExportAll').disabled = false;
          if (el('btnVsStop')) el('btnVsStop').disabled = true;
          return;
        }
        if (vsState.pollTimer) clearInterval(vsState.pollTimer);
        vsState.pollTimer = setInterval(vsPollStatus, 1000);
        vsPollStatus();
      } catch (err) {
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Export request failed.';
        el('btnVsExportAll').disabled = false;
        if (el('btnVsStop')) el('btnVsStop').disabled = true;
      }
    });
  }

  // Stop Export
  if (el('btnVsStop')) {
    el('btnVsStop').addEventListener('click', async () => {
      el('btnVsStop').disabled = true;
      if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Stopping export...';
      await fetch('/api/video/cancel', { method: 'POST' });
    });
  }

  // Save All MP4 ZIP
  if (el('btnVsSaveAllZip')) {
    el('btnVsSaveAllZip').addEventListener('click', () => {
      triggerDownload('/api/video/download-all', 'AI_Studio_Videos_MP4.zip', 'ZIP Archive (*.zip)');
    });
  }

  window.addEventListener('resize', () => {
    if (!el('videoStudioModal').classList.contains('hidden')) vsApplyOverlayPositions();
  });
}

initVideoStudio();

// --- SOHNI TTS Text Input Toolbar (Open .txt/.srt, Paste, Clear, Live Char Count) ---
(function initSohniTextToolbar() {
  const ta = el('ttsTextInput');
  const cc = el('ttsCharCount');
  const updateCount = () => {
    if (ta && cc) cc.textContent = `${ta.value.length.toLocaleString()} chars`;
  };
  if (ta) ta.addEventListener('input', updateCount);

  if (el('btnTtsOpenFile') && el('ttsOpenFileInput')) {
    el('btnTtsOpenFile').addEventListener('click', () => el('ttsOpenFileInput').click());
    el('ttsOpenFileInput').addEventListener('change', async (e) => {
      const f = e.target.files?.[0];
      if (!f || !ta) return;
      try {
        ta.value = await f.text();
        updateCount();
        if (el('ttsTextMsg')) el('ttsTextMsg').textContent = `Loaded: ${f.name}`;
      } catch (err) {
        if (el('ttsTextMsg')) el('ttsTextMsg').textContent = 'Could not read file.';
      }
      e.target.value = '';
    });
  }
  if (el('btnTtsPasteText') && ta) {
    el('btnTtsPasteText').addEventListener('click', async () => {
      try {
        const txt = await navigator.clipboard.readText();
        ta.value = txt;
        updateCount();
      } catch (err) {
        ta.focus();
      }
    });
  }
  if (el('btnTtsClearText') && ta) {
    el('btnTtsClearText').addEventListener('click', () => {
      ta.value = '';
      updateCount();
      if (el('ttsTextMsg')) el('ttsTextMsg').textContent = 'Ready';
    });
  }
  updateCount();
})();

// --- Direct One-Click Send Buttons: Voice → Video & Subtitle → Video ---
(function initSendToVideoButtons() {
  const sendVoiceBtn = el('btnTtsSendToVideo');
  if (sendVoiceBtn) {
    sendVoiceBtn.addEventListener('click', () => {
      const ttsModal = el('ttsModal');
      if (ttsModal) ttsModal.classList.add('hidden');
      vsState.audioModeAutoSet = true;
      if (el('vsVideoVol')) { el('vsVideoVol').value = '0'; if (el('vsVideoVolVal')) el('vsVideoVolVal').textContent = '0%'; }
      if (el('vsAiVol')) { el('vsAiVol').value = '100'; if (el('vsAiVolVal')) el('vsAiVolVal').textContent = '100%'; }
      if (typeof vsOpenModal === 'function') vsOpenModal();
      if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'AI Khmer Voice connected! Preview or click Export All Videos.';
    });
  }

  const sendSubBtn = el('btnSubSendToVideo');
  if (sendSubBtn) {
    sendSubBtn.addEventListener('click', () => {
      vsState.audioModeAutoSet = true;
      if (el('vsBurnSubs')) el('vsBurnSubs').checked = true;
      if (el('vsSubControls')) el('vsSubControls').classList.remove('hidden');
      if (typeof vsOpenModal === 'function') vsOpenModal();
      if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Subtitles (SRT) connected! Drag on screen or click Export All Videos.';
    });
  }
})();

// ---------------------------------------------------------------------------
// Vocal Remover Studio (UVR-MDX-NET Voc_FT + Silero VAD | MVSEP DnR v3)
// ---------------------------------------------------------------------------
let vocalPollTimer = null;

function vocalRenderOutputs(outputs) {
  const list = el('vocalOutputList');
  if (!list) return;
  list.innerHTML = '';
  (outputs || []).forEach(item => {
    const row = document.createElement('div');
    row.className = 'vocal-stem-row';
    const title = document.createElement('div');
    title.style.fontWeight = '600';
    title.textContent = item.filename;
    row.appendChild(title);

    const btns = document.createElement('div');
    btns.className = 'vocal-stem-btns';
    (item.stems || []).forEach(s => {
      const b = document.createElement('button');
      b.className = 'mini-btn';
      const labels = {
        no_voice: 'Save No-Voice MP3',
        vocals: 'Save Vocals MP3',
        music: 'Save Music MP3',
        sfx: 'Save SFX MP3',
        speech: 'Save Speech MP3',
      };
      b.textContent = labels[s.kind] || s.name;
      b.addEventListener('click', () => triggerDownload(s.url, s.name, 'Audio Files (*.mp3)'));
      btns.appendChild(b);
    });
    row.appendChild(btns);
    list.appendChild(row);
  });
}

async function vocalPollStatus() {
  try {
    const res = await fetch('/api/vocal/status');
    const st = await res.json();
    if (el('vocalProgressBar')) el('vocalProgressBar').style.width = `${st.pct || 0}%`;
    if (el('vocalStatusMsg')) el('vocalStatusMsg').textContent = st.msg || 'Ready';
    if (el('btnVocalStart')) el('btnVocalStart').disabled = !!st.running;
    if (el('btnVocalStop')) el('btnVocalStop').disabled = !st.running;
    const hasOut = (st.outputs || []).length > 0;
    if (el('btnVocalDownloadAll')) el('btnVocalDownloadAll').disabled = !hasOut;
    if (hasOut) vocalRenderOutputs(st.outputs);
    if (!st.running && vocalPollTimer) {
      clearInterval(vocalPollTimer);
      vocalPollTimer = null;
    }
  } catch (e) {
    // ignore transient poll errors
  }
}

(function initVocalRemover() {
  if (!el('btnOpenVocal') || !el('vocalModal')) return;
  const engSel = el('vocalEngine');
  const syncEngineUI = () => {
    const isMvsep = engSel && engSel.value === 'mvsep_dnr_v3';
    if (el('vocalMvsepWrap')) el('vocalMvsepWrap').classList.toggle('hidden', !isMvsep);
    if (el('vocalVadWrap')) el('vocalVadWrap').classList.toggle('hidden', isMvsep);
  };
  if (engSel) engSel.addEventListener('change', syncEngineUI);
  syncEngineUI();

  // Restore saved MVSEP token locally
  if (el('vocalMvsepToken')) {
    el('vocalMvsepToken').value = localStorage.getItem('mvsep_api_token') || '';
    el('vocalMvsepToken').addEventListener('input', (e) => {
      localStorage.setItem('mvsep_api_token', e.target.value.trim());
    });
  }

  el('btnOpenVocal').addEventListener('click', () => {
    el('vocalModal').classList.remove('hidden');
    vocalPollStatus();
  });
  if (el('closeVocal')) el('closeVocal').addEventListener('click', () => el('vocalModal').classList.add('hidden'));
  el('vocalModal').addEventListener('click', (e) => {
    if (e.target === el('vocalModal')) el('vocalModal').classList.add('hidden');
  });

  if (el('btnVocalStart')) {
    el('btnVocalStart').addEventListener('click', async () => {
      const jobs = state.jobs || [];
      if (!jobs.length) {
        if (el('vocalStatusMsg')) el('vocalStatusMsg').textContent = 'Add video or audio files first.';
        return;
      }
      const engine = engSel ? engSel.value : 'uvr_mdx_voc_ft';
      const mvsep_token = (el('vocalMvsepToken')?.value || '').trim();
      el('btnVocalStart').disabled = true;
      if (el('btnVocalStop')) el('btnVocalStop').disabled = false;
      if (el('vocalOutputList')) el('vocalOutputList').innerHTML = '';
      try {
        const res = await fetch('/api/vocal/start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            job_ids: jobs.map(j => j.id),
            engine,
            use_silero_vad: !!el('vocalUseVad')?.checked,
            mvsep_token,
          }),
        });
        const data = await res.json();
        if (!data.ok) {
          if (el('vocalStatusMsg')) el('vocalStatusMsg').textContent = data.error || 'Could not start.';
          el('btnVocalStart').disabled = false;
          if (el('btnVocalStop')) el('btnVocalStop').disabled = true;
          return;
        }
        if (vocalPollTimer) clearInterval(vocalPollTimer);
        vocalPollTimer = setInterval(vocalPollStatus, 1500);
        vocalPollStatus();
      } catch (err) {
        if (el('vocalStatusMsg')) el('vocalStatusMsg').textContent = 'Request failed.';
        el('btnVocalStart').disabled = false;
        if (el('btnVocalStop')) el('btnVocalStop').disabled = true;
      }
    });
  }

  if (el('btnVocalStop')) {
    el('btnVocalStop').addEventListener('click', async () => {
      el('btnVocalStop').disabled = true;
      if (el('vocalStatusMsg')) el('vocalStatusMsg').textContent = 'Stopping...';
      await fetch('/api/vocal/cancel', { method: 'POST' });
    });
  }

  if (el('btnVocalDownloadAll')) {
    el('btnVocalDownloadAll').addEventListener('click', () => {
      triggerDownload('/api/vocal/download-all', 'Removed_Voice_BGM_MP3.zip', 'ZIP Archive (*.zip)');
    });
  }
})();

// --- Video Studio Floating Layers Popover + Select / Delete / Copy / Space Shortcuts ---
(function initVsProShortcutsAndLayers() {
  let selectedOverlay = null; // 'img' | 'text' | 'wm' | 'blur' | null
  let copiedOverlay = null;   // { type, value }

  const overlayMap = {
    img: () => el('vsOverlayImg'),
    text: () => el('vsOverlayText'),
    wm: () => el('vsOverlayWm'),
    blur: () => el('vsOverlayBlur'),
  };

  // Shared CapCut-style transform box (works cleanly on <img>, <div>, blur, text, watermark)
  const stageEl = el('vsStage');
  let tbox = el('vsTransformBox');
  if (stageEl && !tbox) {
    tbox = document.createElement('div');
    tbox.id = 'vsTransformBox';
    tbox.className = 'vs-transform-box hidden';
    ['nw', 'ne', 'sw', 'se'].forEach(corner => {
      const h = document.createElement('div');
      h.className = `vs-th ${corner}`;
      h.dataset.corner = corner;
      tbox.appendChild(h);
    });
    stageEl.appendChild(tbox);
  }

  function updateTransformBox() {
    if (!tbox || !stageEl || !selectedOverlay) {
      if (tbox) tbox.classList.add('hidden');
      return;
    }
    const target = overlayMap[selectedOverlay] ? overlayMap[selectedOverlay]() : null;
    if (!target || target.classList.contains('hidden')) {
      tbox.classList.add('hidden');
      return;
    }
    const sr = stageEl.getBoundingClientRect();
    const tr = target.getBoundingClientRect();
    if (sr.width < 10 || sr.height < 10 || tr.width < 2 || tr.height < 2) {
      tbox.classList.add('hidden');
      return;
    }
    tbox.style.left = `${tr.left - sr.left}px`;
    tbox.style.top = `${tr.top - sr.top}px`;
    tbox.style.width = `${tr.width}px`;
    tbox.style.height = `${tr.height}px`;
    tbox.classList.remove('hidden');
  }

  // Keep transform box glued to moving/dragging overlays
  let _tboxRaf = null;
  function scheduleTboxSync() {
    if (_tboxRaf) return;
    _tboxRaf = requestAnimationFrame(() => {
      _tboxRaf = null;
      if (selectedOverlay) updateTransformBox();
    });
  }
  window.addEventListener('resize', scheduleTboxSync);
  document.addEventListener('pointermove', (e) => {
    if (selectedOverlay && e.buttons) scheduleTboxSync();
  });
  document.addEventListener('pointerup', () => scheduleTboxSync());

  // Corner handle resize logic (free mouse drag resize for Blur, Image/Logo, Text, Watermark)
  if (tbox) {
    tbox.querySelectorAll('.vs-th').forEach(handle => {
      handle.addEventListener('pointerdown', (e) => {
        if (!selectedOverlay || !stageEl) return;
        e.preventDefault();
        e.stopPropagation();
        const corner = handle.dataset.corner || 'se';
        const sx = e.clientX;
        const sy = e.clientY;
        const sr = stageEl.getBoundingClientRect();
        const kind = selectedOverlay;

        const initBlurW = vsState.blurW;
        const initBlurH = vsState.blurH;
        const initImgScale = vsState.imageScale;
        const initTextSz = parseInt(el('vsTextSize')?.value || '42', 10);
        const initWmSz = parseInt(el('vsWmSize')?.value || '28', 10);

        const dirX = corner.includes('w') ? -1 : 1;
        const dirY = corner.includes('n') ? -1 : 1;

        const onMove = (ev) => {
          const dx = (ev.clientX - sx) * dirX;
          const dy = (ev.clientY - sy) * dirY;
          if (kind === 'blur') {
            const nw = Math.max(0.08, Math.min(1.0, initBlurW + (dx * 2) / Math.max(1, sr.width)));
            const nh = Math.max(0.03, Math.min(0.60, initBlurH + (dy * 2) / Math.max(1, sr.height)));
            vsState.blurW = nw;
            vsState.blurH = nh;
            const bwEl = el('vsBlurW');
            const bhEl = el('vsBlurH');
            if (bwEl) { bwEl.value = String(Math.round(nw * 100)); if (el('vsBlurWVal')) el('vsBlurWVal').textContent = `${bwEl.value}%`; }
            if (bhEl) { bhEl.value = String(Math.round(nh * 100)); if (el('vsBlurHVal')) el('vsBlurHVal').textContent = `${bhEl.value}%`; }
            if (typeof vsUpdateBlurBox === 'function') vsUpdateBlurBox();
          } else if (kind === 'img') {
            const delta = (dx + dy) * 0.5;
            const ns = Math.max(0.05, Math.min(0.85, initImgScale + (delta * 2) / Math.max(1, sr.width)));
            vsState.imageScale = ns;
            const sEl = el('vsImgScale');
            if (sEl) { sEl.value = String(Math.round(ns * 100)); if (el('vsImgScaleVal')) el('vsImgScaleVal').textContent = `${sEl.value}%`; }
            vsSyncOverlays();
          } else if (kind === 'text') {
            const delta = (dx + dy) * 0.5;
            const nsz = Math.max(14, Math.min(140, Math.round(initTextSz + delta * 0.45)));
            const tEl = el('vsTextSize');
            if (tEl) { tEl.value = String(nsz); if (el('vsTextSizeVal')) el('vsTextSizeVal').textContent = `${nsz}px`; }
            vsSyncOverlays();
          } else if (kind === 'wm') {
            const delta = (dx + dy) * 0.5;
            const nsz = Math.max(12, Math.min(120, Math.round(initWmSz + delta * 0.45)));
            const wEl = el('vsWmSize');
            if (wEl) { wEl.value = String(nsz); if (el('vsWmSizeVal')) el('vsWmSizeVal').textContent = `${nsz}px`; }
            vsSyncOverlays();
          }
          updateTransformBox();
        };

        const onUp = () => {
          window.removeEventListener('pointermove', onMove);
          window.removeEventListener('pointerup', onUp);
          updateTransformBox();
        };
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
      });
    });
  }

  // Smooth mouse wheel resize when an overlay is selected
  if (stageEl) {
    stageEl.addEventListener('wheel', (e) => {
      if (!selectedOverlay) return;
      e.preventDefault();
      const step = e.deltaY < 0 ? 1 : -1;
      if (selectedOverlay === 'img') {
        const ns = Math.max(0.05, Math.min(0.85, vsState.imageScale + step * 0.02));
        vsState.imageScale = ns;
        const sEl = el('vsImgScale');
        if (sEl) { sEl.value = String(Math.round(ns * 100)); if (el('vsImgScaleVal')) el('vsImgScaleVal').textContent = `${sEl.value}%`; }
      } else if (selectedOverlay === 'text') {
        const tEl = el('vsTextSize');
        if (tEl) {
          const nsz = Math.max(14, Math.min(140, parseInt(tEl.value || '42', 10) + step * 2));
          tEl.value = String(nsz);
          if (el('vsTextSizeVal')) el('vsTextSizeVal').textContent = `${nsz}px`;
        }
      } else if (selectedOverlay === 'wm') {
        const wEl = el('vsWmSize');
        if (wEl) {
          const nsz = Math.max(12, Math.min(120, parseInt(wEl.value || '28', 10) + step * 2));
          wEl.value = String(nsz);
          if (el('vsWmSizeVal')) el('vsWmSizeVal').textContent = `${nsz}px`;
        }
      } else if (selectedOverlay === 'blur') {
        vsState.blurW = Math.max(0.08, Math.min(1.0, vsState.blurW + step * 0.02));
        vsState.blurH = Math.max(0.03, Math.min(0.60, vsState.blurH + step * 0.01));
        if (el('vsBlurW')) { el('vsBlurW').value = String(Math.round(vsState.blurW * 100)); if (el('vsBlurWVal')) el('vsBlurWVal').textContent = `${el('vsBlurW').value}%`; }
        if (el('vsBlurH')) { el('vsBlurH').value = String(Math.round(vsState.blurH * 100)); if (el('vsBlurHVal')) el('vsBlurHVal').textContent = `${el('vsBlurH').value}%`; }
        if (typeof vsUpdateBlurBox === 'function') vsUpdateBlurBox();
      }
      vsSyncOverlays();
      updateTransformBox();
    }, { passive: false });
  }

  function selectOverlay(kind) {
    selectedOverlay = kind;
    Object.keys(overlayMap).forEach(k => {
      const n = overlayMap[k]();
      if (n) n.classList.toggle('vs-selected', k === kind);
    });
    updateTransformBox();
  }

  Object.keys(overlayMap).forEach(k => {
    const n = overlayMap[k]();
    if (n) {
      n.addEventListener('pointerdown', (e) => {
        e.stopPropagation();
        selectOverlay(k);
      });
    }
  });

  // Click anywhere outside overlays (video, dark letterbox area, stage, right panel): deselect overlay
  document.addEventListener('pointerdown', (e) => {
    if (!selectedOverlay) return;
    const modal = el('videoStudioModal');
    if (!modal || modal.classList.contains('hidden')) return;
    const clickedOverlay = e.target && e.target.closest && (e.target.closest('.vs-drag-item') || e.target.closest('#vsTransformBox'));
    if (!clickedOverlay) selectOverlay(null);
  });

  const pop = el('vsLayersPopover');

  // Keyboard shortcuts while Video Studio is open
  document.addEventListener('keydown', async (e) => {
    const modal = el('videoStudioModal');
    if (!modal || modal.classList.contains('hidden')) return;
    const tag = (document.activeElement?.tagName || '').toLowerCase();
    const inField = (tag === 'input' || tag === 'textarea' || tag === 'select');

    // Esc closes popover first, then modal
    if (e.key === 'Escape') {
      if (pop && !pop.classList.contains('hidden')) {
        pop.classList.add('hidden');
        e.stopPropagation();
        return;
      }
      if (selectedOverlay) {
        selectOverlay(null);
        e.stopPropagation();
        return;
      }
      if (typeof vsCloseModal === 'function') vsCloseModal();
      return;
    }

    if (inField) return;

    // Space: Play / Pause preview video
    if (e.code === 'Space') {
      e.preventDefault();
      if (el('vsPlayPauseBtn')) el('vsPlayPauseBtn').click();
      return;
    }

    // Delete / Backspace: remove selected overlay immediately
    if ((e.key === 'Delete' || e.key === 'Backspace') && selectedOverlay) {
      e.preventDefault();
      if (selectedOverlay === 'img') {
        vsState.imagePath = '';
        vsState.imageUrl = '';
        vsState.imageName = '';
        if (el('vsImgControls')) el('vsImgControls').classList.add('hidden');
        if (el('vsBtnClearImage')) el('vsBtnClearImage').classList.add('hidden');
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Deleted image overlay.';
      } else if (selectedOverlay === 'text' && el('vsTextInput')) {
        el('vsTextInput').value = '';
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Deleted normal text.';
      } else if (selectedOverlay === 'wm' && el('vsWmInput')) {
        el('vsWmInput').value = '';
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Deleted watermark text.';
      } else if (selectedOverlay === 'blur' && el('vsBlurEnabled')) {
        el('vsBlurEnabled').checked = false;
        if (el('vsBlurControls')) el('vsBlurControls').classList.add('hidden');
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Turned off Blur Box.';
      }
      selectOverlay(null);
      if (typeof vsApplyOverlayPositions === 'function') vsApplyOverlayPositions();
      return;
    }

    // Ctrl+C: copy selected text / watermark / image info
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c' && selectedOverlay) {
      if (selectedOverlay === 'text' && el('vsTextInput')?.value) {
        copiedOverlay = { type: 'text', value: el('vsTextInput').value };
        try { await navigator.clipboard.writeText(copiedOverlay.value); } catch (_) {}
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Copied text!';
      } else if (selectedOverlay === 'wm' && el('vsWmInput')?.value) {
        copiedOverlay = { type: 'wm', value: el('vsWmInput').value };
        try { await navigator.clipboard.writeText(copiedOverlay.value); } catch (_) {}
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Copied watermark!';
      } else if (selectedOverlay === 'img' && vsState.imageUrl) {
        copiedOverlay = { type: 'img', url: vsState.imageUrl, path: vsState.imagePath, name: vsState.imageName };
        if (el('vsStatusMsg')) el('vsStatusMsg').textContent = 'Copied image! Press Ctrl+V to paste.';
      }
    }
  });
})();

// --- Searchable System Font Picker ---
(function initVsFontPicker() {
  const trigger = el('vsFontTrigger');
  const label = el('vsFontTriggerLabel');
  const pop = el('vsFontPopover');
  const search = el('vsFontSearch');
  const list = el('vsFontList');
  const hiddenSel = el('vsFontSelect');
  if (!trigger || !pop || !search || !list || !hiddenSel) return;

  function renderFontItems(query) {
    const q = (query || '').trim().toLowerCase();
    const curVal = hiddenSel.value || '';
    list.innerHTML = '';
    const opts = Array.from(hiddenSel.options);
    let shown = 0;
    for (const opt of opts) {
      const name = opt.textContent || '';
      if (q && !name.toLowerCase().includes(q)) continue;
      const row = document.createElement('div');
      row.className = 'vs-font-item' + (opt.value === curVal ? ' active' : '');
      row.textContent = name;
      row.title = name;
      row.addEventListener('click', () => {
        hiddenSel.value = opt.value;
        if (label) label.textContent = name;
        pop.classList.add('hidden');
        hiddenSel.dispatchEvent(new Event('change'));
      });
      list.appendChild(row);
      shown++;
    }
    if (!shown) {
      const empty = document.createElement('div');
      empty.style.cssText = 'padding:8px;font-size:12px;color:#94a3b8;text-align:center;';
      empty.textContent = 'No font matched.';
      list.appendChild(empty);
    }
  }

  trigger.addEventListener('click', (e) => {
    e.stopPropagation();
    const wasHidden = pop.classList.contains('hidden');
    if (wasHidden) {
      if (hiddenSel.options.length <= 1 && typeof vsLoadSystemFonts === 'function') {
        vsState.fontsLoaded = false;
        vsLoadSystemFonts().then(() => renderFontItems(search.value));
      }
      renderFontItems(search.value);
      pop.classList.remove('hidden');
      setTimeout(() => search.focus(), 20);
    } else {
      pop.classList.add('hidden');
    }
  });
  search.addEventListener('input', () => renderFontItems(search.value));
  search.addEventListener('click', (e) => e.stopPropagation());
  document.addEventListener('click', (e) => {
    if (!pop.classList.contains('hidden') && !pop.contains(e.target) && e.target !== trigger) {
      pop.classList.add('hidden');
    }
  });
})();

// --- Multi-Watermark Manager (Unlimited Watermarks, Click-to-Edit Popup, Click-Outside Hides Cleanly) ---
(function initVsMultiWatermarks() {
  const btnAdd = el('vsBtnAddWatermark');
  const panel = el('vsWmEditorPanel');
  const stage = el('vsStage');
  if (!btnAdd || !panel || !stage) return;

  if (!Array.isArray(vsState.watermarks)) vsState.watermarks = [];
  let activeWmId = null;
  let wmFontsPopulated = false;

  // Dedicated transform box ONLY for selected watermark (never stuck, hides on click-outside/Esc)
  let wmBox = el('vsWmTransformBox');
  if (!wmBox) {
    wmBox = document.createElement('div');
    wmBox.id = 'vsWmTransformBox';
    wmBox.className = 'vs-transform-box hidden';
    ['nw', 'ne', 'sw', 'se'].forEach(c => {
      const h = document.createElement('div');
      h.className = `vs-th ${c}`;
      h.dataset.corner = c;
      wmBox.appendChild(h);
    });
    stage.appendChild(wmBox);
  }

  function getActiveWm() {
    return vsState.watermarks.find(w => w.id === activeWmId) || null;
  }

  function getWmNode(id) {
    return stage.querySelector(`[data-wm-id="${id}"]`);
  }

  function updateWmTransformBox() {
    const w = getActiveWm();
    if (!w) { wmBox.classList.add('hidden'); return; }
    const node = getWmNode(w.id);
    if (!node) { wmBox.classList.add('hidden'); return; }
    const sr = stage.getBoundingClientRect();
    const tr = node.getBoundingClientRect();
    if (sr.width < 10 || tr.width < 2 || tr.height < 2) { wmBox.classList.add('hidden'); return; }
    wmBox.style.left = `${tr.left - sr.left}px`;
    wmBox.style.top = `${tr.top - sr.top}px`;
    wmBox.style.width = `${tr.width}px`;
    wmBox.style.height = `${tr.height}px`;
    wmBox.classList.remove('hidden');
  }

  async function ensureWmFonts() {
    const sel = el('vsWmEdFont');
    if (!sel || wmFontsPopulated) return;
    try {
      const res = await fetch('/api/video/fonts');
      const data = await res.json();
      const fonts = data.fonts || [];
      sel.innerHTML = '<option value="">Default System Font</option>';
      fonts.forEach(f => {
        const opt = document.createElement('option');
        opt.value = f.name;
        opt.textContent = f.name;
        sel.appendChild(opt);
      });
      wmFontsPopulated = true;
      const aw = getActiveWm();
      if (aw) sel.value = aw.font || '';
    } catch (_) {}
  }

  function populateEditorFromWm(w) {
    if (!w) { panel.classList.add('hidden'); return; }
    ensureWmFonts();
    if (el('vsWmEdText1')) el('vsWmEdText1').value = w.text1 || '';
    if (el('vsWmEdCol1')) el('vsWmEdCol1').value = w.col1 || '#000000';
    if (el('vsWmEdStroke1')) el('vsWmEdStroke1').value = w.stroke1 || '#ffffff';
    if (el('vsWmEdText2')) el('vsWmEdText2').value = w.text2 || '';
    if (el('vsWmEdCol2')) el('vsWmEdCol2').value = w.col2 || '#dc2626';
    if (el('vsWmEdStroke2')) el('vsWmEdStroke2').value = w.stroke2 || '#ffffff';
    if (el('vsWmEdFont')) el('vsWmEdFont').value = w.font || '';
    if (el('vsWmEdSize')) { el('vsWmEdSize').value = String(w.size || 30); if (el('vsWmEdSizeVal')) el('vsWmEdSizeVal').textContent = `${w.size || 30}px`; }
    if (el('vsWmEdStrokeW')) { el('vsWmEdStrokeW').value = String(w.strokeW ?? 2); if (el('vsWmEdStrokeWVal')) el('vsWmEdStrokeWVal').textContent = `${w.strokeW ?? 2}px`; }
    if (el('vsWmEdOpacity')) { el('vsWmEdOpacity').value = String(Math.round((w.opacity ?? 1) * 100)); if (el('vsWmEdOpacityVal')) el('vsWmEdOpacityVal').textContent = `${Math.round((w.opacity ?? 1) * 100)}%`; }
    if (el('vsWmEdAnim')) el('vsWmEdAnim').value = w.anim || 'none';
    if (el('vsWmEdAnimSpd')) { el('vsWmEdAnimSpd').value = String(w.animSpeed || 1.0); if (el('vsWmEdAnimSpdVal')) el('vsWmEdAnimSpdVal').textContent = `${parseFloat(w.animSpeed || 1).toFixed(1)}x`; }
    panel.classList.remove('hidden');
  }

  function selectWm(id) {
    activeWmId = id;
    const w = getActiveWm();
    populateEditorFromWm(w);
    updateWmTransformBox();
  }

  function renderWmNode(w) {
    let node = getWmNode(w.id);
    if (!node) {
      node = document.createElement('div');
      node.dataset.wmId = w.id;
      node.className = 'vs-drag-item vs-wm-overlay';
      node.style.zIndex = '18';
      stage.appendChild(node);

      // Click to select + drag freely
      node.addEventListener('pointerdown', (e) => {
        e.preventDefault();
        e.stopPropagation();
        selectWm(w.id);
        const sr = stage.getBoundingClientRect();
        const startX = e.clientX;
        const startY = e.clientY;
        const initX = w.x;
        const initY = w.y;
        const onMove = (ev) => {
          w.x = Math.max(0.02, Math.min(0.98, initX + (ev.clientX - startX) / Math.max(1, sr.width)));
          w.y = Math.max(0.02, Math.min(0.98, initY + (ev.clientY - startY) / Math.max(1, sr.height)));
          node.style.left = `${w.x * 100}%`;
          node.style.top = `${w.y * 100}%`;
          updateWmTransformBox();
        };
        const onUp = () => {
          window.removeEventListener('pointermove', onMove);
          window.removeEventListener('pointerup', onUp);
          updateWmTransformBox();
        };
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
      });
    }

    const stageH = stage.clientHeight || (vsState.aspectRatio === '9:16' ? 460 : 360);
    const scaleRef = stageH / 1080;
    const strokePx = w.strokeW > 0 ? Math.max(0.5, Math.min(4.5, w.strokeW * scaleRef * 0.75)).toFixed(1) : '0';

    node.innerHTML = '';
    const mkSpan = (txt, fc, sc) => {
      const sp = document.createElement('span');
      sp.textContent = txt;
      sp.style.color = fc;
      sp.style.fontWeight = '700';
      sp.style.lineHeight = '1.35';
      if (w.font) sp.style.fontFamily = `'${w.font}', sans-serif`;
      if (w.strokeW > 0) {
        sp.style.webkitTextStroke = `${strokePx}px ${sc}`;
        sp.style.paintOrder = 'stroke fill';
      } else {
        sp.style.webkitTextStroke = '0px transparent';
      }
      return sp;
    };
    if (w.text1) node.appendChild(mkSpan(w.text1, w.col1 || '#000000', w.stroke1 || '#ffffff'));
    if (w.text2) node.appendChild(mkSpan(w.text2, w.col2 || '#dc2626', w.stroke2 || '#ffffff'));
    if (!w.text1 && !w.text2) node.appendChild(mkSpan('Watermark', '#ffffff', '#000000'));

    node.style.left = `${w.x * 100}%`;
    node.style.top = `${w.y * 100}%`;
    node.style.fontSize = `${Math.max(10, Math.round((w.size || 30) * scaleRef))}px`;
    node.style.opacity = String(w.opacity ?? 1);
    node.style.whiteSpace = 'pre';
    node.style.display = 'inline-flex';
    node.style.gap = '0.24em';
    vsApplyOverlayAnim(node, w.anim || 'none', w.animSpeed || 1.0);
    if (activeWmId === w.id) updateWmTransformBox();
  }

  // Corner resize handles on #vsWmTransformBox
  wmBox.querySelectorAll('.vs-th').forEach(handle => {
    handle.addEventListener('pointerdown', (e) => {
      const w = getActiveWm();
      if (!w) return;
      e.preventDefault();
      e.stopPropagation();
      const corner = handle.dataset.corner || 'se';
      const dirX = corner.includes('w') ? -1 : 1;
      const dirY = corner.includes('n') ? -1 : 1;
      const sx = e.clientX;
      const sy = e.clientY;
      const initSz = w.size || 30;
      const onMove = (ev) => {
        const delta = ((ev.clientX - sx) * dirX + (ev.clientY - sy) * dirY) * 0.5;
        w.size = Math.max(12, Math.min(120, Math.round(initSz + delta * 0.55)));
        if (el('vsWmEdSize')) { el('vsWmEdSize').value = String(w.size); if (el('vsWmEdSizeVal')) el('vsWmEdSizeVal').textContent = `${w.size}px`; }
        renderWmNode(w);
      };
      const onUp = () => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        updateWmTransformBox();
      };
      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
    });
  });

  // Add new watermark button (unlimited)
  btnAdd.addEventListener('click', () => {
    const idx = vsState.watermarks.length;
    const newWm = {
      id: 'wm_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6),
      text1: 'បកប្រែដោយ៖',
      col1: '#000000',
      stroke1: '#ffffff',
      text2: 'SL Sabay',
      col2: '#dc2626',
      stroke2: '#ffffff',
      font: '',
      size: 32,
      strokeW: 2,
      opacity: 1.0,
      anim: 'none',
      animSpeed: 1.0,
      x: 0.5,
      y: Math.min(0.85, 0.14 + (idx % 5) * 0.12),
    };
    vsState.watermarks.push(newWm);
    renderWmNode(newWm);
    selectWm(newWm.id);
  });

  // Editor input bindings
  const bindWmField = (id, key, transform, labelId, suffix) => {
    const n = el(id);
    if (!n) return;
    const fn = () => {
      const w = getActiveWm();
      if (!w) return;
      const val = transform ? transform(n.value) : n.value;
      w[key] = val;
      if (labelId && el(labelId)) el(labelId).textContent = `${n.value}${suffix || ''}`;
      renderWmNode(w);
    };
    n.addEventListener('input', fn);
    n.addEventListener('change', fn);
  };
  bindWmField('vsWmEdText1', 'text1');
  bindWmField('vsWmEdCol1', 'col1');
  bindWmField('vsWmEdStroke1', 'stroke1');
  bindWmField('vsWmEdText2', 'text2');
  bindWmField('vsWmEdCol2', 'col2');
  bindWmField('vsWmEdStroke2', 'stroke2');
  bindWmField('vsWmEdFont', 'font');
  bindWmField('vsWmEdSize', 'size', v => parseInt(v, 10) || 30, 'vsWmEdSizeVal', 'px');
  bindWmField('vsWmEdStrokeW', 'strokeW', v => parseInt(v, 10) || 0, 'vsWmEdStrokeWVal', 'px');
  bindWmField('vsWmEdOpacity', 'opacity', v => (parseInt(v, 10) || 100) / 100, 'vsWmEdOpacityVal', '%');
  bindWmField('vsWmEdAnim', 'anim');
  bindWmField('vsWmEdAnimSpd', 'animSpeed', v => parseFloat(v) || 1.0, 'vsWmEdAnimSpdVal', 'x');

  // Delete selected watermark
  if (el('vsWmBtnDelete')) {
    el('vsWmBtnDelete').addEventListener('click', () => {
      if (!activeWmId) return;
      const node = getWmNode(activeWmId);
      if (node) node.remove();
      vsState.watermarks = vsState.watermarks.filter(w => w.id !== activeWmId);
      selectWm(null);
    });
  }

  // Click anywhere outside watermark / editor panel: hide editor AND blue box completely!
  document.addEventListener('pointerdown', (e) => {
    if (!activeWmId) return;
    const t = e.target;
    if (!t || !t.closest) return;
    if (t.closest('[data-wm-id]') || t.closest('#vsWmTransformBox') || t.closest('#vsWmEditorPanel') || t.closest('#vsBtnAddWatermark')) return;
    selectWm(null);
  });

  // Escape or Delete shortcut
  document.addEventListener('keydown', (e) => {
    if (!activeWmId) return;
    const tag = (document.activeElement?.tagName || '').toLowerCase();
    const inField = (tag === 'input' || tag === 'textarea' || tag === 'select');
    if (e.key === 'Escape') {
      selectWm(null);
    } else if ((e.key === 'Delete' || e.key === 'Backspace') && !inField) {
      const node = getWmNode(activeWmId);
      if (node) node.remove();
      vsState.watermarks = vsState.watermarks.filter(w => w.id !== activeWmId);
      selectWm(null);
    }
  });

  // Re-render sizes cleanly on window resize
  window.addEventListener('resize', () => {
    vsState.watermarks.forEach(w => renderWmNode(w));
    updateWmTransformBox();
  });
})();

// --- Undo / Redo (Ctrl+Z / Ctrl+Y) & Project Auto-Save (.aisub) ---
(function initUndoRedoAndProjects() {
  const btnUndo = el('btnUndo');
  const btnRedo = el('btnRedo');
  const btnProj = el('btnProjects');
  const modal = el('projectsModal');
  const btnClose = el('btnCloseProjects');
  const projList = el('projList');
  const nameInput = el('projNameInput');
  const btnSave = el('btnProjSave');
  const btnImport = el('btnProjImport');
  const importInput = el('projImportInput');
  const badge = el('projAutosaveBadge');

  function getStudioSnapshot() {
    return {
      aspectRatio: vsState?.aspectRatio || '9:16',
      exportDir: el('vsExportDir')?.value || '',
      exportName: el('vsExportName')?.value || 'AI_Subtitle_Studio',
      watermarks: Array.isArray(vsState?.watermarks) ? vsState.watermarks : [],
      blurEnabled: !!el('vsBlurEnabled')?.checked,
      blurX: vsState?.blurX ?? 0.5,
      blurY: vsState?.blurY ?? 0.86,
      blurW: vsState?.blurW ?? 0.85,
      blurH: vsState?.blurH ?? 0.12,
      blurStrength: vsState?.blurStrength ?? 18,
      blurColor: el('vsBlurColor')?.value || '#0f172a',
      blurOpacity: parseInt(el('vsBlurOpacity')?.value ?? '22', 10),
    };
  }

  function applyStudioSnapshot(st) {
    if (!st || typeof st !== 'object') return;
    if (st.exportDir && el('vsExportDir')) {
      el('vsExportDir').value = st.exportDir;
      try { localStorage.setItem('ai_sub_vs_export_dir', st.exportDir); } catch (_) {}
    }
    if (st.exportName && el('vsExportName')) el('vsExportName').value = st.exportName;
    if (st.aspectRatio) vsState.aspectRatio = st.aspectRatio;
    if (el('vsBlurEnabled')) el('vsBlurEnabled').checked = !!st.blurEnabled;
    if (el('vsBlurColor') && st.blurColor) el('vsBlurColor').value = st.blurColor;
    if (el('vsBlurOpacity') && st.blurOpacity !== undefined) el('vsBlurOpacity').value = String(st.blurOpacity);
    if (typeof vsUpdateBlurBox === 'function') vsUpdateBlurBox();
  }

  async function refreshUndoButtons() {
    try {
      const res = await fetch('/api/undo/status');
      const d = await res.json();
      if (btnUndo) btnUndo.disabled = !d.can_undo;
      if (btnRedo) btnRedo.disabled = !d.can_redo;
    } catch (_) {}
  }

  async function doUndo() {
    try {
      const res = await fetch('/api/undo', { method: 'POST' });
      const d = await res.json();
      if (d.ok) {
        await refreshJobs();
        if (badge) badge.textContent = `↶ Undone (${d.count} files)`;
      }
      refreshUndoButtons();
    } catch (_) {}
  }

  async function doRedo() {
    try {
      const res = await fetch('/api/redo', { method: 'POST' });
      const d = await res.json();
      if (d.ok) {
        await refreshJobs();
        if (badge) badge.textContent = `↷ Redone (${d.count} files)`;
      }
      refreshUndoButtons();
    } catch (_) {}
  }

  if (btnUndo) btnUndo.addEventListener('click', doUndo);
  if (btnRedo) btnRedo.addEventListener('click', doRedo);

  document.addEventListener('keydown', (e) => {
    const tag = (document.activeElement?.tagName || '').toLowerCase();
    const editing = (tag === 'input' || tag === 'textarea' || document.activeElement?.isContentEditable);
    if (editing) return;
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z') {
      e.preventDefault();
      doUndo();
    } else if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'y' || (e.shiftKey && e.key.toLowerCase() === 'z'))) {
      e.preventDefault();
      doRedo();
    }
  });

  async function loadProjectList() {
    if (!projList) return;
    try {
      const res = await fetch('/api/projects');
      const d = await res.json();
      const items = d.projects || [];
      projList.innerHTML = '';
      if (!items.length) {
        projList.innerHTML = '<div style="font-size:12px;color:#94a3b8;text-align:center;padding:14px;">No saved projects yet.</div>';
        return;
      }
      items.forEach(p => {
        const row = document.createElement('div');
        row.style.cssText = 'display:flex;align-items:center;gap:6px;padding:7px 9px;border-radius:8px;background:rgba(255,255,255,0.04);border:1px solid rgba(148,163,184,0.18);';
        const dt = new Date((p.updated_at || 0) * 1000).toLocaleString();
        const label = p.is_autosave ? 'Auto-Save' : (p.display_name || p.name);
        row.innerHTML = `
          <div style="flex:1;min-width:0;">
            <div style="font-size:12.5px;font-weight:700;color:#f8fafc;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${label}</div>
            <div style="font-size:10.5px;color:#94a3b8;">${p.job_count || 0} file(s) • ${dt}</div>
          </div>
          <button type="button" class="mini-btn" data-act="open">Open</button>
          <a class="mini-btn" href="/api/projects/download/${encodeURIComponent(p.name)}" download style="text-decoration:none;">File</a>
          ${p.is_autosave ? '' : '<button type="button" class="mini-btn danger-mini-btn" data-act="del">✕</button>'}
        `;
        row.querySelector('[data-act="open"]').addEventListener('click', async () => {
          const lr = await fetch('/api/projects/load', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name: p.name }),
          });
          const ld = await lr.json();
          if (ld.ok) {
            applyStudioSnapshot(ld.studio);
            await refreshJobs();
            refreshUndoButtons();
            if (modal) modal.classList.add('hidden');
          }
        });
        const delBtn = row.querySelector('[data-act="del"]');
        if (delBtn) {
          delBtn.addEventListener('click', async () => {
            await fetch(`/api/projects/${encodeURIComponent(p.name)}`, { method: 'DELETE' });
            loadProjectList();
          });
        }
        projList.appendChild(row);
      });
    } catch (_) {}
  }

  if (btnProj) {
    btnProj.addEventListener('click', () => {
      if (modal) modal.classList.remove('hidden');
      loadProjectList();
    });
  }
  if (btnClose) btnClose.addEventListener('click', () => modal && modal.classList.add('hidden'));
  if (modal) {
    modal.addEventListener('click', (e) => {
      if (e.target === modal) modal.classList.add('hidden');
    });
  }

  if (btnSave) {
    btnSave.addEventListener('click', async () => {
      const nm = (nameInput?.value || '').trim();
      const res = await fetch('/api/projects/save', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: nm, studio: getStudioSnapshot() }),
      });
      const d = await res.json();
      if (d.ok) {
        if (nameInput) nameInput.value = '';
        if (badge) badge.textContent = `● Saved "${d.name}"`;
        loadProjectList();
      }
    });
  }

  if (btnImport && importInput) {
    btnImport.addEventListener('click', () => importInput.click());
    importInput.addEventListener('change', async () => {
      const f = importInput.files?.[0];
      if (!f) return;
      const fd = new FormData();
      fd.append('file', f);
      const res = await fetch('/api/projects/import', { method: 'POST', body: fd });
      const d = await res.json();
      if (d.ok) {
        applyStudioSnapshot(d.studio);
        await refreshJobs();
        loadProjectList();
        if (modal) modal.classList.add('hidden');
      }
      importInput.value = '';
    });
  }

  // Silent Auto-Save every 20 seconds when queue has files
  setInterval(async () => {
    try {
      if (!Array.isArray(state?.jobs) || !state.jobs.length) return;
      const res = await fetch('/api/projects/autosave', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ studio: getStudioSnapshot() }),
      });
      const d = await res.json();
      if (d.ok && badge) {
        const tm = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
        badge.textContent = `● Auto-saved ${tm}`;
      }
    } catch (_) {}
  }, 20000);

  refreshUndoButtons();
  setInterval(refreshUndoButtons, 4000);
})();


async function forceRefreshApp(showToast = true) {
  const btns = [el('btnRefreshApp'), el('btnRefreshQueue')].filter(Boolean);
  btns.forEach((b) => { b.classList.add('is-refreshing'); b.disabled = true; });
  try {
    // Unstick any frozen UI guards
    state.isRefreshing = false;
    state.isUploading = false;
    state.lastSubtitleKey = '';
    state.offlineStreak = 0;

    await refreshJobs();
    renderQueueTable(true);
    updateTtsFilesSummary();

    try {
      const uRes = await fetch('/api/undo/status', { cache: 'no-store' });
      if (uRes.ok) {
        const uData = await uRes.json();
        if (el('btnUndo')) el('btnUndo').disabled = !uData.can_undo;
        if (el('btnRedo')) el('btnRedo').disabled = !uData.can_redo;
      }
    } catch (_) {}

    if (typeof pollTtsStatus === 'function') {
      await pollTtsStatus();
    }

    if (showToast && typeof showAppNotice === 'function') {
      const n = state.jobs.length;
      showAppNotice(
        n === 0
          ? 'បាន Refresh រួចរាល់ — អត់មាន Files ទេ (0 files)'
          : `បាន Refresh រួចរាល់ — មាន ${n} file(s)`,
        'ok',
        2600
      );
    }
  } finally {
    btns.forEach((b) => { b.classList.remove('is-refreshing'); b.disabled = false; });
  }
}


async function restartDesktopApp() {
  const btn = el('btnRefreshApp');
  if (btn) {
    btn.classList.add('is-refreshing');
    btn.disabled = true;
  }
  if (typeof showAppNotice === 'function') {
    showAppNotice('កំពុង Save & បិទបើក App ឡើងវិញ...', 'warn', 4000);
  }
  try {
    if (state.dirtyJobIds && state.dirtyJobIds.size > 0 && typeof saveCurrentEdits === 'function') {
      await saveCurrentEdits();
    }
    await fetch('/api/projects/autosave', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ video_studio: {} }),
    }).catch(() => {});
    const res = await fetch('/api/app/restart', { method: 'POST' });
    if (!res.ok) throw new Error('Restart endpoint unavailable');
  } catch (_) {
    window.location.reload();
  }
}

if (el('btnRefreshApp')) el('btnRefreshApp').addEventListener('click', () => restartDesktopApp());
if (el('btnRefreshQueue')) el('btnRefreshQueue').addEventListener('click', () => forceRefreshApp(true));
document.addEventListener('keydown', (e) => {
  if (e.key === 'F5' || ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'r')) {
    e.preventDefault();
    forceRefreshApp(true);
  }
});


// --- CapCut-style Startup Project Hub ---
(function initProjectHub() {
  const hub = el('projectHubScreen');
  if (!hub) return;

  const grid = el('projectHubGrid');
  const nameInput = el('phNewProjectName');
  const btnCreate = el('phBtnCreate');
  const btnImport = el('phBtnImport');
  const importInput = el('phImportFile');
  const btnRefresh = el('phBtnRefresh');

  function escHtml(s) {
    return String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function fmtDate(ts) {
    if (!ts) return '';
    try {
      const d = new Date(Number(ts) * 1000);
      return d.toLocaleDateString([], { month: 'short', day: 'numeric' }) + ' ' + d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    } catch (_) {
      return '';
    }
  }

  function getStudioSnap() {
    try {
      if (typeof getStudioSnapshot === 'function') return getStudioSnapshot();
    } catch (_) {}
    return { aspectRatio: (typeof vsState !== 'undefined' && vsState.aspectRatio) ? vsState.aspectRatio : '9:16' };
  }

  async function renderHubProjects() {
    if (!grid) return;
    try {
      const res = await fetch('/api/projects', { cache: 'no-store' });
      const data = await res.json();
      const list = (data.projects || []).filter((p) => !p.is_autosave);
      if (list.length === 0) {
        grid.innerHTML = '<div class="ph-empty">No Projects</div>';
        return;
      }
      grid.innerHTML = list.map((p) => {
        const display = escHtml(p.display_name || p.name);
        const safeName = escHtml(p.name);
        const ratio = escHtml(p.aspect_ratio || '9:16');
        const files = Number(p.job_count || 0);
        const sizeLabel = escHtml(p.size_label || '');
        const dt = escHtml(fmtDate(p.updated_at));
        const thumbUrl = `/api/projects/thumbnail/${encodeURIComponent(p.name)}?t=${Math.floor(Number(p.updated_at || 0))}`;
        return `
          <div class="ph-card" data-proj="${safeName}" title="${display}">
            <div class="ph-thumb">
              <img class="ph-thumb-img" src="${thumbUrl}" alt="${display}" loading="lazy" onerror="this.style.display='none';if(this.nextElementSibling)this.nextElementSibling.style.display='block';" />
              <span class="ph-thumb-ico" style="display:none;">🎬</span>
              <span class="ph-badge">${ratio}</span>
              <span class="ph-badge ph-badge-right">${files} files</span>
              <button type="button" class="ph-card-del-float" data-del="${safeName}" title="Delete">🗑</button>
            </div>
            <div class="ph-info">
              <div class="ph-card-name">${display}</div>
              <div class="ph-card-meta"><span>${sizeLabel}</span><span>${dt}</span></div>
            </div>
          </div>
        `;
      }).join('');

      grid.querySelectorAll('.ph-card').forEach((card) => {
        card.addEventListener('click', (e) => {
          if (e.target.closest('button')) return;
          openProject(card.dataset.proj);
        });
      });
      grid.querySelectorAll('[data-open]').forEach((b) => {
        b.addEventListener('click', (e) => {
          e.stopPropagation();
          openProject(b.dataset.open);
        });
      });
      grid.querySelectorAll('[data-del]').forEach((b) => {
        b.addEventListener('click', async (e) => {
          e.stopPropagation();
          const nm = b.dataset.del;
          await fetch(`/api/projects/${encodeURIComponent(nm)}`, { method: 'DELETE' });
          if (state.activeProjectName === nm) state.activeProjectName = '';
          renderHubProjects();
        });
      });
    } catch (_) {
      grid.innerHTML = '<div class="ph-empty">No Projects</div>';
    }
  }

  async function openProject(name) {
    const res = await fetch('/api/projects/load', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name }),
    });
    const d = await res.json();
    if (d.ok) {
      state.activeProjectName = name;
      state.activeJobId = null;
      state.activeSegments = [];
      state.lastSubtitleKey = '';
      if (typeof applyStudioSnapshot === 'function') {
        try { applyStudioSnapshot(d.studio); } catch (_) {}
      }
      hub.classList.add('hidden');
      document.body.classList.remove('in-project-hub');
      await refreshJobs();
      renderQueueTable(true);
      updateTtsFilesSummary();
      const projBtn = el('btnProjects');
      if (projBtn) {
        const sp = projBtn.querySelector('span');
        if (sp) sp.textContent = d.name || name;
      }
    }
  }

  async function createProject() {
    const nm = nameInput ? nameInput.value.trim() : '';
    const res = await fetch('/api/projects/create', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: nm, studio: getStudioSnap() }),
    });
    const d = await res.json();
    if (d.ok) {
      state.activeProjectName = d.name;
      state.activeJobId = null;
      state.activeSegments = [];
      state.lastSubtitleKey = '';
      if (nameInput) nameInput.value = '';
      hub.classList.add('hidden');
      document.body.classList.remove('in-project-hub');
      await refreshJobs();
      renderQueueTable(true);
      updateActiveSubtitleView(null);
      updateTtsFilesSummary();
      const projBtn = el('btnProjects');
      if (projBtn) {
        const sp = projBtn.querySelector('span');
        if (sp) sp.textContent = d.display_name || d.name;
      }
    }
  }

  window.openProjectHub = async () => {
    try {
      if (state.dirtyJobIds && state.dirtyJobIds.size > 0 && typeof saveCurrentEdits === 'function') {
        await saveCurrentEdits();
      }
      if (state.activeProjectName) {
        await fetch('/api/projects/autosave', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: state.activeProjectName, studio: getStudioSnap() }),
        });
      }
    } catch (_) {}
    hub.classList.remove('hidden');
    document.body.classList.add('in-project-hub');
    renderHubProjects();
  };

  if (btnCreate) btnCreate.addEventListener('click', createProject);
  if (nameInput) nameInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') createProject(); });
  if (btnRefresh) btnRefresh.addEventListener('click', renderHubProjects);
  if (btnImport && importInput) {
    btnImport.addEventListener('click', () => importInput.click());
    importInput.addEventListener('change', async () => {
      const f = importInput.files?.[0];
      if (!f) return;
      const fd = new FormData();
      fd.append('file', f);
      const res = await fetch('/api/projects/import', { method: 'POST', body: fd });
      const d = await res.json();
      importInput.value = '';
      if (d.ok) {
        state.activeProjectName = d.name || '';
        hub.classList.add('hidden');
      document.body.classList.remove('in-project-hub');
        await refreshJobs();
        renderQueueTable(true);
        updateTtsFilesSummary();
      }
    });
  }

  // Clicking top-bar Projects button returns to Project Hub (saves active project first)
  const topProjBtn = el('btnProjects');
  if (topProjBtn) {
    topProjBtn.addEventListener('click', (e) => {
      e.preventDefault();
      e.stopImmediatePropagation();
      window.openProjectHub();
    }, true);
  }

  // Auto-save active project every 20 seconds into its own .aisub file
  setInterval(async () => {
    try {
      if (!hub.classList.contains('hidden')) return;
      if (!state.activeProjectName) return;
      await fetch('/api/projects/autosave', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: state.activeProjectName, studio: getStudioSnap() }),
      });
    } catch (_) {}
  }, 20000);

  // Also pass active project name on app restart autosave
  renderHubProjects();
})();


// --- Auto-Update Checker (silent on launch, one-click install) ---
(function initAutoUpdater() {
  async function checkUpdates() {
    try {
      const res = await fetch('/api/update/check', { cache: 'no-store' });
      const d = await res.json();
      if (!d.ok || !d.update_available) return;
      let bar = document.getElementById('appUpdateBar');
      if (!bar) {
        bar = document.createElement('div');
        bar.id = 'appUpdateBar';
        bar.style.cssText = 'position:fixed;bottom:16px;right:16px;z-index:99998;display:flex;align-items:center;gap:12px;padding:11px 16px;border-radius:12px;background:rgba(15,23,42,0.96);border:1px solid rgba(56,189,248,0.65);box-shadow:0 12px 32px rgba(0,0,0,0.48);color:#e2e8f0;font-size:13px;';
        document.body.appendChild(bar);
      }
      bar.innerHTML = `<span>🚀 Update <b>v${d.latest_version}</b></span><button type="button" id="btnDoUpdate" style="padding:6px 12px;border-radius:8px;border:0;background:#0ea5e9;color:#fff;font-weight:700;cursor:pointer;">Update Now</button><button type="button" id="btnSkipUpdate" style="background:transparent;border:0;color:#94a3b8;cursor:pointer;font-size:15px;">✕</button>`;
      document.getElementById('btnSkipUpdate').onclick = () => bar.remove();
      document.getElementById('btnDoUpdate').onclick = async () => {
        const b = document.getElementById('btnDoUpdate');
        b.disabled = true;
        b.textContent = 'Downloading...';
        await fetch('/api/update/install', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ download_url: d.download_url, sha256: d.sha256 }),
        });
        const iv = setInterval(async () => {
          try {
            const sr = await fetch('/api/update/status', { cache: 'no-store' });
            const st = await sr.json();
            if (st.status === 'downloading') b.textContent = `${st.pct || 0}%`;
            else if (st.status === 'installing') { b.textContent = 'Installing...'; clearInterval(iv); }
            else if (st.status === 'error') { b.textContent = 'Error'; b.disabled = false; clearInterval(iv); }
          } catch (_) { clearInterval(iv); }
        }, 700);
      };
    } catch (_) {}
  }
  setTimeout(checkUpdates, 4000);
})();
