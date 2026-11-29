'use strict';
const $ = id => document.getElementById(id);
let data = null, scope = '', folder = '', lastRecentKey = '', lastFoldersKey = '', fetching = false, failed = false;
const fileMode = window.location.protocol === 'file:';
const demoMode = new URLSearchParams(window.location.search).get('demo') === '1';
const number = n => new Intl.NumberFormat('en-GB').format(n ?? 0);
const bytes = n => {
  if (!Number.isFinite(n)) return '—';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']; let i = 0;
  while (Math.abs(n) >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${new Intl.NumberFormat('en-GB', { maximumFractionDigits: i >= 3 ? 2 : 1 }).format(n)} ${units[i]}`;
};
function duration(seconds) {
  if (!Number.isFinite(seconds)) return '—';
  if (seconds < 60) return 'Under 1 min';
  const minutes = Math.ceil(seconds / 60), hours = Math.floor(minutes / 60), days = Math.floor(hours / 24);
  if (days) return `${days}d ${hours % 24}h`;
  if (hours) return `${hours}h ${minutes % 60}m`;
  return `${minutes} min`;
}
function set(id, text) { $(id).textContent = text; }
function since(timestamp) {
  const seconds = Math.max(0, Date.now() / 1000 - timestamp);
  if (seconds < 5) return 'just now';
  if (seconds < 60) return `${Math.floor(seconds)}s ago`;
  return `${Math.floor(seconds / 60)}m ago`;
}
function escape(text) { return String(text).replace(/[&<>"']/g, c => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' }[c])); }
function etaLabel(group, brief = false) {
  if (group.eta_reason === 'incomplete_scan') return 'Scan incomplete';
  if (group.eta_reason === 'complete') return brief ? 'Complete' : 'All available';
  if (group.eta_reason === 'learning') return brief ? 'Learning' : 'Learning…';
  if (group.eta_reason === 'no_recent_progress') return brief ? 'No recent progress' : 'Awaiting progress';
  return `~${duration(group.eta_seconds)}`;
}
function renderChart(snapshot) {
  const history = snapshot.history.map(h => ({ at: h.at, ...(h.groups[scope] || {}) })).filter(h => Number.isFinite(h.available_bytes));
  if (history.length < 2) {
    $('chart').innerHTML = '<div class="chart-empty">Your progress chart will appear after two scans.</div>';
    set('chart-range', 'Collecting samples'); set('chart-gain', ''); return;
  }
  const values = history.map(h => h.available_bytes), first = history[0], last = history.at(-1);
  const minimum = Math.min(...values), maximum = Math.max(...values), padding = Math.max((maximum - minimum) * .18, 1024 ** 2 * 50);
  const low = Math.max(0, minimum - padding), high = maximum + padding;
  const width = 740, height = 202, left = 72, right = 16, top = 13, bottom = 32;
  const x = t => left + (t - first.at) / Math.max(1, last.at - first.at) * (width - left - right);
  const y = v => height - bottom - (v - low) / (high - low) * (height - bottom - top);
  const points = history.map(h => `${x(h.at).toFixed(1)},${y(h.available_bytes).toFixed(1)}`);
  const line = `M${points.join(' L')}`;
  const area = `${line} L${x(last.at)},${height - bottom} L${left},${height - bottom} Z`;
  let grid = '';
  for (let i = 0; i <= 3; i++) {
    const value = low + (high - low) * i / 3, yy = y(value);
    grid += `<line x1="${left}" y1="${yy}" x2="${width-right}" y2="${yy}" stroke="var(--chart-grid)" stroke-dasharray="3 5"/><text x="${left-12}" y="${yy+4}" text-anchor="end">${escape(bytes(value))}</text>`;
  }
  const timeText = t => new Date(t * 1000).toLocaleTimeString('en-GB', {hour:'2-digit', minute:'2-digit'});
  $('chart').innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Available file contents over time"><defs><linearGradient id="chart-shade" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="var(--chart-line)" stop-opacity=".2"/><stop offset="100%" stop-color="var(--chart-line)" stop-opacity="0"/></linearGradient></defs>${grid}<path d="${area}" fill="url(#chart-shade)"/><path d="${line}" stroke="var(--chart-line)" stroke-width="2.5" fill="none" stroke-linejoin="round"/><circle cx="${x(last.at)}" cy="${y(last.available_bytes)}" r="4" fill="var(--chart-point)"/><text x="${left}" y="${height-8}">${timeText(first.at)}</text><text x="${width-right}" y="${height-8}" text-anchor="end">${timeText(last.at)}</text></svg>`;
  set('chart-range', `Last ${Math.max(1, Math.ceil((last.at - first.at) / 60))} min`);
  const gain = last.available_bytes - first.available_bytes;
  set('chart-gain', `${gain >= 0 ? '+' : '−'}${bytes(Math.abs(gain))} net available`);
}
function renderRecent(snapshot) {
  const recent = snapshot.recent.filter(r => !scope || r.path.startsWith(scope + '/')).slice(0, 5);
  const key = JSON.stringify([scope, recent]);
  if (key === lastRecentKey) return;
  lastRecentKey = key;
  if (!recent.length) {
    $('recent-files').innerHTML = '<p class="empty-copy">Listening for local content growth.<br>Matching OneDrive cache data is included.</p>'; return;
  }
  $('recent-files').innerHTML = recent.map(r => {
    const parts = r.path.split('/'), name = parts.pop();
    const label = r.kind === 'cache_discovered' ? 'Found in local cache' : r.kind === 'partial' ? 'More data arrived' : r.source === 'cache' ? 'Completed in cache' : 'Completed';
    return `<div class="recent-item"><span class="recent-icon" aria-hidden="true">${r.kind === 'partial' ? '◐' : '✓'}</span><div class="recent-copy"><div class="recent-name" title="${escape(name)}">${escape(name)}</div><div class="recent-path" title="${escape(parts.join('/'))}">${escape(label)} · ${escape(parts.join('/'))}</div></div><span class="recent-size">${bytes(r.bytes)}</span></div>`;
  }).join('');
}
function renderFolders(snapshot) {
  const filter = $('folder-search').value.trim().toLowerCase();
  const key = JSON.stringify([snapshot.scanned_at, folder, filter]);
  if (key === lastFoldersKey) return;
  lastFoldersKey = key;
  const groups = Object.values(snapshot.groups);
  const prefix = folder ? folder + '/' : '';
  const children = groups.filter(g => g.path && g.path.startsWith(prefix) &&
    !g.path.slice(prefix.length).includes('/') && (!filter || g.path.toLowerCase().includes(filter)))
    .sort((a, b) => b.remaining_bytes - a.remaining_bytes || a.path.localeCompare(b.path));
  const crumbs = [{ name: scope || 'All OneDrive', path: scope }];
  if (folder !== scope) {
    const suffix = folder.slice(scope ? scope.length + 1 : 0).split('/').filter(Boolean);
    let running = scope;
    for (const name of suffix) { running = running ? running + '/' + name : name; crumbs.push({name, path:running}); }
  }
  $('breadcrumbs').innerHTML = crumbs.map((crumb, index) => `${index ? '<span class="crumb-separator">/</span>' : ''}<button class="crumb ${index === crumbs.length - 1 ? 'current' : ''}" data-folder="${escape(crumb.path)}">${escape(crumb.name)}</button>`).join('');
  set('folder-caption', children.length ? 'Sorted by remaining download size. Select a folder to explore.' : 'No further folder breakdown at this depth.');
  $('folder-rows').innerHTML = children.length ? children.map(g => {
    const name = g.path.split('/').pop(), hasChildren = groups.some(c => c.path.startsWith(g.path + '/'));
    const progress = Math.max(0, Math.min(100, g.progress_percent));
    return `<tr><td><button class="folder-link" ${hasChildren ? `data-folder="${escape(g.path)}"` : 'disabled'} title="${escape(g.path)}"><span class="folder-icon" aria-hidden="true">▱</span><span class="folder-name">${escape(name)}</span></button></td><td><div class="row-progress"><span class="row-track"><span></span></span><span class="row-percentage">${progress.toFixed(1)}%</span></div></td><td>${bytes(g.available_bytes)} <span class="muted">/ ${bytes(g.total_bytes)}</span></td><td>${number(g.online_files)}</td><td>${etaLabel(g, true)}</td></tr>`;
  }).join('') : '<tr><td colspan="5" class="empty-cell">No matching folders.</td></tr>';
  // CSP disallows inline styling; set the visual values through the DOM instead.
  [...$('folder-rows').querySelectorAll('.row-track > span')].forEach((element, index) => {
    element.removeAttribute('style'); element.style.width = `${Math.max(0, Math.min(100, children[index].progress_percent))}%`;
  });
}
function renderMaterialisation(snapshot) {
  const m = snapshot.materialisation;
  if (!m) return;
  $('material-progress').value = m.progress_percent;
  set('material-total', `${m.progress_percent.toFixed(2)}% directly available · ${bytes(m.visible_bytes)} / ${bytes(m.total_bytes)} · ${bytes(m.cache_only_bytes)} cache-only across OneDrive`);
  set('material-status', m.baseline ? 'BASELINE CAPTURED' : m.folders.length ? 'RESIDENCY CHANGES DETECTED' : 'WATCHING ALL FOLDERS');
  set('material-summary', `${number(m.files)} files materialised · ${bytes(m.bytes)} became directly available · ${number(m.folders.length)} folders active in the last 2 min${m.partial_allocation_bytes ? ` · ${bytes(m.partial_allocation_bytes)} allocation growth in unfinished files` : ''}${m.incomplete ? ' · partial scan; unreadable folders will be retried' : ''}`);
  $('material-folders').innerHTML = m.folders.length ? m.folders.slice(0, 40).map(row => `<tr><td class="material-path" title="${escape(row.path)}">${escape(row.path || 'OneDrive root')}</td><td>${bytes(row.bytes)}${row.partial_allocation_bytes ? `<br><span class="muted">+${bytes(row.partial_allocation_bytes)} unfinished allocation</span>` : ''}</td><td>${number(row.files)}</td><td>${row.progress_percent.toFixed(1)}%</td><td>${since(row.last_change_at)}</td></tr>`).join('') : '<tr><td colspan="5" class="empty-cell">Watching for source residency changes. Cached files already present are the baseline.</td></tr>';
  $('material-files').innerHTML = m.recent.slice(0, 20).map(item => `<span class="staging-item material-item" title="${escape(item.path)}">${escape(item.path)} <strong>${bytes(item.bytes)}</strong> · ${item.kind === 'materialised' ? item.from_cache ? 'materialised · previously cached' : 'became directly available' : 'unfinished allocation growth'}</span>`).join('');
}
function render() {
  if (!data) return;
  set('root-path', data.root);
  const focusButton = $('focus-scope');
  if (focusButton) {
    focusButton.hidden = !data.focus;
    focusButton.dataset.scope = data.focus || '';
    focusButton.textContent = data.focus || 'Configured folder';
  }
  if (data.staging && $('staging-bytes')) {
    set('staging-bytes', bytes(data.staging.bytes));
    set('staging-rate', data.staging.rate_bytes_per_second > 0 ? `${bytes(data.staging.rate_bytes_per_second)}/s arriving` : 'Watching for growth…');
    set('staging-files', `${number(data.staging.files)} temporary download files · sampled every 2s`);
    $('staging-items').innerHTML = data.staging.items.map(item => `<span class="staging-item">Transfer ${escape(item.id)}… <strong>${bytes(item.bytes)}</strong></span>`).join('');
  }
  if (data.copying) {
    const c = data.copying;
    set('copy-status', c.status);
    if (c.readiness) {
      const r = c.readiness;
      $('source-progress').value = r.progress_percent;
      set('source-volume', `${r.progress_percent.toFixed(2)}% materialised · ${bytes(r.visible_bytes)} / ${bytes(r.total_bytes)} · ${bytes(r.cache_only_bytes)} still cache-only · ${number(r.visible_files)} / ${number(r.total_files)} files materialised`);
      set('source-observed', `${r.sampled_at ? `Source checked ${since(r.sampled_at)}` : 'Reading source metadata'} · ${r.last_growth_at ? `last materialisation growth ${since(r.last_growth_at)}` : 'no materialisation growth observed this session'}`);
    }
    const f = c.finder || {};
    set('finder-copy', f.resumable ? `Finder marks this as an incomplete, resumable copy${f.checkpoint_changed_at ? ` · checkpoint changed ${since(f.checkpoint_changed_at)}` : ' · no checkpoint change observed'}. This marker does not prove the operation is running.` : 'No resumable-copy marker detected. Finder’s native progress percentage is not available.');
    set('copy-percent', Number.isFinite(c.progress_percent) ? `${c.progress_percent.toFixed(2)}%` : '—');
    $('copy-progress').value = c.progress_percent || 0;
    set('copy-volume', `${bytes(c.present_bytes)} / ${bytes(c.total_bytes)} estimated present`);
    set('copy-rate', c.rate_bytes_per_second > 0 ? `${bytes(c.rate_bytes_per_second)}/s` : 'No measured growth');
    set('copy-eta', Number.isFinite(c.eta_seconds) ? `~${duration(c.eta_seconds)} remaining` : 'ETA awaits destination growth');
    set('copy-files', `${number(c.full_size_files)} / ${number(c.total_files)} files at expected size · ${number(c.directories)} destination folders · ${number(c.destination_files)} files found${c.errors ? ` · ${number(c.errors)} metadata errors` : ''}`);
    set('copy-observed', `${c.sampled_at ? `Destination checked ${since(c.sampled_at)}` : 'Waiting for source scan'} · ${c.last_growth_at ? `last byte growth ${since(c.last_growth_at)}` : 'no byte growth observed yet'}`);
    set('copy-path', c.destination || '');
    $('copy-observed').title = (c.recent || []).map(item => item.path).join('\n');
  }
  const snapshot = data.snapshot;
  $('scan-button').disabled = data.scanning || (fileMode && !demoMode);
  $('scan-button').hidden = fileMode && !demoMode;
  set('scan-status', data.scanning ? `Scanning${data.scanning_files ? ' · ' + number(data.scanning_files) + ' files' : '…'}` : snapshot ? `Scanned ${since(snapshot.scanned_at)} · ${snapshot.scan_seconds.toFixed(1)}s scan` : 'Waiting for first scan');
  if (!snapshot) {
    if (data.last_error) { $('error-banner').hidden = false; set('error-banner', `Scan failed: ${data.last_error}`); }
    return;
  }
  renderMaterialisation(snapshot);
  const group = snapshot.groups[scope] || snapshot.groups[''];
  const total = snapshot.groups[''];
  const incomplete = Boolean(group.incomplete || group.eta_reason === 'incomplete_scan');
  set('eta-label', incomplete ? 'ESTIMATED TIME · SCANNED CONTENT' : 'ESTIMATED TIME REMAINING');
  document.querySelector('.progress-caption').textContent = incomplete ? 'of scanned content locally present' : 'locally present · includes cache';
  if ($('cache-summary')) set('cache-summary', group.cache_bytes ? `${bytes(group.cache_bytes)} included from OneDrive’s local cache · matching files counted once` : 'Reading both the visible folder and OneDrive’s local cache');
  set('scope-name', scope || 'All OneDrive');
  set('percent', group.progress_percent.toFixed(1));
  $('progress-fill').style.width = `${Math.min(100, Math.max(0, group.progress_percent))}%`;
  set('available-bytes', bytes(group.available_bytes)); set('total-bytes', bytes(group.total_bytes));
  set('file-progress', `${number(group.available_files)} / ${number(group.files)} files available`);
  set('remaining-bytes', `${incomplete ? '≥ ' : ''}${bytes(group.remaining_bytes)}`); set('remaining-files', `${number(group.online_files)} files not fully local${incomplete ? ' counted' : ''}`);
  set('available-files', number(group.available_files)); set('total-files', `of ${number(group.files)} files in this scope`);
  set('speed', group.rate_bytes_per_second > 0 ? `${bytes(group.rate_bytes_per_second)}/s` : 'Measuring…');
  const stale = Date.now() / 1000 - snapshot.scanned_at > Math.max(90, data.interval_seconds * 4 + snapshot.scan_seconds);
  set('eta', stale ? 'Scan delayed' : etaLabel(group));
  if (stale) set('finish-time', 'The last scan is too old to estimate completion.');
  else if (group.eta_reason === 'incomplete_scan') set('finish-time', 'Some folder metadata is delayed. The next scan will retry.');
  else if (group.eta_reason === 'complete') set('finish-time', snapshot.error_count ? 'Visible files are local; some folders could not be read.' : 'All scanned files in this scope are locally available.');
  else if (group.eta_reason === 'observed') set('finish-time', `Around ${new Date((snapshot.scanned_at + group.eta_seconds) * 1000).toLocaleString('en-GB', {weekday:'short',hour:'2-digit',minute:'2-digit'})} · recent ${Math.ceil(group.observation_seconds/60)} min average`);
  else if (group.eta_reason === 'no_recent_progress') set('finish-time', 'No recent local-content growth. OneDrive may still be receiving a file into staging.');
  else set('finish-time', 'Waiting for enough observed completions to estimate.');
  const activity = $('activity-status');
  const active = group.eta_reason === 'observed';
  activity.textContent = stale ? 'SCAN DELAYED' : incomplete ? 'PARTIAL SCAN' : group.eta_reason === 'complete' ? 'AVAILABLE' : active ? 'MAKING PROGRESS' : group.eta_reason === 'learning' ? 'OBSERVING' : 'NO RECENT GROWTH';
  activity.classList.toggle('idle', !active && group.eta_reason !== 'complete');
  const completions = scope ? snapshot.recent.filter(r => r.path.startsWith(scope + '/') && r.at === snapshot.scanned_at && r.kind === 'completed').length : snapshot.changes.completed_files;
  set('new-completions', completions ? `${number(completions)} completed since the previous scan` : group.cache_files ? `${number(group.cache_files)} matching files have local cache data` : 'No new completions in the last scan');
  set('disk-free', bytes(snapshot.disk.free)); set('disk-total', `${bytes(snapshot.disk.total)} total · ${bytes(snapshot.disk.used)} used`);
  $('disk-used-fill').style.width = `${snapshot.disk.used / snapshot.disk.total * 100}%`;
  const room = snapshot.disk.free - total.remaining_bytes;
  set('disk-fit', room >= 0 ? `${bytes(room)} estimated headroom${total.incomplete ? ' · excludes busy folders' : ' after remaining files'}` : `${bytes(-room)} more space needed for remaining files`);
  $('disk-fit').classList.toggle('tight', room < 0);
  const messages = [];
  if (data.last_error) messages.push(`Latest scan failed: ${data.last_error}. Showing the last successful scan.`);
  if (snapshot.error_count) messages.push(`${number(snapshot.error_count)} entries are slow or unreadable. Totals and time estimates cover scanned content; busy folders are retried automatically.`);
  if (snapshot.changes.removed || snapshot.changes.added || snapshot.changes.changed || snapshot.changes.evicted) {
    const bits = [['removed','removed'],['added','added'],['changed','changed'],['evicted','returned online-only']].filter(([key]) => snapshot.changes[key]).map(([key,label]) => `${number(snapshot.changes[key])} ${label}`);
    messages.push(`File set changed: ${bits.join(', ')}. These changes are excluded from the download-rate estimate.`);
  }
  $('error-banner').hidden = !messages.length; set('error-banner', messages.join(' '));
  $('error-banner').title = snapshot.errors.map(error => `${error.path}: ${error.error}`).join('\n');
  set('last-scan', `UI refresh 2s · metadata scans every ${data.interval_seconds}s + scan time · last ${new Date(snapshot.scanned_at * 1000).toLocaleTimeString('en-GB')}`);
  renderChart(snapshot); renderRecent(snapshot); renderFolders(snapshot);
}
async function poll() {
  if (fetching) return;
  fetching = true;
  try {
    if (demoMode) {
      data = window.OneDrivePalDemo.monitor();
    } else if (fileMode) {
      data = await new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = `live-state-v3.js?t=${Date.now()}`;
        script.onload = () => { script.remove(); window.OneDriveMonitorState ? resolve(window.OneDriveMonitorState) : reject(new Error('No state')); };
        script.onerror = () => { script.remove(); reject(new Error('Start the monitor process')); };
        document.head.appendChild(script);
      });
      const age = Date.now() / 1000 - data.now;
      if (age > Math.max(90, data.interval_seconds * 4 + (data.snapshot?.scan_seconds || 0))) throw new Error('Monitor stopped');
    } else {
      const response = await fetch('/api/state', {cache:'no-store'});
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      data = await response.json();
    }
    failed = false;
    $('connection-dot').classList.add('connected'); set('connection', demoMode ? 'Synthetic demo' : 'Local monitor live'); render();
  } catch (_) {
    failed = true; $('connection-dot').classList.remove('connected'); set('connection', 'Reconnecting…');
    $('error-banner').hidden = false; set('error-banner', fileMode ? 'The live snapshot is missing or out of date. Keep the monitor process running, or reopen Start Monitor.command.' : 'The local server is not responding. Keep the monitor process running, or reopen Start Monitor.command.');
    set('eta', 'Disconnected'); set('speed', '—');
  } finally { fetching = false; }
}
document.querySelectorAll('[data-scope]').forEach(button => button.addEventListener('click', () => {
  scope = button.dataset.scope; folder = scope; lastRecentKey = '';
  document.querySelectorAll('[data-scope]').forEach(other => other.setAttribute('aria-pressed', String(other === button)));
  $('folder-search').value = ''; render();
}));
document.querySelector('.folder-panel').addEventListener('click', event => {
  const button = event.target.closest('[data-folder]');
  if (button) { folder = button.dataset.folder; $('folder-search').value = ''; if (data?.snapshot) renderFolders(data.snapshot); }
});
$('folder-search').addEventListener('input', () => { if (data?.snapshot) renderFolders(data.snapshot); });
$('scan-button').addEventListener('click', async () => {
  if (demoMode) { await poll(); return; }
  $('scan-button').disabled = true;
  try { await fetch('/api/scan', {method:'POST'}); } finally { setTimeout(poll, 200); }
});
setInterval(() => { set('clock', new Date().toLocaleTimeString('en-GB')); }, 1000);
if (demoMode) {
  document.querySelector('.local-tag').textContent = 'SYNTHETIC DEMO';
  const note = document.createElement('p');
  note.className = 'demo-note';
  note.textContent = 'A little golden hour by the ocean. All folders, files and figures below are synthetic; no account or filesystem is accessed.';
  document.querySelector('.topbar').after(note);
  $('scan-button').firstChild.textContent = 'Refresh demo ';
}
setInterval(poll, 2000); poll();

function renderManagedCopy(c) {
  if (!c) return;
  if ($('managed-title')) set('managed-title', `${c.source.split('/').filter(Boolean).at(-1)} copy job`);
  const age = Date.now()/1000-c.updated_at;
  const stale = c.status === 'running' && age > 10;
  set('managed-status', stale ? 'UPDATER NOT RESPONDING' : c.status.replaceAll('_',' ').toUpperCase());
  set('managed-phase', `${c.phase} · heartbeat ${since(c.updated_at)}${c.seconds_without_progress > 10 && c.status === 'running' ? ` · no file progress for ${Math.round(c.seconds_without_progress)}s` : ''}`);
  const totals = managedCopyTotals(c);
  $('managed-progress').value = totals.presentPercent;
  $('managed-verified-progress').value = totals.verifiedPercent;
  set('managed-percent', `${totals.presentPercent.toFixed(2)}%`);
  set('managed-present', `${bytes(totals.present)} / ${bytes(totals.total)} data present estimate · ${bytes(totals.pending)} awaiting final verification/commit`);
  $('managed-workers').innerHTML = (c.active_files || []).map(file => `<span class="staging-item material-item">${escape(file.current_path)}<br>${escape(file.phase)} · ${bytes(file.current_bytes)} / ${bytes(file.current_total_bytes)}</span>`).join('');
  set('managed-total', `${bytes(c.completed_bytes)} / ${bytes(c.total_bytes)} verified · ${number(c.completed_files)} / ${number(c.total_files)} regular files · ${number(c.failures)} issues`);
  set('managed-file', c.current_path || '');
  $('managed-file-progress').value = c.current_total_bytes ? 100*c.current_bytes/c.current_total_bytes : 0;
  set('managed-current', c.current_path ? `${bytes(c.current_bytes)} / ${bytes(c.current_total_bytes)} through this phase` : '');
  set('managed-details', `${bytes(c.copied_bytes)} disk writes this run (includes commit copies) · ${bytes(c.write_rate_bytes_per_second)}/s session write average · ${number(c.skipped)} excluded metadata/alias files · log: ${c.log}`);
}
let managedPolling = false;
async function pollManagedCopy() {
  if (demoMode) { renderManagedCopy(window.OneDrivePalDemo.copy()); return; }
  if (managedPolling) return;
  managedPolling = true;
  const script = document.createElement('script');
  script.src = `copier-state.js?t=${Date.now()}`;
  script.onload = () => {script.remove(); managedPolling=false; renderManagedCopy(window.ManagedCopyState);};
  script.onerror = () => {script.remove(); managedPolling=false;};
  document.head.appendChild(script);
}
setInterval(pollManagedCopy, 2000); pollManagedCopy();
