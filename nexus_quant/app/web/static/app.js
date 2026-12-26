const $ = (id) => document.getElementById(id);
const scanButton = $('scan-button');
const scanMessage = $('scan-message');
const engineStatus = $('engine-status');
const statusDetail = $('status-detail');
const progressBar = $('progress-bar');
const money = (value) => Number(value || 0).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:2});
const price = (value) => value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString('en-US', {maximumFractionDigits: 6});
function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
}
function renderReport(report) {
  $('candidate-count').textContent = report.candidates ?? 0;
  engineStatus.textContent = report.status;
  engineStatus.style.color = report.status === 'SCAN_COMPLETE' ? 'var(--green)' : 'var(--gold)';
  statusDetail.textContent = `${report.exchange || 'No exchange'} · ${report.symbols_scanned}/${report.symbols_requested} evaluated · ${report.duration_ms ?? 0}ms`;
  const errors = (report.errors || []).slice(0, 3).join(' · ');
  scanMessage.textContent = `${report.status}: ${report.candidates} research candidates; ${report.symbols_scanned}/${report.symbols_requested} markets evaluated. ${errors}`;
  const rows = report.decisions || [];
  $('decision-rows').innerHTML = rows.length ? rows.map(item => `
    <tr><td>${escapeHtml(item.symbol)}</td><td class="decision">${escapeHtml(item.decision)}</td>
    <td class="${item.side === 'LONG' ? 'side-long' : item.side === 'SHORT' ? 'side-short' : ''}">${escapeHtml(item.side || '—')}</td>
    <td class="score">${item.score ?? 0}/100</td><td>${price(item.last_price)}</td>
    <td>${item.rsi_30m == null ? '—' : Number(item.rsi_30m).toFixed(1)}</td><td>${escapeHtml(item.reason)}</td>
    <td>${item.decision === 'CANDIDATE_ONLY' ? `<button class="paper-open" data-symbol="${escapeHtml(item.symbol)}">Open paper</button>` : '—'}</td></tr>`).join('') : '<tr><td colspan="8" class="empty">No valid decisions returned. System stayed in WAIT / fail-closed mode.</td></tr>';
  document.querySelectorAll('.paper-open').forEach(button => button.addEventListener('click', () => openPaper(button.dataset.symbol, button)));
  loadPaper();
}
function cookieValue(name) {
  const prefix = name + '=';
  const item = document.cookie.split(';').map(x => x.trim()).find(x => x.startsWith(prefix));
  return item ? decodeURIComponent(item.slice(prefix.length)) : '';
}
async function jsonRequest(url, options = {}) {
  const method = String(options.method || 'GET').toUpperCase();
  const headers = {...(options.headers || {})};
  if (!['GET','HEAD','OPTIONS'].includes(method)) {
    const csrf = cookieValue('nexus_csrf');
    if (csrf) headers['X-CSRF-Token'] = csrf;
  }
  const response = await fetch(url, {...options, method, headers, credentials:'same-origin'});
  const data = await response.json();
  if (response.status === 401) { window.location.assign('/'); throw new Error('Session expired; please sign in again.'); }
  if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
  return data;
}
async function loadPaper() {
  try {
    const data = await jsonRequest('/api/paper/account');
    $('paper-equity').textContent = `$${money(data.equity)}`;
    $('paper-realized').textContent = `$${money(data.realized_pnl)}`;
    $('paper-unrealized').textContent = `$${money(data.unrealized_pnl)}`;
    $('paper-open-count').textContent = data.open_positions;
    const positions = (await jsonRequest('/api/paper/positions')).positions;
    $('paper-position-rows').innerHTML = positions.length ? positions.map(p => {
      const upnl = (p.side === 'LONG' ? 1 : -1) * (p.mark_price - p.entry_price) * p.quantity;
      return `<tr><td>${escapeHtml(p.symbol)}</td><td>${escapeHtml(p.exchange_name)}</td><td>${escapeHtml(p.side)}</td><td>${Number(p.quantity).toFixed(6)}</td><td>${price(p.entry_price)}</td><td>${price(p.mark_price)}</td><td>${money(upnl)}</td><td>${money(Math.abs(p.entry_price-p.stop_price)*p.quantity)}</td><td><button class="paper-close" data-id="${escapeHtml(p.position_id)}">Close</button></td></tr>`;
    }).join('') : '<tr><td colspan="9" class="empty">No open paper positions.</td></tr>';
    document.querySelectorAll('.paper-close').forEach(button => button.addEventListener('click', () => closePaper(button.dataset.id, button)));
  } catch (error) { $('paper-position-rows').innerHTML = `<tr><td colspan="9" class="empty">Paper account unavailable: ${escapeHtml(error.message)}</td></tr>`; }
}
async function openPaper(symbol, button) {
  if (!confirm(`Open a PAPER ${symbol} position using the latest candidate and fresh exchange bid/ask? No real order will be placed.`)) return;
  button.disabled = true;
  try { await jsonRequest('/api/paper/positions/open', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({symbol})}); await loadPaper(); }
  catch (error) { alert(`Paper position rejected: ${error.message}`); }
  finally { button.disabled = false; }
}
async function closePaper(id, button) {
  if (!confirm('Close this simulated paper position at the current public bid/ask?')) return;
  button.disabled = true;
  try { await jsonRequest(`/api/paper/positions/${encodeURIComponent(id)}/close`, {method:'POST'}); await loadPaper(); }
  catch (error) { alert(`Paper close failed: ${error.message}`); }
  finally { button.disabled = false; }
}
async function loadState() {
  try {
    const data = await jsonRequest('/api/state');
    if (data.latest_scan) renderReport(data.latest_scan);
    else if (data.paper_account) loadPaper();
  } catch (_) { scanMessage.textContent = 'Dashboard state unavailable. Backend health check required.'; }
}
scanButton.addEventListener('click', async () => {
  scanButton.disabled = true;
  scanButton.textContent = 'Scanning public exchanges…';
  engineStatus.textContent = 'SCANNING';
  progressBar.style.width = '65%';
  scanMessage.textContent = 'Trying configured exchange priority. Decisions use confirmed candles from one exchange only; no orders are submitted.';
  try {
    const data = await jsonRequest('/api/scan', {method:'POST'});
    renderReport(data);
    progressBar.style.width = '100%';
  } catch (error) {
    engineStatus.textContent = 'ERROR / WAIT';
    statusDetail.textContent = 'No decision issued';
    scanMessage.textContent = `Scan failed closed: ${error.message}`;
    progressBar.style.width = '0%';
  } finally {
    scanButton.disabled = false;
    scanButton.innerHTML = 'Run market scan <span>↗</span>';
  }
});
$('paper-refresh').addEventListener('click', async () => {
  const button = $('paper-refresh'); button.disabled = true;
  try { await jsonRequest('/api/paper/mark', {method:'POST'}); await loadPaper(); }
  catch (error) { alert(`Paper mark refresh failed: ${error.message}`); }
  finally { button.disabled = false; }
});
loadState();

const logoutButton = document.getElementById('logout-button');
logoutButton?.addEventListener('click', async () => {
  try { await jsonRequest('/auth/logout', {method:'POST'}); window.location.replace('/'); }
  catch (error) { alert(error.message); }
});
