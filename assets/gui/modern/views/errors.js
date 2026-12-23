import { apiRequest, escHtml, formatBytes } from '../api.js?v=6';

export function createErrorsView(ctx) {
  let errors = [];
  let selectedId = null;
  let detailCache = {};
  let storage = null;

  async function loadList() {
    const root = ctx.getViewport();
    root.innerHTML = '<div class="empty-state">正在扫描异常现场记录...</div>';
    try {
      const [errResp, stResp] = await Promise.all([
        apiRequest('/api/errors?limit=40'),
        apiRequest('/api/logs/storage'),
      ]);
      errors = errResp.errors || [];
      storage = stResp;
      ctx.updateErrorBadge(errors.length);
      if (!selectedId || !errors.some((e) => e.id === selectedId)) {
        selectedId = errors.length ? errors[0].id : null;
      }
      render();
      if (selectedId) {
        loadDetail(selectedId);
      }
    } catch (err) {
      root.innerHTML = `<div class="empty-state">读取异常列表失败: ${escHtml(err.message)}</div>`;
    }
  }

  async function loadDetail(errorId) {
    const detailEl = ctx.getViewport().querySelector('#error-detail');
    if (!detailEl) return;
    if (!detailCache[errorId]) {
      detailEl.innerHTML = '<div class="empty-state">加载现场截图与完整日志中...</div>';
      try {
        detailCache[errorId] = await apiRequest(`/api/errors/${encodeURIComponent(errorId)}`);
      } catch (err) {
        detailEl.innerHTML = `<div class="empty-state">加载失败: ${escHtml(err.message)}</div>`;
        return;
      }
    }
    const meta = errors.find((e) => e.id === errorId);
    const det = detailCache[errorId];
    if (!meta || !det) return;

    const imgsHtml = (det.images && det.images.length)
      ? `<div class="error-img-grid">
          ${det.images.map((url) => `<img class="error-img-preview" src="${escHtml(url)}" data-lightbox="${escHtml(url)}" data-title="${escHtml(meta.error_type + ' · ' + meta.time)}" alt="screenshot" />`).join('')}
        </div>`
      : '<div class="card-sub">本次异常未保存现场截图</div>';

    detailEl.innerHTML = `
      <div class="card-head" style="margin-bottom:0;">
        <div>
          <div class="card-title" style="color:var(--rose);">${escHtml(meta.error_type)} ${meta.task ? `· ${escHtml(meta.task)}` : ''}</div>
          <div class="card-sub">时间：${escHtml(meta.time)} · 目录 ID：${escHtml(meta.id)}</div>
        </div>
        <div style="display:flex;gap:8px;">
          <button id="btn-copy-err" class="btn btn-ghost btn-sm">📋 复制日志</button>
          <button id="btn-del-err" class="btn btn-danger btn-sm">🗑 删除此记录</button>
        </div>
      </div>

      <div>
        <div style="font-size:12.5px;font-weight:600;margin-bottom:6px;">现场截图（点击查看大图）</div>
        ${imgsHtml}
      </div>

      <div style="flex:1;display:flex;flex-direction:column;min-height:0;">
        <div style="font-size:12.5px;font-weight:600;margin-bottom:6px;">完整报错日志尾部（最近 500 行）</div>
        <pre class="error-log-pre">${escHtml(det.log || '(空日志)')}</pre>
      </div>
    `;

    detailEl.querySelectorAll('[data-lightbox]').forEach((img) => {
      img.addEventListener('click', () => ctx.openLightbox(img.dataset.lightbox, img.dataset.title));
    });
    const copyBtn = detailEl.querySelector('#btn-copy-err');
    if (copyBtn) {
      copyBtn.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(det.log || '');
          ctx.showToast('已复制报错日志到剪贴板', 'success');
        } catch (_) {
          ctx.showToast('剪贴板不可用', 'error');
        }
      });
    }
    const delBtn = detailEl.querySelector('#btn-del-err');
    if (delBtn) {
      delBtn.addEventListener('click', async () => {
        try {
          await apiRequest(`/api/errors/${encodeURIComponent(errorId)}`, { method: 'DELETE' });
          delete detailCache[errorId];
          ctx.showToast(`已删除异常目录 ${errorId}`, 'success');
          loadList();
        } catch (err) {
          ctx.showToast(`删除失败: ${err.message}`, 'error');
        }
      });
    }
  }

  function render() {
    const root = ctx.getViewport();
    const stText = storage
      ? `日志 ${storage.log_files} 份 (${formatBytes(storage.log_bytes)}) · 异常 ${storage.error_dirs} 份 (${formatBytes(storage.error_bytes)})`
      : '';

    const listHtml = errors.length
      ? errors.map((e) => `
          <div class="error-item ${e.id === selectedId ? 'active' : ''}" data-err-id="${escHtml(e.id)}">
            ${e.thumbnail ? `<img class="error-item-thumb" src="${escHtml(e.thumbnail)}" alt="thumb" />` : '<div class="error-item-thumb"></div>'}
            <div style="min-width:0;flex:1;">
              <div style="font-weight:700;font-size:12.5px;color:var(--rose);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(e.error_type)}</div>
              <div style="font-size:11.5px;color:var(--muted);">${escHtml(e.time)} ${e.task ? `· ${escHtml(e.task)}` : ''}</div>
              <div style="font-size:11.5px;color:var(--text);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(e.summary)}</div>
            </div>
          </div>`).join('')
      : `<div class="chibi-empty"><img src="/modern/assets/hatsuzuki_chibi.png?v=4" alt="初月 Q 版" /><div>🎉 暂无异常记录，初月正乖乖守着呢♪</div></div>`;

    root.innerHTML = `
      <div class="errors-layout">
        <div class="error-list-panel">
          <div style="padding:11px 12px;border-bottom:1px solid var(--border);display:flex;flex-direction:column;gap:8px;">
            <div style="display:flex;align-items:center;justify-content:space-between;">
              <strong style="font-size:14px;">异常现场 (${errors.length})</strong>
              <div style="display:flex;gap:6px;">
                <button id="btn-cleanup-err" class="btn btn-ghost btn-xs">🧹 清理旧记录</button>
                <button id="btn-refresh-err" class="btn btn-ghost btn-xs">刷新</button>
              </div>
            </div>
            <div style="font-size:11.5px;color:var(--muted);">${escHtml(stText)}</div>
          </div>
          <div class="error-list-scroll">${listHtml}</div>
        </div>
        <div id="error-detail" class="error-detail-panel">
          ${errors.length ? '<div class="empty-state">选择左侧一条异常记录查看现场截图与日志</div>' : `<div class="chibi-empty"><img src="/modern/assets/hatsuzuki_chibi.png?v=4" alt="初月 Q 版" /><div>目前没有任何崩溃或报错截图，初月正乖乖守着呢♪</div></div>`}
        </div>
      </div>
    `;

    root.querySelectorAll('[data-err-id]').forEach((item) => {
      item.addEventListener('click', () => {
        selectedId = item.dataset.errId;
        root.querySelectorAll('[data-err-id]').forEach((el) => el.classList.toggle('active', el === item));
        loadDetail(selectedId);
      });
    });

    const refBtn = root.querySelector('#btn-refresh-err');
    if (refBtn) refBtn.addEventListener('click', loadList);

    const clnBtn = root.querySelector('#btn-cleanup-err');
    if (clnBtn) {
      clnBtn.addEventListener('click', async () => {
        try {
          const res = await apiRequest('/api/logs/cleanup', { method: 'POST', body: JSON.stringify({}) });
          ctx.showToast(`清理完成：删除 ${res.deleted_logs} 份旧日志、${res.deleted_errors} 份异常，释放 ${formatBytes(res.freed_bytes)}`, 'success');
          loadList();
        } catch (err) {
          ctx.showToast(`清理失败: ${err.message}`, 'error');
        }
      });
    }
  }

  return {
    mount() {
      loadList();
    },
    unmount() {},
  };
}
