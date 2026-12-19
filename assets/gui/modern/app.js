import { apiRequest, escHtml, setAuthKey } from './api.js?v=3';
import { createDashboardView } from './views/dashboard.js?v=3';
import { createConsoleView } from './views/console.js?v=3';
import { createSettingsView } from './views/settings.js?v=3';
import { createErrorsView } from './views/errors.js?v=3';
import { createUpdaterView } from './views/updater.js?v=3';

const STATE_INFO = {
  1: { cls: 'status-running', text: '运行中' },
  2: { cls: 'status-idle', text: '待命' },
  3: { cls: 'status-warn', text: '异常停止' },
  4: { cls: 'status-updating', text: '更新中' },
};

let currentInstance = localStorage.getItem('alas_instance') || 'alas';
let currentViewName = 'dashboard';
let activeView = null;
let cachedSchema = null;

const viewportEl = document.getElementById('viewport');
const instanceSelectEl = document.getElementById('instance-select');
const statePillEl = document.getElementById('topbar-state-pill');
const stateTextEl = document.getElementById('topbar-state-text');
const btnStart = document.getElementById('btn-start');
const btnStop = document.getElementById('btn-stop');
const btnRestart = document.getElementById('btn-restart');
const btnTheme = document.getElementById('btn-theme');
const btnNewInstance = document.getElementById('btn-new-instance');
const topbarEl = document.getElementById('topbar');
const topbarInstanceChipEl = document.getElementById('topbar-instance-chip');
const sidebarCommitEl = document.getElementById('sidebar-commit');
const navLogBadge = document.getElementById('nav-log-badge');
const navErrBadge = document.getElementById('nav-err-badge');
const toastStack = document.getElementById('toast-stack');

// Lightbox
const lightboxEl = document.getElementById('lightbox');
const lightboxImg = document.getElementById('lightbox-img');
const lightboxTitle = document.getElementById('lightbox-title');
document.getElementById('lightbox-close').addEventListener('click', () => {
  lightboxEl.style.display = 'none';
});
lightboxEl.addEventListener('click', (e) => {
  if (e.target === lightboxEl) lightboxEl.style.display = 'none';
});

// Dialog modal
const dialogEl = document.getElementById('dialog-modal');
const dialogTitleEl = document.getElementById('dialog-title');
const dialogBodyEl = document.getElementById('dialog-body');
const dialogFootEl = document.getElementById('dialog-foot');
function closeDialog() {
  dialogEl.style.display = 'none';
}
document.getElementById('dialog-close').addEventListener('click', closeDialog);
dialogEl.addEventListener('click', (e) => {
  if (e.target === dialogEl) closeDialog();
});

function showToast(msg, kind = 'info') {
  const el = document.createElement('div');
  el.className = `toast toast-${kind}`;
  el.textContent = msg;
  toastStack.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transition = 'opacity 0.25s ease';
    setTimeout(() => el.remove(), 260);
  }, 3200);
}

function openLightbox(src, title = '异常现场截图') {
  lightboxTitle.textContent = title;
  lightboxImg.src = src;
  lightboxEl.style.display = 'flex';
}

function openDialog({ title, bodyHtml, confirmText = '确定', onMount, onConfirm }) {
  dialogTitleEl.textContent = title;
  dialogBodyEl.innerHTML = bodyHtml;
  dialogFootEl.innerHTML = `
    <button id="dlg-cancel" class="btn btn-ghost btn-sm">取消</button>
    <button id="dlg-confirm" class="btn btn-primary btn-sm">${escHtml(confirmText)}</button>
  `;
  dialogEl.style.display = 'flex';
  if (onMount) onMount(dialogBodyEl);
  dialogFootEl.querySelector('#dlg-cancel').addEventListener('click', closeDialog);
  dialogFootEl.querySelector('#dlg-confirm').addEventListener('click', async () => {
    const confirmBtn = dialogFootEl.querySelector('#dlg-confirm');
    confirmBtn.disabled = true;
    try {
      await onConfirm(dialogBodyEl);
      closeDialog();
    } catch (err) {
      showToast(err.message || '操作失败', 'error');
      confirmBtn.disabled = false;
    }
  });
}

function syncTopbarState(state, alive) {
  const info = STATE_INFO[state] || STATE_INFO[2];
  statePillEl.className = `status-pill ${info.cls}`;
  stateTextEl.textContent = info.text;
  const running = Boolean(alive || state === 1);
  btnStart.style.display = running ? 'none' : 'inline-flex';
  btnStop.style.display = running ? 'inline-flex' : 'none';
  navLogBadge.style.display = running ? 'inline-block' : 'none';
}

function updateErrorBadge(count) {
  if (count > 0) {
    navErrBadge.textContent = count > 99 ? '99+' : String(count);
    navErrBadge.style.display = 'inline-block';
  } else {
    navErrBadge.style.display = 'none';
  }
}

function applyTheme(theme) {
  const t = theme === 'light' ? 'light' : 'dark';
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('alas_theme', t);
  btnTheme.textContent = t === 'dark' ? '☀ 浅色' : '🌙 深色';
}

btnTheme.addEventListener('click', () => {
  const cur = document.documentElement.getAttribute('data-theme') || 'dark';
  applyTheme(cur === 'dark' ? 'light' : 'dark');
});

const ctx = {
  getViewport: () => viewportEl,
  getInstance: () => currentInstance,
  syncTopbarState,
  updateErrorBadge,
  showToast,
  openLightbox,
  openDialog,
  async getSchema() {
    if (!cachedSchema) {
      cachedSchema = await apiRequest('/api/schema');
    }
    return cachedSchema;
  },
  navigate(viewName, params = null) {
    switchView(viewName, params);
  },
};

const views = {
  dashboard: createDashboardView(ctx),
  console: createConsoleView(ctx),
  settings: createSettingsView(ctx),
  errors: createErrorsView(ctx),
  updater: createUpdaterView(ctx),
};

function switchView(name, params = null) {
  if (!views[name]) name = 'dashboard';
  if (activeView && activeView.unmount) {
    activeView.unmount();
  }
  currentViewName = name;
  viewportEl.scrollTop = 0;
  document.querySelectorAll('#main-nav .nav-item').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.view === name);
  });
  activeView = views[name];
  activeView.mount(params);
}

document.querySelectorAll('#main-nav .nav-item').forEach((btn) => {
  btn.addEventListener('click', () => switchView(btn.dataset.view));
});

instanceSelectEl.addEventListener('change', () => {
  currentInstance = instanceSelectEl.value;
  localStorage.setItem('alas_instance', currentInstance);
  if (topbarInstanceChipEl) topbarInstanceChipEl.textContent = `实例：${currentInstance}`;
  pollInstanceState();
  switchView(currentViewName);
});

btnNewInstance.addEventListener('click', () => {
  openDialog({
    title: '新建配置实例',
    bodyHtml: `
      <div style="font-size:12.5px;color:var(--muted);">请输入新实例名称（仅字母、数字、下划线、短横线）：</div>
      <input id="dlg-new-inst" class="input-text" type="text" placeholder="例如 alas_sub" />
    `,
    confirmText: '创建',
    async onConfirm(bodyEl) {
      const name = bodyEl.querySelector('#dlg-new-inst').value.trim();
      await apiRequest('/api/instances', {
        method: 'POST',
        body: JSON.stringify({ name, template: currentInstance }),
      });
      showToast(`已创建实例 ${name}`, 'success');
      currentInstance = name;
      localStorage.setItem('alas_instance', name);
      await bootstrap();
    },
  });
});

async function pollInstanceState() {
  try {
    const res = await apiRequest('/api/instances');
    const cur = (res.instances || []).find((x) => x.name === currentInstance);
    if (cur) {
      syncTopbarState(cur.state, cur.alive);
    }
  } catch (_) {}
}

async function runInstanceAction(action, label) {
  btnStart.disabled = true;
  btnStop.disabled = true;
  btnRestart.disabled = true;
  try {
    const res = await apiRequest(`/api/instances/${encodeURIComponent(currentInstance)}/${action}`, {
      method: 'POST',
    });
    syncTopbarState(res.state, res.alive);
    showToast(`${currentInstance}: ${label}`, 'success');
    if (currentViewName === 'dashboard' && views.dashboard.refresh) {
      setTimeout(() => views.dashboard.refresh(true), 400);
    } else if (currentViewName === 'console') {
      setTimeout(() => switchView('console'), 400);
    }
  } catch (err) {
    showToast(`${label}失败: ${err.message}`, 'error');
  } finally {
    btnStart.disabled = false;
    btnStop.disabled = false;
    btnRestart.disabled = false;
  }
}

let statePollTimer = null;

btnStart.addEventListener('click', () => runInstanceAction('start', '已启动调度'));
btnStop.addEventListener('click', () => runInstanceAction('stop', '已停止调度'));
btnRestart.addEventListener('click', () => runInstanceAction('restart', '已重启调度'));

async function bootstrap() {
  // Detect Electron iframe and reserve top-right 178px for native window buttons
  if (window.self !== window.top) {
    topbarEl.classList.add('electron-safe');
  }

  const savedTheme = localStorage.getItem('alas_theme');
  applyTheme(savedTheme || 'dark');

  try {
    const meta = await apiRequest('/api/meta');
    if (meta.electron) {
      topbarEl.classList.add('electron-safe');
    }
    const list = meta.instances && meta.instances.length ? meta.instances : ['alas'];
    if (!list.includes(currentInstance)) {
      currentInstance = list[0];
    }
    instanceSelectEl.innerHTML = list
      .map((n) => `<option value="${escHtml(n)}" ${n === currentInstance ? 'selected' : ''}>${escHtml(n)}</option>`)
      .join('');
    if (topbarInstanceChipEl) topbarInstanceChipEl.textContent = `实例：${currentInstance}`;

    const head = (meta.git && meta.git.head) || {};
    sidebarCommitEl.textContent = head.sha ? `${meta.git.branch || 'master'} @ ${head.sha}` : 'ALAS Modern';

    // Sync live instance state immediately and keep synced on non-dashboard tabs
    pollInstanceState();
    if (!statePollTimer) {
      statePollTimer = setInterval(() => {
        if (currentViewName !== 'dashboard') pollInstanceState();
      }, 4000);
    }

    // Load error badge count in background
    apiRequest('/api/errors?limit=40')
      .then((res) => updateErrorBadge((res.errors || []).length))
      .catch(() => {});

    switchView(currentViewName);
  } catch (err) {
    if (err.status === 401) {
      openDialog({
        title: '需要访问密码',
        bodyHtml: `
          <div style="font-size:12.5px;color:var(--muted);">当前 ALAS 已开启密码保护，请输入密码：</div>
          <input id="dlg-pwd" class="input-text" type="password" placeholder="Password" />
        `,
        confirmText: '登录',
        async onConfirm(bodyEl) {
          setAuthKey(bodyEl.querySelector('#dlg-pwd').value);
          await bootstrap();
        },
      });
    } else {
      viewportEl.innerHTML = `<div class="empty-state">无法连接 ALAS 后端服务: ${escHtml(err.message)}</div>`;
    }
  }
}

bootstrap();
