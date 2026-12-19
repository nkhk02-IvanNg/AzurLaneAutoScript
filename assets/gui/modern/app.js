import { apiRequest, escHtml, setAuthKey } from './api.js?v=5';
import { createDashboardView } from './views/dashboard.js?v=5';
import { createConsoleView } from './views/console.js?v=5';
import { createSettingsView } from './views/settings.js?v=5';
import { createErrorsView } from './views/errors.js?v=5';
import { createUpdaterView } from './views/updater.js?v=5';

const STATE_INFO = {
  1: { cls: 'status-running', text: '运行中' },
  2: { cls: 'status-idle', text: '待命' },
  3: { cls: 'status-warn', text: '异常停止' },
  4: { cls: 'status-updating', text: '更新中' },
};

const STATE_QUOTES = {
  1: '「没问题，让初月来吧♪ 港区交给我守护就好～」',
  2: '「指挥官有烦恼吗？随时可以求助初月哦♪」',
  3: '「呀…出了点小状况！快过来看看嘛，指挥官～」',
  4: '「稍等一下下哦，初月正在整理新装备呢♪」',
};

// Classic Hatsuzuki oath ("红桥映雪") & post-oath quotes from BWIKI
const OATH_QUOTES = [
  '「指挥官～快跟上啦，我可是在特意等你一起走过这座桥哦？……嘿嘿，因为听说这样，缘分就会持续一辈子呢～」',
  '「指挥官，快看快看，这里是不是很美呀？欸～不对啦，这个时候应该夸我啦～♪」',
  '「你听到了吗，是雪花在向我们道贺哦～愿我们的感情能如同这天地间的银白一般，永远纯洁如初呢～」',
  '「快来快来，跟我一起握住伞柄，然后一起转起来！咕噜咕噜～雪花都飘起来啦～♪」',
  '「那根红线？已经不用再系上了哦～因为早就有一根“红线”，将你和我的心团团缠住了呢～♪」',
  '「我的手有些凉呢……指挥官～把你的温度分给我一些吧？」',
  '「呐呐～想听初月的告白吗？我爱你，从现在到未来，我的一切就交给你了哦，我的爱人♪」',
  '「我不仅是秘书舰，还是和你结下了羁绊的伴侣哦……所以肯定会第一个来迎接指挥官的♪」',
];

const THEME_KEY = 'alas_theme_hatsuzuki';

let currentInstance = localStorage.getItem('alas_instance') || 'alas';
let currentViewName = 'dashboard';
let activeView = null;
let cachedSchema = null;
let quoteIdx = -1; // -1 means show status-linked line; >= 0 means user clicked through OATH_QUOTES
let lastKnownState = 2;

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
const hatsuzukiCardEl = document.getElementById('hatsuzuki-card');
const hatsuzukiQuoteEl = document.getElementById('hatsuzuki-quote');

function getActiveQuoteText() {
  if (quoteIdx >= 0 && quoteIdx < OATH_QUOTES.length) {
    return OATH_QUOTES[quoteIdx];
  }
  return STATE_QUOTES[lastKnownState] || STATE_QUOTES[2];
}

function renderSidebarQuote(flash = false) {
  if (!hatsuzukiQuoteEl) return;
  const text = getActiveQuoteText();
  if (flash) {
    hatsuzukiQuoteEl.classList.add('quote-flash');
    setTimeout(() => {
      hatsuzukiQuoteEl.textContent = text;
      hatsuzukiQuoteEl.classList.remove('quote-flash');
    }, 110);
  } else {
    hatsuzukiQuoteEl.textContent = text;
  }
}

function cycleOathQuote() {
  quoteIdx = (quoteIdx + 1) % OATH_QUOTES.length;
  renderSidebarQuote(true);
  const text = getActiveQuoteText();
  // Keep hero banner quote in sync if dashboard is currently displayed
  const heroQuoteEl = viewportEl.querySelector('#oath-hero-quote');
  if (heroQuoteEl) {
    heroQuoteEl.textContent = text;
  }
  return text;
}

if (hatsuzukiCardEl) {
  hatsuzukiCardEl.addEventListener('click', cycleOathQuote);
}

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

  const prevState = lastKnownState;
  lastKnownState = state in STATE_INFO ? state : (running ? 1 : 2);
  if (lastKnownState !== prevState && quoteIdx === -1) {
    renderSidebarQuote(true);
  } else if (quoteIdx === -1) {
    renderSidebarQuote(false);
  }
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
  const t = theme === 'dark' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem(THEME_KEY, t);
  btnTheme.textContent = t === 'light' ? '🌙 夜雪暗色' : '☀ 红桥雪白';
}

btnTheme.addEventListener('click', () => {
  const cur = document.documentElement.getAttribute('data-theme') || 'light';
  applyTheme(cur === 'light' ? 'dark' : 'light');
});

const ctx = {
  getViewport: () => viewportEl,
  getInstance: () => currentInstance,
  syncTopbarState,
  updateErrorBadge,
  showToast,
  openLightbox,
  openDialog,
  getHatsuzukiQuote: getActiveQuoteText,
  nextHatsuzukiQuote: cycleOathQuote,
  getQuoteIndex: () => quoteIdx,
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

  // Default to Hatsuzuki Oath "红桥映雪" light (red-lined white) theme
  const savedTheme = localStorage.getItem(THEME_KEY);
  applyTheme(savedTheme || 'light');
  renderSidebarQuote(false);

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
    sidebarCommitEl.textContent = head.sha ? `${meta.git.branch || 'master'} @ ${head.sha}` : 'ALAS · 初月';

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
