import { createLogSocket, escHtml } from '../api.js?v=6';

export function createConsoleView(ctx) {
  let socket = null;
  let allLines = [];
  let levelFilter = 'ALL';
  let keyword = '';
  let autoScroll = true;
  let paused = false;
  let wsStatus = 'connecting';
  let outEl = null;

  function matchesFilter(entry) {
    if (levelFilter === 'WARN') {
      if (entry.level !== 'WARNING' && entry.level !== 'ERROR' && entry.level !== 'CRITICAL') return false;
    } else if (levelFilter === 'ERROR') {
      if (entry.level !== 'ERROR' && entry.level !== 'CRITICAL') return false;
    } else if (levelFilter === 'INFO') {
      if (entry.level !== 'INFO') return false;
    }
    if (keyword) {
      const hay = `${entry.time} ${entry.level} ${entry.text}`.toLowerCase();
      if (!hay.includes(keyword.toLowerCase())) return false;
    }
    return true;
  }

  function highlightText(text) {
    const safe = escHtml(text);
    if (!keyword) return safe;
    const escapedKw = keyword.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    try {
      return safe.replace(new RegExp(`(${escapedKw})`, 'gi'), '<span class="log-hl">$1</span>');
    } catch (_) {
      return safe;
    }
  }

  function lineHtml(entry) {
    return `<div class="log-line">
      <span class="log-ts">${escHtml(entry.time || '        ')}</span>
      <span class="log-lvl log-lvl-${escHtml(entry.level)}">${escHtml(entry.level)}</span>
      <span class="log-msg">${highlightText(entry.text)}</span>
    </div>`;
  }

  function renderOutput() {
    if (!outEl) return;
    const visible = allLines.filter(matchesFilter);
    if (!visible.length) {
      outEl.innerHTML = '<div class="empty-state">暂无匹配的日志行</div>';
    } else {
      outEl.innerHTML = visible.map(lineHtml).join('');
      if (autoScroll) {
        outEl.scrollTop = outEl.scrollHeight;
      }
    }
    updateBadges();
  }

  function updateBadges() {
    const root = ctx.getViewport();
    const warnCnt = allLines.filter((l) => l.level === 'WARNING' || l.level === 'ERROR' || l.level === 'CRITICAL').length;
    const errCnt = allLines.filter((l) => l.level === 'ERROR' || l.level === 'CRITICAL').length;
    const stEl = root.querySelector('#ws-status-chip');
    if (stEl) {
      stEl.className = `chip ${wsStatus === 'connected' ? 'chip-emerald' : wsStatus === 'connecting' ? 'chip-amber' : 'chip-rose'}`;
      stEl.textContent = wsStatus === 'connected' ? '● WS 实时流已连接' : wsStatus === 'connecting' ? '◌ 正在连接 WS...' : '○ 连接断开，重连中';
    }
    const wEl = root.querySelector('#cnt-warn');
    if (wEl) wEl.textContent = warnCnt;
    const eEl = root.querySelector('#cnt-err');
    if (eEl) eEl.textContent = errCnt;
    const tEl = root.querySelector('#cnt-all');
    if (tEl) tEl.textContent = allLines.length;
  }

  function mount() {
    allLines = [];
    const root = ctx.getViewport();
    root.innerHTML = `
      <div class="console-wrap">
        <div class="console-toolbar">
          <span id="ws-status-chip" class="chip chip-amber">◌ 正在连接 WS...</span>
          <div class="filter-group">
            <button class="filter-btn ${levelFilter === 'ALL' ? 'active' : ''}" data-lvl="ALL">全部 (<span id="cnt-all">0</span>)</button>
            <button class="filter-btn ${levelFilter === 'INFO' ? 'active' : ''}" data-lvl="INFO">INFO</button>
            <button class="filter-btn ${levelFilter === 'WARN' ? 'active' : ''}" data-lvl="WARN">告警+ (<span id="cnt-warn">0</span>)</button>
            <button class="filter-btn ${levelFilter === 'ERROR' ? 'active' : ''}" data-lvl="ERROR">错误 (<span id="cnt-err">0</span>)</button>
          </div>
          <input id="console-search" class="input-text console-search" type="search" placeholder="搜索日志关键字 (如 Akashi / 12-4 / Error)..." value="${escHtml(keyword)}" />
          <button id="btn-autoscroll" class="btn btn-ghost btn-sm">${autoScroll ? '⬇ 自动滚动: 开' : '⬇ 自动滚动: 关'}</button>
          <button id="btn-pause" class="btn btn-ghost btn-sm">${paused ? '▶ 恢复流' : '⏸ 暂停'}</button>
          <button id="btn-copy-logs" class="btn btn-ghost btn-sm">📋 复制</button>
          <button id="btn-clear-logs" class="btn btn-ghost btn-sm">清屏</button>
        </div>
        <div id="console-output" class="console-output">
          <div class="empty-state">正在读取实时日志流...</div>
        </div>
      </div>
    `;

    outEl = root.querySelector('#console-output');

    root.querySelectorAll('[data-lvl]').forEach((btn) => {
      btn.addEventListener('click', () => {
        levelFilter = btn.dataset.lvl;
        root.querySelectorAll('[data-lvl]').forEach((b) => b.classList.toggle('active', b === btn));
        renderOutput();
      });
    });

    const searchInput = root.querySelector('#console-search');
    searchInput.addEventListener('input', () => {
      keyword = searchInput.value.trim();
      renderOutput();
    });

    const autoBtn = root.querySelector('#btn-autoscroll');
    autoBtn.addEventListener('click', () => {
      autoScroll = !autoScroll;
      autoBtn.textContent = autoScroll ? '⬇ 自动滚动: 开' : '⬇ 自动滚动: 关';
      if (autoScroll && outEl) outEl.scrollTop = outEl.scrollHeight;
    });

    const pauseBtn = root.querySelector('#btn-pause');
    pauseBtn.addEventListener('click', () => {
      paused = !paused;
      pauseBtn.textContent = paused ? '▶ 恢复流' : '⏸ 暂停';
      if (!paused) renderOutput();
    });

    root.querySelector('#btn-copy-logs').addEventListener('click', async () => {
      const text = allLines.filter(matchesFilter).map((l) => l.raw || `${l.time} | ${l.level} | ${l.text}`).join('\n');
      try {
        await navigator.clipboard.writeText(text);
        ctx.showToast(`已复制 ${allLines.filter(matchesFilter).length} 行日志`, 'success');
      } catch (_) {
        ctx.showToast('剪贴板不可用', 'error');
      }
    });

    root.querySelector('#btn-clear-logs').addEventListener('click', () => {
      allLines = [];
      renderOutput();
    });

    socket = createLogSocket(ctx.getInstance(), {
      onStatus(st) {
        wsStatus = st;
        updateBadges();
      },
      onMessage(msg) {
        if (msg.state !== undefined) {
          ctx.syncTopbarState(msg.state, msg.alive);
        }
        if (msg.type === 'snapshot') {
          allLines = msg.lines || [];
          if (!paused) renderOutput();
        } else if (msg.type === 'append' && Array.isArray(msg.lines)) {
          allLines = allLines.concat(msg.lines);
          if (allLines.length > 1500) {
            allLines = allLines.slice(-1200);
          }
          if (!paused) {
            const matched = msg.lines.filter(matchesFilter);
            if (matched.length && outEl) {
              if (outEl.querySelector('.empty-state')) outEl.innerHTML = '';
              outEl.insertAdjacentHTML('beforeend', matched.map(lineHtml).join(''));
              if (autoScroll) outEl.scrollTop = outEl.scrollHeight;
            }
            updateBadges();
          }
        }
      },
    });
  }

  function unmount() {
    if (socket) {
      socket.close();
      socket = null;
    }
    outEl = null;
  }

  return { mount, unmount };
}
