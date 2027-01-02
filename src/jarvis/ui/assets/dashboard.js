const API = '/api/v1';
let token = localStorage.getItem('jarvis_token');
if (!token) { window.location.replace('/login'); }

async function json(path, { method = 'GET', body } = {}) {
  const opts = { method, headers: { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' } };
  if (body) opts.body = JSON.stringify(body);
  const res = await fetch(API + path, opts);
  if (res.status === 401) { localStorage.removeItem('jarvis_token'); window.location.replace('/login'); throw new Error('Sign in required'); }
  if (!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}

async function getSettings() {
  const res = await fetch('/settings');
  if (!res.ok) throw new Error('HTTP ' + res.status);
  return res.json();
}

function showToast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 2500);
}

function badge(state) {
  const map = { queued: 'badge-queued', running: 'badge-running', completed: 'badge-completed', failed: 'badge-failed', blocked: 'badge-running', pending: 'badge-pending', granted: 'badge-granted', denied: 'badge-denied' };
  const cls = map[state] || 'badge-queued';
  return `<span class="badge ${cls}">${escapeHtml(String(state))}</span>`;
}
function escapeHtml(s) { return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

async function loadHealth() {
  try {
    const res = await fetch('/health');
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    document.getElementById('healthDot').className = 'dot up';
    document.getElementById('healthLabel').textContent = 'API alive';
    document.getElementById('healthDetail').textContent = JSON.stringify(data);
  } catch (e) {
    document.getElementById('healthDot').className = 'dot down';
    document.getElementById('healthLabel').textContent = 'API unreachable';
    document.getElementById('healthDetail').textContent = e.message;
  }
}

async function loadModels() {
  const panel = document.getElementById('modelPanel');
  try {
    const [models, providers, routes] = await Promise.all([
      json('/models'), json('/models/providers'), json('/models/routes'),
    ]);
    let html = '<table><thead><tr><th>Model</th><th>Provider</th><th>Streaming</th><th>Tools</th><th>Vision</th><th>Context</th></tr></thead><tbody>';
    for (const m of models) {
      html += `<tr><td class="mono">${escapeHtml(m.name)}</td><td>${escapeHtml(m.provider || '—')}</td><td>${m.capability.streaming ? 'yes' : 'no'}</td><td>${m.capability.tool_calling ? 'yes' : 'no'}</td><td>${m.capability.vision ? 'yes' : 'no'}</td><td class="mono">${m.capability.max_context_tokens}</td></tr>`;
    }
    html += '</tbody></table>';
    html += '<div class="row spaced"><span class="pill"><span class="dot up"></span><span>' + providers.length + ' providers</span></span>';
    html += '<span class="pill"><span class="dot up"></span><span>' + routes.length + ' routes</span></span></div>';
    panel.innerHTML = html;
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

async function loadTasks() {
  const panel = document.getElementById('taskPanel');
  try {
    const tasks = await json('/tasks?limit=10');
    if (!tasks.length) { panel.innerHTML = '<div class="empty">No tasks.</div>'; return; }
    let html = '<table><thead><tr><th>ID</th><th>Type</th><th>State</th><th>Retry</th><th>Actions</th></tr></thead><tbody>';
    for (const t of tasks) {
      const short = t.id.length > 8 ? t.id.slice(0, 8) + '…' : t.id;
      html += `<tr><td class="mono">${escapeHtml(short)}</td><td>${escapeHtml(t.task_type)}</td><td>${badge(t.state)}</td><td class="mono">${t.retry_count}</td><td class="actions"><button class="btn secondary" data-action="task-details" data-id="${escapeHtml(t.id)}">Details</button></td></tr>`;
    }
    html += '</tbody></table>';
    panel.innerHTML = html;
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

async function loadAgents() {
  const panel = document.getElementById('agentPanel');
  try {
    const agents = await json('/agents?limit=10');
    if (!agents.length) { panel.innerHTML = '<div class="empty">No agents.</div>'; return; }
    let html = '<table><thead><tr><th>Name</th><th>Version</th><th>Active</th><th>Max runtime</th></tr></thead><tbody>';
    for (const a of agents) {
      html += `<tr><td>${escapeHtml(a.name)}</td><td class="mono">${escapeHtml(a.version)}</td><td>${a.is_active ? '<span class="badge badge-running">active</span>' : '<span class="badge badge-denied">inactive</span>'}</td><td class="mono">${a.max_runtime_seconds}s</td></tr>`;
    }
    html += '</tbody></table>';
    panel.innerHTML = html;
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

async function loadApprovals() {
  const panel = document.getElementById('approvalPanel');
  try {
    const approvals = await json('/approvals?limit=10');
    if (!approvals.length) { panel.innerHTML = '<div class="empty">No pending approvals.</div>'; return; }
    let html = '<table><thead><tr><th>Task</th><th>State</th><th>Expires</th><th>Actions</th></tr></thead><tbody>';
    for (const a of approvals) {
      const short = (a.task_id || '').length > 8 ? (a.task_id || '').slice(0, 8) + '…' : (a.task_id || '—');
      html += `<tr><td class="mono">${escapeHtml(short)}</td><td>${badge(a.state)}</td><td class="mono">${escapeHtml(a.expires_at || '—')}</td><td class="actions">`;
      if (a.state === 'pending') {
        html += `<button class="btn" data-action="approval-grant" data-id="${escapeHtml(a.id)}">Approve</button> <button class="btn danger" data-action="approval-deny" data-id="${escapeHtml(a.id)}">Deny</button>`;
      }
      html += '</td></tr>';
    }
    html += '</tbody></table>';
    panel.innerHTML = html;
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

async function loadMemory() {
  const panel = document.getElementById('memoryPanel');
  try {
    const items = await json('/memory?limit=10');
    if (!items.length) { panel.innerHTML = '<div class="empty">No memory items.</div>'; return; }
    let html = '<table><thead><tr><th>Type</th><th>Content</th><th>Source</th><th>Confidence</th></tr></thead><tbody>';
    for (const m of items) {
      const content = (m.content || '').slice(0, 60);
      html += `<tr><td class="mono">${escapeHtml(m.memory_type)}</td><td>${escapeHtml(content)}</td><td class="mono">${escapeHtml(m.source || '—')}</td><td class="mono">${m.confidence ?? '—'}</td></tr>`;
    }
    html += '</tbody></table>';
    panel.innerHTML = html;
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

async function loadConversations() {
  const panel = document.getElementById('conversationPanel');
  try {
    const items = await json('/conversations?limit=10');
    if (!items.length) { panel.innerHTML = '<div class="empty">No conversations.</div>'; return; }
    let html = '<table><thead><tr><th>ID</th><th>Title</th><th>Archived</th></tr></thead><tbody>';
    for (const c of items) {
      const short = c.id.length > 8 ? c.id.slice(0, 8) + '…' : c.id;
      html += `<tr><td class="mono">${escapeHtml(short)}</td><td>${escapeHtml(c.title || '—')}</td><td>${c.is_archived ? 'yes' : 'no'}</td></tr>`;
    }
    html += '</tbody></table>';
    panel.innerHTML = html;
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

async function loadAudit() {
  const panel = document.getElementById('auditPanel');
  try {
    const items = await json('/audit/events?limit=10');
    if (!items.length) { panel.innerHTML = '<div class="empty">No audit events.</div>'; return; }
    let html = '<table><thead><tr><th>ID</th><th>Event</th><th>Category</th><th>Outcome</th></tr></thead><tbody>';
    for (const e of items) {
      const short = e.id.length > 8 ? e.id.slice(0, 8) + '…' : e.id;
      html += `<tr><td class="mono">${escapeHtml(short)}</td><td>${escapeHtml(e.event_type)}</td><td>${escapeHtml(e.event_category)}</td><td>${escapeHtml(e.outcome)}</td></tr>`;
    }
    html += '</tbody></table>';
    panel.innerHTML = html;
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

async function loadVoiceStatus() {
  const dot = document.getElementById('voiceDot');
  const label = document.getElementById('voiceLabel');
  try {
    const s = await getSettings();
    const enabled = s.voice_enabled ?? false;
    dot.className = 'dot ' + (enabled ? 'up' : 'down');
    label.textContent = enabled ? 'Enabled' : 'Disabled';
  } catch (e) {
    dot.className = 'dot down';
    label.textContent = 'Unavailable';
  }
}

async function loadVisionStatus() {
  const dot = document.getElementById('visionDot');
  const label = document.getElementById('visionLabel');
  try {
    const s = await getSettings();
    const enabled = s.vision_enabled ?? false;
    dot.className = 'dot ' + (enabled ? 'up' : 'down');
    label.textContent = enabled ? 'Enabled' : 'Disabled';
  } catch (e) {
    dot.className = 'dot down';
    label.textContent = 'Unavailable';
  }
}

async function loadSmartEnvStatus() {
  const panel = document.getElementById('smartEnvPanel');
  try {
    const settings = await getSettings();
    if (!settings.smart_environment_enabled) {
      panel.innerHTML = '<div class="empty">Smart environment disabled.</div>';
      return;
    }
    const devices = await json('/smart-environment/devices');
    if (!devices || !devices.devices || devices.devices.length === 0) {
      panel.innerHTML = '<div class="empty">No smart environment devices.</div>';
      return;
    }
    let html = '<table><thead><tr><th>ID</th><th>State</th></tr></thead><tbody>';
    for (const d of devices.devices) {
      html += `<tr><td class="mono">${escapeHtml(d.id || '—')}</td><td class="mono">${escapeHtml(JSON.stringify(d.state || {}))}</td></tr>`;
    }
    html += '</tbody></table>';
    panel.innerHTML = html;
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

function readBase64(file, limit) {
  if (!file.size || file.size > limit) throw new Error('File is empty or too large');
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result);
      resolve(result.slice(result.indexOf(',') + 1));
    };
    reader.onerror = () => reject(new Error('Unable to read file'));
    reader.readAsDataURL(file);
  });
}

async function voiceSTT() {
  const fileInput = document.getElementById('sttFile');
  if (!fileInput.files || fileInput.files.length === 0) {
    showToast('Please select an audio file');
    return;
  }
  const file = fileInput.files[0];
  const resultDiv = document.getElementById('voiceResult');
  resultDiv.textContent = 'Transcribing…';
  try {
    const audio_b64 = await readBase64(file, 25 * 1024 * 1024);
    const res = await fetch('/api/v1/voice/speech-to-text', {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ audio_b64 }),
    });
    if (res.status === 401) { localStorage.removeItem('jarvis_token'); window.location.replace('/login'); return; }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'STT failed');
    resultDiv.textContent = data.text || '(no text)';
  } catch (e) {
    resultDiv.textContent = 'Error: ' + e.message;
  }
}

async function voiceTTS() {
  const textInput = document.getElementById('ttsText');
  if (!textInput.value.trim()) {
    showToast('Please enter text');
    return;
  }
  const resultDiv = document.getElementById('voiceResult');
  resultDiv.textContent = 'Synthesizing…';
  try {
    const res = await fetch('/api/v1/voice/text-to-speech', {
      method: 'POST',
      headers: {
        'Authorization': 'Bearer ' + token,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ text: textInput.value }),
    });
    if (res.status === 401) { localStorage.removeItem('jarvis_token'); window.location.replace('/login'); return; }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'TTS failed');
    if (data.audio_b64) {
      const type = data.content_type || 'audio/mpeg';
      if (!['audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/ogg'].includes(type)) throw new Error('Unsupported audio format');
      const bytes = Uint8Array.from(atob(data.audio_b64), c => c.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], { type }));
      const audio = new Audio(url);
      const release = () => URL.revokeObjectURL(url);
      audio.addEventListener('ended', release, { once: true });
      audio.addEventListener('error', release, { once: true });
      audio.play().catch(() => { release(); showToast('Audio playback blocked by browser'); });
      resultDiv.textContent = 'Playing audio…';
    } else {
      resultDiv.textContent = '(no audio returned)';
    }
  } catch (e) {
    resultDiv.textContent = 'Error: ' + e.message;
  }
}

async function visionDescribe() {
  const fileInput = document.getElementById('visionFile');
  if (!fileInput.files || fileInput.files.length === 0) {
    showToast('Please select an image file');
    return;
  }
  const file = fileInput.files[0];
  const resultDiv = document.getElementById('visionResult');
  resultDiv.textContent = 'Describing…';
  try {
    const image_b64 = await readBase64(file, 10 * 1024 * 1024);
    const res = await fetch('/api/v1/vision/describe', {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ image_b64 }),
    });
    if (res.status === 401) { localStorage.removeItem('jarvis_token'); window.location.replace('/login'); return; }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Describe failed');
    resultDiv.textContent = data.description || '(no description)';
  } catch (e) {
    resultDiv.textContent = 'Error: ' + e.message;
  }
}

async function visionAnalyze() {
  const fileInput = document.getElementById('visionFile');
  const qInput = document.getElementById('visionQuestions');
  if (!fileInput.files || fileInput.files.length === 0) {
    showToast('Please select an image file');
    return;
  }
  const file = fileInput.files[0];
  const resultDiv = document.getElementById('visionResult');
  resultDiv.textContent = 'Analyzing…';
  try {
    const image_b64 = await readBase64(file, 10 * 1024 * 1024);
    const questions = qInput.value.split(',').map(q => q.trim()).filter(q => q);
    if (!questions.length || questions.length > 10) throw new Error('Enter 1 to 10 questions');
    const res = await fetch('/api/v1/vision/analyze', {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json' },
      body: JSON.stringify({ image_b64, questions }),
    });
    if (res.status === 401) { localStorage.removeItem('jarvis_token'); window.location.replace('/login'); return; }
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || 'Analyze failed');
    const answers = data.answers || {};
    const lines = Object.entries(answers).map(([q, a]) => `Q: ${q}\nA: ${a}`).join('\n');
    resultDiv.textContent = lines || '(no answers)';
  } catch (e) {
    resultDiv.textContent = 'Error: ' + e.message;
  }
}

async function loadSettings() {
  const panel = document.getElementById('settingsPanel');
  try {
    const s = await getSettings();
    const rows = Object.entries(s).map(([k, v]) => `<tr><td class="mono">${escapeHtml(k)}</td><td class="mono">${escapeHtml(String(v))}</td></tr>`).join('');
    panel.innerHTML = '<table><thead><tr><th>Key</th><th>Value</th></tr></thead><tbody>' + rows + '</tbody></table>';
  } catch (e) { panel.innerHTML = '<div class="error">Failed: ' + escapeHtml(e.message) + '</div>'; }
}

async function openTask(taskId) {
  const task = await json('/tasks/' + encodeURIComponent(taskId));
  showToast('Task ' + escapeHtml(taskId) + ': ' + escapeHtml(task.state));
}

async function decideApproval(approvalId, decision) {
  await json('/approvals/' + encodeURIComponent(approvalId) + '/' + decision, { method: 'POST' });
  showToast('Approval ' + decision);
  loadApprovals();
}

async function init() {
  try {
    const me = await json('/auth/me');
    document.getElementById('userName').textContent = me.username || me.id;
  } catch (e) { document.getElementById('userName').textContent = '—'; }
  loadHealth();
  loadModels();
  loadTasks();
  loadAgents();
  loadApprovals();
  loadMemory();
  loadConversations();
  loadAudit();
  loadVoiceStatus();
  loadVisionStatus();
  loadSmartEnvStatus();
  loadSettings();
  setInterval(() => { loadHealth(); loadTasks(); loadApprovals(); loadMemory(); loadConversations(); loadAudit(); }, 30000);
}

document.getElementById('signoutBtn').addEventListener('click', async event => {
  const button = event.currentTarget;
  if (button.disabled) return;
  button.disabled = true;
  const currentToken = token;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);
  try {
    const res = await fetch(API + '/auth/logout', {
      method: 'POST',
      headers: { 'Authorization': 'Bearer ' + currentToken },
      cache: 'no-store',
      redirect: 'error',
      signal: controller.signal,
    });
    // 204 confirms revocation; 401 confirms this token is no longer valid.
    if (res.status !== 204 && res.status !== 401) throw new Error('Logout not confirmed');
    token = null;
    if (localStorage.getItem('jarvis_token') === currentToken) {
      localStorage.removeItem('jarvis_token');
      localStorage.removeItem('jarvis_user');
    }
    window.location.replace('/login');
  } catch {
    // Retain the token only to make revocation retryable, and never imply success.
    showToast('Sign out not confirmed. Retry; your session may still be active.');
    button.disabled = false;
  } finally {
    clearTimeout(timeout);
  }
});

const actions = {
  'task-details': id => openTask(id),
  'approval-grant': id => decideApproval(id, 'grant'),
  'approval-deny': id => decideApproval(id, 'deny'),
  'voice-stt': voiceSTT,
  'voice-tts': voiceTTS,
  'vision-describe': visionDescribe,
  'vision-analyze': visionAnalyze,
};

document.addEventListener('click', async event => {
  const button = event.target instanceof Element ? event.target.closest('button[data-action]') : null;
  if (!button || !Object.hasOwn(actions, button.dataset.action)) return;
  button.disabled = true;
  try { await actions[button.dataset.action](button.dataset.id); }
  catch (error) { showToast('Failed: ' + error.message); }
  finally { button.disabled = false; }
});

if (token) init();
