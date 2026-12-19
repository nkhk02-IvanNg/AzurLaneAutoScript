import { apiRequest, escHtml } from '../api.js?v=4';

export function createUpdaterView(ctx) {
  let data = null;

  async function refresh() {
    const root = ctx.getViewport();
    root.innerHTML = '<div class="empty-state">正在读取 Git 同步与更新状态...</div>';
    try {
      data = await apiRequest('/api/updater');
      render();
    } catch (err) {
      root.innerHTML = `<div class="empty-state">加载更新信息失败: ${escHtml(err.message)}</div>`;
    }
  }

  function render() {
    const root = ctx.getViewport();
    if (!data) return;

    const head = data.head || {};
    const behindOrigin = Number(data.behind_origin || 0);
    const aheadOrigin = Number(data.ahead_origin || 0);
    const behindUp = data.behind_upstream;

    const originChip = behindOrigin > 0
      ? `<span class="chip chip-amber">远端有 ${behindOrigin} 个新提交可更新</span>`
      : aheadOrigin > 0
        ? `<span class="chip chip-accent">本地领先 origin ${aheadOrigin} 个提交</span>`
        : `<span class="chip chip-emerald">已与个人 Fork 仓库同步</span>`;

    const upstreamChip = behindUp === null || behindUp === undefined
      ? `<span class="chip">上游自动同步由 GitHub Actions 每 4 小时运行</span>`
      : behindUp === 0
        ? `<span class="chip chip-emerald">已包含上游最新提交 (${escHtml(data.upstream_sha || '')})</span>`
        : `<span class="chip chip-amber">距本地缓存上游落后 ${behindUp} 个提交（Actions 将自动合并）</span>`;

    const commitsHtml = (data.recent_commits || []).map((c) => `
      <div class="queue-row">
        <div class="queue-left" style="min-width:0;">
          <span class="chip chip-accent" style="font-family:Consolas,monospace;">${escHtml(c.sha)}</span>
          <div style="min-width:0;">
            <div class="queue-name" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escHtml(c.message)}</div>
            <div class="queue-meta">${escHtml(c.author)} · ${escHtml(c.time)}</div>
          </div>
        </div>
      </div>`).join('');

    root.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:14px;max-width:960px;">
        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">版本与上游同步状态</div>
              <div class="card-sub">仓库：${escHtml(data.repository || '--')} · 分支：${escHtml(data.branch || 'master')}</div>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button id="btn-check-upd" class="btn btn-ghost btn-sm">🔍 检查更新</button>
              <button id="btn-apply-upd" class="btn btn-primary btn-sm">⬇ 立即拉取更新</button>
              <button id="btn-reload-webui" class="btn btn-ghost btn-sm" title="无需关闭 Alas.exe，直接热重启 Web 服务以加载新代码">♻ 热重启核心</button>
            </div>
          </div>
          <div class="pill-row" style="margin-bottom:10px;">
            <span class="chip chip-accent" style="font-family:Consolas,monospace;">HEAD ${escHtml(head.sha || '--')}</span>
            ${originChip}
            ${upstreamChip}
          </div>
          <div style="font-size:12.5px;color:var(--muted);">
            当前提交：${escHtml(head.message || '--')}（${escHtml(head.time || '')}）<br/>
            上游同步冲突保护已启用：如果 GitHub Actions 合并官方 <code>LmeSzinc/AzurLaneAutoScript</code> 遇到代码冲突，会自动在你的 GitHub 仓库创建 <code>[Sync Alert]</code> Issue 提醒你处理。
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <div>
              <div class="card-title">最近提交记录</div>
              <div class="card-sub">本地分支最近 8 条变更</div>
            </div>
            <button id="btn-refresh-upd" class="btn btn-ghost btn-xs">刷新</button>
          </div>
          <div class="list-stack">${commitsHtml || '<div class="empty-state">无提交历史</div>'}</div>
        </div>

        <div class="card">
          <div class="card-title" style="margin-bottom:6px;">桌面端快捷技巧</div>
          <div style="font-size:12.5px;color:var(--muted);line-height:1.8;">
            • <strong>后台托盘挂机</strong>：点击窗口最右上角的 <strong>↓（向下箭头）</strong> 按钮，即可把窗口隐藏到 Windows 任务栏右下角系统托盘，不占任务栏空间。<br/>
            • <strong>半夜异常通知</strong>：当脚本触发 <code>RequestHumanTakeover</code> 或崩溃退出时，会自动发送 Windows 原生桌面右下角弹窗提醒。<br/>
            • <strong>经典界面兜底</strong>：右上角随时可以点「经典界面」切回原版 PyWebIO（<code>/legacy/</code>），两套界面共用同一份配置与调度进程。
          </div>
        </div>
      </div>
    `;

    root.querySelector('#btn-refresh-upd').addEventListener('click', refresh);
    root.querySelector('#btn-check-upd').addEventListener('click', async () => {
      try {
        await apiRequest('/api/updater/check', { method: 'POST' });
        ctx.showToast('已在后台向 GitHub 检查更新，稍候自动刷新...', 'info');
        setTimeout(refresh, 2500);
      } catch (err) {
        ctx.showToast(`检查失败: ${err.message}`, 'error');
      }
    });
    root.querySelector('#btn-apply-upd').addEventListener('click', async () => {
      try {
        await apiRequest('/api/updater/apply', { method: 'POST' });
        ctx.showToast('已开始执行更新，更新完成后服务会自动重载', 'info');
      } catch (err) {
        ctx.showToast(`触发更新失败: ${err.message}`, 'error');
      }
    });
    root.querySelector('#btn-reload-webui').addEventListener('click', async () => {
      try {
        await apiRequest('/api/system/reload', { method: 'POST' });
        ctx.showToast('正在热重启 WebUI 服务，3 秒后自动重连...', 'info');
        setTimeout(() => location.reload(), 3200);
      } catch (err) {
        ctx.showToast(err.message, 'error');
      }
    });
  }

  return {
    mount() {
      refresh();
    },
    unmount() {},
  };
}
