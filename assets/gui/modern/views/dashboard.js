import { apiRequest, escHtml, formatBytes, formatNum } from '../api.js?v=6';

export function createDashboardView(ctx) {
  let pollTimer = null;
  let lastData = null;

  async function refresh(silent = false) {
    try {
      const data = await apiRequest(`/api/instances/${encodeURIComponent(ctx.getInstance())}/dashboard`);
      lastData = data;
      ctx.syncTopbarState(data.state, data.alive);
      render(data);
    } catch (err) {
      if (!silent) {
        ctx.showToast(`加载看板失败: ${err.message}`, 'error');
      }
    }
  }

  function renderChart(hourlyBattles, hourlyTasks) {
    const nowHour = new Date().getHours();
    const totals = hourlyBattles.map((b, i) => b + (hourlyTasks[i] || 0));
    const maxVal = Math.max(4, ...totals);
    return totals
      .map((tot, h) => {
        const b = hourlyBattles[h] || 0;
        const t = hourlyTasks[h] || 0;
        const hPct = tot > 0 ? Math.max(8, Math.round((tot / maxVal) * 100)) : 0;
        const cPct = tot > 0 ? Math.round((b / tot) * 100) : 0;
        const nowCls = h === nowHour ? ' now' : '';
        const lbl = h % 3 === 0 ? String(h).padStart(2, '0') : '';
        const title = `${String(h).padStart(2, '0')}:00 | 战斗 ${b} 场 · 任务 ${t} 次`;
        return `
          <div class="bar-col${nowCls}" title="${escHtml(title)}">
            <div class="bar-track">
              <div class="bar-fill${tot ? '' : ' empty'}" style="height:${hPct}%">
                <div class="bar-combat" style="height:${cPct}%"></div>
              </div>
            </div>
            <span class="bar-lbl">${lbl}</span>
          </div>`;
      })
      .join('');
  }

  function render(d) {
    const root = ctx.getViewport();
    const prevScroll = root.scrollTop;
    const m = d.metrics || {};
    const sw = d.switches || {};
    const emu = d.emulator || {};
    const st = d.storage || {};
    const tasks = d.tasks || { running: [], pending: [], waiting: [] };

    const apStr = m.latest_ap_current != null
      ? `${m.latest_ap_current} / ${m.latest_ap_total}`
      : '--';
    const healthCls = m.errors_count > 0 ? 'kpi-rose' : (m.warnings_count > 5 ? 'kpi-amber' : 'kpi-emerald');
    const healthVal = m.errors_count > 0 ? `${m.errors_count} 异常` : (m.warnings_count > 0 ? `${m.warnings_count} 告警` : '健康');
    const healthSub = `日志 ${st.log_files || 0} 份 · 异常 ${st.error_dirs || 0} 份 (${formatBytes(st.total_bytes)})`;

    const latestErr = d.latest_error;
    const errorBannerHtml = latestErr
      ? `<div class="alert-banner">
          ${latestErr.thumbnail ? `<img class="alert-thumb" data-lightbox="${escHtml(latestErr.thumbnail)}" data-title="${escHtml(latestErr.error_type + ' · ' + latestErr.time)}" src="${escHtml(latestErr.thumbnail)}" alt="error"/>` : ''}
          <div class="alert-body">
            <div class="alert-title">最近异常现场 · ${escHtml(latestErr.error_type)} (${escHtml(latestErr.time)})</div>
            <div class="alert-desc">${escHtml(latestErr.summary)}</div>
          </div>
          <button class="btn btn-ghost btn-sm" data-action="goto-errors">查看异常详情</button>
        </div>`
      : '';

    const moraleHtml = (d.morale && d.morale.length)
      ? `<div class="morale-grid">
          ${d.morale.map((fl) => `
            <div class="morale-item">
              <div class="morale-top">
                <strong style="font-size:13px;color:var(--text-strong);">${escHtml(fl.title)} · ${escHtml(fl.fleet_label)}</strong>
                <span class="chip ${fl.tier === 'bonus' ? 'chip-emerald' : fl.tier === 'low' ? 'chip-rose' : 'chip-accent'}">${escHtml(fl.tier_label)}</span>
              </div>
              <div style="display:flex;align-items:baseline;justify-content:space-between;">
                <span style="font-size:19px;font-weight:700;color:var(--text-strong);">${fl.value} <span style="font-size:12px;color:var(--muted);font-weight:500;">/ ${fl.max}</span></span>
                <span style="font-size:11.5px;color:var(--muted);">+${fl.rate}/h · ${fl.recover_mode === 'not_in_dormitory' ? '船坞' : fl.recover_mode === 'dormitory_floor_2' ? '后宅二楼' : '后宅一楼'}</span>
              </div>
              <div class="morale-bar"><div class="morale-bar-fill morale-${escHtml(fl.tier)}" style="width:${Math.round(fl.pct)}%"></div></div>
              <div style="display:flex;justify-content:flex-end;">
                <button class="btn btn-ghost btn-xs" data-calibrate-task="${escHtml(fl.task_key)}" data-calibrate-fleet="${fl.fleet_idx}" data-calibrate-val="${fl.value}" data-calibrate-max="${fl.max}" data-calibrate-label="${escHtml(fl.title + ' ' + fl.fleet_label)}">✎ 校准心情</button>
              </div>
            </div>`).join('')}
        </div>`
      : `<div class="empty-state">当前未启用主线/活动出击任务，暂无舰队心情追踪。</div>`;

    const allQueueRows = [
      ...tasks.running.map((t) => ({ ...t, kind: 'running', badge: '运行中', chip: 'chip-emerald' })),
      ...tasks.pending.slice(0, 6).map((t) => ({ ...t, kind: 'pending', badge: '排队中', chip: 'chip-accent' })),
      ...tasks.waiting.slice(0, 6).map((t) => ({ ...t, kind: 'waiting', badge: t.countdown, chip: '' })),
    ];
    const queueHtml = allQueueRows.length
      ? allQueueRows.map((row) => `
          <div class="queue-row">
            <div class="queue-left">
              <span class="chip ${row.chip}">${escHtml(row.badge)}</span>
              <div>
                <div class="queue-name">${escHtml(row.name)}</div>
                <div class="queue-meta">${escHtml(row.next_run)}</div>
              </div>
            </div>
            <div style="display:flex;gap:5px;">
              ${row.kind !== 'running' ? `<button class="btn btn-ghost btn-xs" data-run-now="${escHtml(row.command)}" title="将该任务设为立即执行">⚡ 插队</button>` : ''}
              <button class="btn btn-ghost btn-xs" data-goto-task="${escHtml(row.command)}" title="跳转到此任务配置">⚙</button>
            </div>
          </div>`).join('')
      : `<div class="empty-state">当前调度队列为空，请在「任务与设置」中启用任务。</div>`;

    const eventsHtml = (m.recent_events && m.recent_events.length)
      ? m.recent_events.map((ev) => `
          <div class="event-row">
            <span class="event-time">${escHtml(ev.time)}</span>
            <span class="chip ${ev.kind === 'danger' ? 'chip-rose' : ev.kind === 'akashi' ? 'chip-emerald' : ev.kind === 'success' ? 'chip-accent' : ''}">${escHtml(ev.badge)}</span>
            <span class="event-text" title="${escHtml(ev.text)}">${escHtml(ev.text)}</span>
          </div>`).join('')
      : `<div class="empty-state">今日暂无关键事件记录</div>`;

    const quoteText = ctx.getHatsuzukiQuote
      ? ctx.getHatsuzukiQuote()
      : '「指挥官～快跟上啦，一起走过这座桥，缘分就会持续一辈子呢～」';

    root.innerHTML = `
      <div class="oath-hero-banner">
        <img class="oath-hero-art" src="/modern/assets/hatsuzuki_banner.jpg?v=4" alt="" aria-hidden="true" />
        <div class="oath-hero-scrim" aria-hidden="true"></div>
        <div class="snow-layer" aria-hidden="true">
          <span class="snow-flake"></span>
          <span class="snow-flake"></span>
          <span class="snow-flake"></span>
          <span class="snow-flake"></span>
          <span class="snow-flake"></span>
          <span class="snow-flake"></span>
        </div>
        <div class="oath-hero-content">
          <div class="oath-hero-tags">
            <span class="oath-hero-stamp">初月 · 誓约</span>
            <span class="oath-hero-subtag">红桥映雪 · 结缘恋桥</span>
            <span class="oath-hero-hint">点击台词可切换 ♪</span>
          </div>
          <h2 class="oath-hero-title">指挥官，欢迎回到红桥之畔</h2>
          <button type="button" id="oath-hero-quote" class="oath-hero-quote-btn" title="点击切换初月的誓约台词">${escHtml(quoteText)}</button>
        </div>
      </div>

      <div class="quick-bar">
        <span class="chip chip-accent">${escHtml(emu.name || emu.serial)} · ${escHtml(emu.screen_size)}</span>
        <span class="chip">${escHtml(emu.screenshot_method)} / ${escHtml(emu.control_method)}</span>
        <button class="toggle-chip ${sw.high_res_scaling ? 'on' : ''}" data-toggle-path="Alas.Emulator.HighResScaling" data-toggle-val="${sw.high_res_scaling ? '0' : '1'}">
          <span class="toggle-dot"></span>1080p 自适应: ${sw.high_res_scaling ? '开' : '关'}
        </button>
        <button class="toggle-chip ${sw.permanent_cl1 ? 'on' : ''}" data-toggle-path="OpsiHazard1Leveling.OpsiHazard1Leveling.PermanentLeveling" data-toggle-val="${sw.permanent_cl1 ? '0' : '1'}">
          <span class="toggle-dot"></span>无限侵蚀1双循环: ${sw.permanent_cl1 ? '开' : '关'}
        </button>
        <button class="toggle-chip ${sw.akashi_scan ? 'on' : ''}" data-toggle-path="OpsiGeneral.OpsiGeneral.DoRandomMapEvent" data-toggle-val="${sw.akashi_scan ? '0' : '1'}">
          <span class="toggle-dot"></span>绿猫扫描: ${sw.akashi_scan ? '开' : '关'}
        </button>
        <div style="flex:1"></div>
        <button class="btn btn-ghost btn-sm" data-action="test-notify" title="发送一条测试 Windows 桌面通知">🔔 测试提醒</button>
        <button class="btn btn-ghost btn-sm" data-action="cleanup-logs" title="清理 14 天前日志与多余错误截图">🧹 清理日志</button>
        <button class="btn btn-ghost btn-sm" data-action="refresh">刷新</button>
      </div>

      ${errorBannerHtml}

      <div class="kpi-grid">
        <div class="kpi-card kpi-sky">
          <div class="kpi-label">今日战斗 / 石油</div>
          <div class="kpi-val">${m.battles_today || 0} <span class="kpi-unit">战</span></div>
          <div class="kpi-foot">已调度 ${m.tasks_started || 0} 次 · 石油 ${formatNum(m.latest_oil)}</div>
        </div>
        <div class="kpi-card kpi-indigo">
          <div class="kpi-label">大世界行动力 / 黄币</div>
          <div class="kpi-val">${escHtml(apStr)}</div>
          <div class="kpi-foot">黄币 ${formatNum(m.latest_yellow_coins)} · 紫币 ${formatNum(m.latest_purple_coins)}</div>
        </div>
        <div class="kpi-card kpi-emerald">
          <div class="kpi-label">绿猫识别 / 侵蚀1</div>
          <div class="kpi-val">${m.akashi_hits || 0} <span class="kpi-unit">次绿猫</span></div>
          <div class="kpi-foot">侵蚀1 ${m.cl1_runs || 0} 轮 · 科研领取 ${m.research_claimed || 0} 项</div>
        </div>
        <div class="kpi-card ${healthCls}">
          <div class="kpi-label">运行健康度 & 存储</div>
          <div class="kpi-val">${escHtml(healthVal)}</div>
          <div class="kpi-foot">${escHtml(healthSub)}</div>
        </div>
      </div>

      <div class="dash-grid">
        <div class="dash-col">
          <div class="card">
            <div class="card-head">
              <div>
                <div class="card-title">24 小时活跃脉搏</div>
                <div class="card-sub">朱红为战斗场次 · 霜蓝为任务调度（刷新于 ${escHtml((d.now || '').slice(11))}）</div>
              </div>
              <span class="chip">${m.is_today ? '今日数据' : `最近 ${escHtml((m.log_date || '').slice(5))}`}</span>
            </div>
            <div class="chart-box">${renderChart(m.hourly_battles || new Array(24).fill(0), m.hourly_tasks || new Array(24).fill(0))}</div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <div class="card-title">舰队心情实时监测</div>
                <div class="card-sub">已按后宅/船坞上限（150 / 119）精准推算，支持一键校准</div>
              </div>
            </div>
            ${moraleHtml}
          </div>
        </div>

        <div class="dash-col">
          <div class="card">
            <div class="card-head">
              <div>
                <div class="card-title">调度队列快照</div>
                <div class="card-sub">运行 ${tasks.running.length} · 排队 ${tasks.pending.length} · 等待 ${tasks.waiting.length}</div>
              </div>
            </div>
            <div class="list-stack">${queueHtml}</div>
          </div>

          <div class="card">
            <div class="card-head">
              <div>
                <div class="card-title">关键运行动态</div>
                <div class="card-sub">自动提炼任务、绿猫、科研与异常记录</div>
              </div>
              <button class="btn btn-ghost btn-xs" data-action="goto-console">打开完整日志</button>
            </div>
            <div class="list-stack">${eventsHtml}</div>
          </div>
        </div>
      </div>
    `;

    bindEvents(root);
    root.scrollTop = prevScroll;
  }

  function bindEvents(root) {
    const heroQuoteBtn = root.querySelector('#oath-hero-quote');
    if (heroQuoteBtn && ctx.nextHatsuzukiQuote) {
      heroQuoteBtn.addEventListener('click', () => {
        ctx.nextHatsuzukiQuote();
      });
    }
    root.querySelectorAll('[data-lightbox]').forEach((img) => {
      img.addEventListener('click', () => ctx.openLightbox(img.dataset.lightbox, img.dataset.title));
    });
    root.querySelectorAll('[data-toggle-path]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const path = btn.dataset.togglePath;
        const nextVal = btn.dataset.toggleVal === '1';
        try {
          await apiRequest(`/api/instances/${encodeURIComponent(ctx.getInstance())}/config`, {
            method: 'POST',
            body: JSON.stringify({ changes: { [path]: nextVal } }),
          });
          ctx.showToast(`已切换为 ${nextVal ? '开启' : '关闭'}`, 'success');
          refresh(true);
        } catch (err) {
          ctx.showToast(`保存失败: ${err.message}`, 'error');
        }
      });
    });
    root.querySelectorAll('[data-run-now]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const task = btn.dataset.runNow;
        try {
          await apiRequest(`/api/instances/${encodeURIComponent(ctx.getInstance())}/tasks/${encodeURIComponent(task)}/run-now`, {
            method: 'POST',
          });
          ctx.showToast(`已将 ${task} 置顶插队执行`, 'success');
          refresh(true);
        } catch (err) {
          ctx.showToast(`插队失败: ${err.message}`, 'error');
        }
      });
    });
    root.querySelectorAll('[data-goto-task]').forEach((btn) => {
      btn.addEventListener('click', () => ctx.navigate('settings', { task: btn.dataset.gotoTask }));
    });
    root.querySelectorAll('[data-calibrate-task]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const task = btn.dataset.calibrateTask;
        const fleet = Number(btn.dataset.calibrateFleet);
        const curVal = Number(btn.dataset.calibrateVal);
        const maxVal = Number(btn.dataset.calibrateMax);
        const label = btn.dataset.calibrateLabel;
        ctx.openDialog({
          title: `校准心情 · ${label}`,
          bodyHtml: `
            <div style="font-size:12.5px;color:var(--muted);">当前上限为 <strong>${maxVal}</strong>（船坞 119 / 后宅 150），请输入游戏内当前实际心情值：</div>
            <input id="dlg-morale-val" class="input-text" type="number" min="0" max="${maxVal}" value="${curVal}" />
            <div class="pill-row">
              <button type="button" class="btn btn-ghost btn-xs" data-preset="${maxVal}">满值 ${maxVal}</button>
              <button type="button" class="btn btn-ghost btn-xs" data-preset="119">119 (船坞满)</button>
              <button type="button" class="btn btn-ghost btn-xs" data-preset="80">80</button>
              <button type="button" class="btn btn-ghost btn-xs" data-preset="40">40 (绿脸底)</button>
              <button type="button" class="btn btn-ghost btn-xs" data-preset="0">0 (红脸)</button>
            </div>`,
          onMount(bodyEl) {
            const inp = bodyEl.querySelector('#dlg-morale-val');
            bodyEl.querySelectorAll('[data-preset]').forEach((p) => {
              p.addEventListener('click', () => {
                inp.value = Math.min(maxVal, Number(p.dataset.preset));
              });
            });
          },
          confirmText: '保存校准',
          async onConfirm(bodyEl) {
            const val = Number(bodyEl.querySelector('#dlg-morale-val').value);
            await apiRequest(`/api/instances/${encodeURIComponent(ctx.getInstance())}/morale`, {
              method: 'POST',
              body: JSON.stringify({ task, fleet, value: val }),
            });
            ctx.showToast(`心情已校准为 ${val}`, 'success');
            refresh(true);
          },
        });
      });
    });

    const mapActions = {
      'goto-errors': () => ctx.navigate('errors'),
      'goto-console': () => ctx.navigate('console'),
      'refresh': () => refresh(false),
      'test-notify': async () => {
        try {
          await apiRequest('/api/notify/test', { method: 'POST' });
          ctx.showToast('已发送 Windows 桌面测试弹窗，请看右下角通知', 'info');
        } catch (err) {
          ctx.showToast(`测试通知失败: ${err.message}`, 'error');
        }
      },
      'cleanup-logs': async () => {
        try {
          const res = await apiRequest('/api/logs/cleanup', { method: 'POST', body: JSON.stringify({}) });
          ctx.showToast(`清理完成：删除 ${res.deleted_logs} 份旧日志、${res.deleted_errors} 份异常，释放 ${formatBytes(res.freed_bytes)}`, 'success');
          refresh(true);
        } catch (err) {
          ctx.showToast(`清理失败: ${err.message}`, 'error');
        }
      },
    };
    root.querySelectorAll('[data-action]').forEach((btn) => {
      const fn = mapActions[btn.dataset.action];
      if (fn) btn.addEventListener('click', fn);
    });
  }

  return {
    mount() {
      const root = ctx.getViewport();
      root.scrollTop = 0;
      root.innerHTML = '<div class="empty-state">加载指挥看板中...</div>';
      refresh(false);
      pollTimer = setInterval(() => refresh(true), 5000);
    },
    unmount() {
      clearInterval(pollTimer);
      pollTimer = null;
    },
    refresh,
  };
}
