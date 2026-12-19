import { apiRequest, escHtml } from '../api.js?v=4';

export function createSettingsView(ctx) {
  let schema = null;
  let config = null;
  let activeTask = 'Alas';
  let searchQuery = '';
  let dirtyChanges = {};

  function getConfigVal(path, fallback) {
    if (Object.prototype.hasOwnProperty.call(dirtyChanges, path)) {
      return dirtyChanges[path];
    }
    const [t, g, k] = path.split('.');
    const val = config && config[t] && config[t][g] ? config[t][g][k] : undefined;
    return val === undefined ? fallback : val;
  }

  function isTaskEnabled(taskKey) {
    const sched = config && config[taskKey] && config[taskKey].Scheduler;
    return Boolean(sched && sched.Enable);
  }

  async function loadAll(initialTask) {
    const root = ctx.getViewport();
    root.innerHTML = '<div class="empty-state">正在加载全量动态配置表...</div>';
    try {
      const [sc, cfgResp] = await Promise.all([
        ctx.getSchema(),
        apiRequest(`/api/instances/${encodeURIComponent(ctx.getInstance())}/config`),
      ]);
      schema = sc;
      config = cfgResp.config || {};
      dirtyChanges = {};
      if (initialTask && schema.tasks[initialTask]) {
        activeTask = initialTask;
      } else if (!schema.tasks[activeTask]) {
        activeTask = 'Alas';
      }
      render();
    } catch (err) {
      root.innerHTML = `<div class="empty-state">加载配置失败: ${escHtml(err.message)}</div>`;
    }
  }

  function findSearchMatches(query) {
    const q = query.toLowerCase();
    const hits = [];
    for (const sec of schema.menu) {
      for (const task of sec.tasks) {
        const tObj = schema.tasks[task.key];
        if (!tObj) continue;
        const taskMatched = `${task.key} ${task.name} ${task.help}`.toLowerCase().includes(q);
        const matchedFields = [];
        for (const grp of tObj.groups) {
          for (const f of grp.fields) {
            const hay = `${f.key} ${f.name} ${f.help} ${grp.name}`.toLowerCase();
            if (hay.includes(q)) {
              matchedFields.push(f.path);
            }
          }
        }
        if (taskMatched || matchedFields.length) {
          hits.push({ taskKey: task.key, taskName: task.name, matchedFields });
        }
      }
    }
    return hits;
  }

  function renderFieldControl(field) {
    const val = getConfigVal(field.path, field.default);
    const readonly = field.display === 'readonly' || field.type === 'lock' || field.type === 'state';
    const disabledAttr = readonly ? 'disabled' : '';

    if (field.type === 'checkbox') {
      return `
        <div style="display:flex;justify-content:flex-end;">
          <label class="switch">
            <input type="checkbox" data-path="${escHtml(field.path)}" data-type="checkbox" ${val ? 'checked' : ''} ${disabledAttr} />
            <span class="slider"></span>
          </label>
        </div>`;
    }

    if (field.type === 'select' && Array.isArray(field.options)) {
      const opts = field.options.map((o) => {
        const sel = String(val) === String(o.value) ? 'selected' : '';
        return `<option value="${escHtml(o.value)}" ${sel}>${escHtml(o.label)}</option>`;
      }).join('');
      return `<select class="select-field" data-path="${escHtml(field.path)}" data-type="select" ${disabledAttr}>${opts}</select>`;
    }

    if (field.type === 'textarea') {
      return `<textarea class="textarea-field" data-path="${escHtml(field.path)}" data-type="textarea" ${disabledAttr}>${escHtml(val == null ? '' : val)}</textarea>`;
    }

    if (field.type === 'storage') {
      const str = typeof val === 'object' && val !== null ? JSON.stringify(val) : String(val == null ? '' : val);
      return `<input class="input-text" type="text" value="${escHtml(str)}" disabled />`;
    }

    return `<input class="input-text" type="text" data-path="${escHtml(field.path)}" data-type="${escHtml(field.type)}" value="${escHtml(val == null ? '' : val)}" ${disabledAttr} />`;
  }

  function buildNavHtml(hitTaskMap) {
    return schema.menu.map((sec) => {
      const visibleTasks = sec.tasks.filter((t) => !hitTaskMap.size || hitTaskMap.has(t.key));
      if (!visibleTasks.length) return '';
      return `
        <div class="tree-section-title">${escHtml(sec.name)}</div>
        ${visibleTasks.map((t) => `
          <button type="button" class="tree-task-btn ${t.key === activeTask ? 'active' : ''}" data-select-task="${escHtml(t.key)}">
            <span>${escHtml(t.name)}</span>
            <span class="task-dot ${isTaskEnabled(t.key) ? '' : 'off'}" title="${isTaskEnabled(t.key) ? '已启用' : ''}"></span>
          </button>`).join('')}
      `;
    }).join('') || '<div class="empty-state">未找到匹配项</div>';
  }

  function buildPanelHtml(hitTaskMap) {
    const taskSchema = schema.tasks[activeTask];
    if (!taskSchema) {
      return '<div class="empty-state">请选择左侧任务查看配置</div>';
    }
    const highlightedSet = hitTaskMap.get(activeTask) || new Set();
    const hasScheduler = Boolean(config[activeTask] && config[activeTask].Scheduler);
    const dirtyCount = Object.keys(dirtyChanges).length;

    return `
      <div class="card" style="padding:13px 16px;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
          <div>
            <div class="card-title" style="font-size:16px;">${escHtml(taskSchema.name)} <span style="font-size:12px;color:var(--muted);font-weight:500;">(${escHtml(taskSchema.key)})</span></div>
            ${taskSchema.help ? `<div class="card-sub">${escHtml(taskSchema.help)}</div>` : ''}
          </div>
          <div style="display:flex;gap:8px;align-items:center;">
            ${hasScheduler ? `<button type="button" id="btn-run-task-now" class="btn btn-ghost btn-sm">⚡ 立即插队执行</button>` : ''}
            <button type="button" id="btn-save-config" class="btn btn-primary btn-sm" ${dirtyCount ? '' : 'disabled'}>💾 保存改动${dirtyCount ? ` (${dirtyCount})` : ''}</button>
          </div>
        </div>
      </div>
      ${taskSchema.groups.map((grp) => `
        <div class="card">
          <div class="card-head" style="margin-bottom:10px;">
            <div>
              <div class="card-title">${escHtml(grp.name)}</div>
              ${grp.help ? `<div class="card-sub">${escHtml(grp.help)}</div>` : ''}
            </div>
          </div>
          <div class="field-grid">
            ${grp.fields.map((f) => `
              <div class="field-row ${highlightedSet.has(f.path) ? 'highlight' : ''}" data-row-path="${escHtml(f.path)}">
                <div>
                  <div class="field-label">${escHtml(f.name)}</div>
                  ${f.help ? `<div class="field-help">${escHtml(f.help)}</div>` : ''}
                </div>
                <div>${renderFieldControl(f)}</div>
              </div>`).join('')}
          </div>
        </div>`).join('')}
    `;
  }

  function getHitTaskMap() {
    const searchHits = searchQuery ? findSearchMatches(searchQuery) : null;
    const hitTaskMap = new Map();
    if (searchHits) {
      for (const h of searchHits) hitTaskMap.set(h.taskKey, new Set(h.matchedFields));
    }
    return hitTaskMap;
  }

  function renderTree(root, hitTaskMap, preserveScroll = true) {
    const treeEl = root.querySelector('#settings-tree');
    if (!treeEl) return;
    const prevTop = preserveScroll ? treeEl.scrollTop : 0;
    treeEl.innerHTML = buildNavHtml(hitTaskMap);
    if (preserveScroll) {
      treeEl.scrollTop = prevTop;
    }
    bindTreeEvents(root, treeEl);
  }

  function renderPanel(root, hitTaskMap, preserveScroll = false) {
    const panelEl = root.querySelector('#settings-panel');
    if (!panelEl) return;
    const prevTop = preserveScroll ? panelEl.scrollTop : 0;
    panelEl.innerHTML = buildPanelHtml(hitTaskMap);
    panelEl.scrollTop = preserveScroll ? prevTop : 0;
    bindPanelEvents(root, panelEl);
  }

  function syncTreeIndicators(root) {
    const treeEl = root.querySelector('#settings-tree');
    if (!treeEl) return;
    treeEl.querySelectorAll('[data-select-task]').forEach((btn) => {
      const key = btn.dataset.selectTask;
      btn.classList.toggle('active', key === activeTask);
      const dot = btn.querySelector('.task-dot');
      if (dot) {
        const enabled = isTaskEnabled(key);
        dot.classList.toggle('off', !enabled);
        dot.title = enabled ? '已启用' : '';
      }
    });
  }

  function render(options = {}) {
    const {
      preserveTreeScroll = true,
      preservePanelScroll = false,
      scrollActiveIntoView = false,
    } = options;
    const root = ctx.getViewport();
    if (!schema || !config) return;

    const hitTaskMap = getHitTaskMap();
    const existingTree = root.querySelector('#settings-tree');
    const existingPanel = root.querySelector('#settings-panel');

    if (!existingTree || !existingPanel) {
      root.innerHTML = `
        <div class="settings-layout">
          <div class="settings-nav">
            <div class="settings-search-box">
              <input id="settings-search" class="input-text" type="search" placeholder="搜索任务或选项 (如 侵蚀 / 心情 / 1080)..." value="${escHtml(searchQuery)}" />
            </div>
            <div class="settings-tree" id="settings-tree"></div>
          </div>
          <div class="settings-panel" id="settings-panel"></div>
        </div>
      `;
      bindSearchEvent(root);
      renderTree(root, hitTaskMap, false);
      renderPanel(root, hitTaskMap, false);
    } else {
      renderTree(root, hitTaskMap, preserveTreeScroll);
      renderPanel(root, hitTaskMap, preservePanelScroll);
    }

    if (scrollActiveIntoView) {
      const activeBtn = root.querySelector(`#settings-tree [data-select-task="${CSS.escape(activeTask)}"]`);
      if (activeBtn) {
        activeBtn.scrollIntoView({ block: 'nearest' });
      }
    }
  }

  function updateSaveBtn(root) {
    const btn = root.querySelector('#btn-save-config');
    if (!btn) return;
    const cnt = Object.keys(dirtyChanges).length;
    btn.disabled = cnt === 0;
    btn.textContent = cnt ? `💾 保存改动 (${cnt})` : '💾 保存改动';
  }

  async function saveChanges(root) {
    const keys = Object.keys(dirtyChanges);
    if (!keys.length) return;
    const payload = Object.assign({}, dirtyChanges);
    try {
      const res = await apiRequest(`/api/instances/${encodeURIComponent(ctx.getInstance())}/config`, {
        method: 'POST',
        body: JSON.stringify({ changes: payload }),
      });
      // Merge saved values (including save_callback side effects) into local config
      for (const [k, v] of Object.entries(res.saved || {})) {
        const [t, g, arg] = k.split('.');
        if (!config[t]) config[t] = {};
        if (!config[t][g]) config[t][g] = {};
        config[t][g][arg] = v;
        delete dirtyChanges[k];
      }
      if (res.invalid && res.invalid.length) {
        ctx.showToast(`部分字段校验未通过: ${res.invalid.join(', ')}`, 'error');
        res.invalid.forEach((p) => {
          const r = root.querySelector(`[data-row-path="${CSS.escape(p)}"]`);
          if (r) r.classList.add('invalid');
        });
      } else {
        ctx.showToast(`已保存 ${Object.keys(res.saved || {}).length} 项配置`, 'success');
        // Refresh only the panel & dot indicators so left tree scroll never bounces
        syncTreeIndicators(root);
        renderPanel(root, getHitTaskMap(), true);
      }
    } catch (err) {
      ctx.showToast(`保存配置失败: ${err.message}`, 'error');
    }
  }

  function bindSearchEvent(root) {
    const searchEl = root.querySelector('#settings-search');
    if (!searchEl) return;
    let composing = false;
    const applySearch = () => {
      searchQuery = searchEl.value.trim();
      const hits = searchQuery ? findSearchMatches(searchQuery) : null;
      if (hits && hits.length && !hits.some((h) => h.taskKey === activeTask)) {
        activeTask = hits[0].taskKey;
      }
      const hitTaskMap = getHitTaskMap();
      renderTree(root, hitTaskMap, false);
      renderPanel(root, hitTaskMap, false);
    };
    searchEl.addEventListener('compositionstart', () => {
      composing = true;
    });
    searchEl.addEventListener('compositionend', () => {
      composing = false;
      applySearch();
    });
    searchEl.addEventListener('input', () => {
      if (!composing) applySearch();
    });
  }

  function bindTreeEvents(root, treeEl) {
    treeEl.querySelectorAll('[data-select-task]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const nextTask = btn.dataset.selectTask;
        if (nextTask === activeTask && root.querySelector('#settings-panel')) return;
        activeTask = nextTask;
        // Update active highlight in-place and re-render ONLY the right panel; never rebuild or scroll-reset the left tree
        syncTreeIndicators(root);
        renderPanel(root, getHitTaskMap(), false);
      });
    });
  }

  function bindPanelEvents(root, panelEl) {
    panelEl.querySelectorAll('[data-path]').forEach((el) => {
      const path = el.dataset.path;
      const ftype = el.dataset.type;
      const evt = (ftype === 'checkbox' || ftype === 'select') ? 'change' : 'input';
      el.addEventListener(evt, () => {
        dirtyChanges[path] = ftype === 'checkbox' ? el.checked : el.value;
        updateSaveBtn(root);
      });
    });

    const saveBtn = panelEl.querySelector('#btn-save-config');
    if (saveBtn) {
      saveBtn.addEventListener('click', () => saveChanges(root));
    }

    const runNowBtn = panelEl.querySelector('#btn-run-task-now');
    if (runNowBtn) {
      runNowBtn.addEventListener('click', async () => {
        try {
          await apiRequest(`/api/instances/${encodeURIComponent(ctx.getInstance())}/tasks/${encodeURIComponent(activeTask)}/run-now`, {
            method: 'POST',
          });
          ctx.showToast(`已将 ${activeTask} 设为立即插队执行`, 'success');
          // Reload config quietly preserving both tree & panel scroll
          const cfgResp = await apiRequest(`/api/instances/${encodeURIComponent(ctx.getInstance())}/config`);
          config = cfgResp.config || config;
          syncTreeIndicators(root);
          renderPanel(root, getHitTaskMap(), true);
        } catch (err) {
          ctx.showToast(`插队失败: ${err.message}`, 'error');
        }
      });
    }
  }

  return {
    mount(params) {
      loadAll(params && params.task).then(() => {
        if (params && params.task) {
          const activeBtn = ctx.getViewport().querySelector(`#settings-tree [data-select-task="${CSS.escape(activeTask)}"]`);
          if (activeBtn) activeBtn.scrollIntoView({ block: 'nearest' });
        }
      });
    },
    unmount() {},
  };
}
