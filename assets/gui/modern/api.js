let authKey = localStorage.getItem('alas_api_key') || '';

export function setAuthKey(key) {
  authKey = key || '';
  if (authKey) {
    localStorage.setItem('alas_api_key', authKey);
  } else {
    localStorage.removeItem('alas_api_key');
  }
}

export function getAuthKey() {
  return authKey;
}

export async function apiRequest(url, options = {}) {
  const headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
  if (authKey) {
    headers['X-Alas-Key'] = authKey;
  }
  const resp = await fetch(url, Object.assign({}, options, { headers }));
  let data = null;
  try {
    data = await resp.json();
  } catch (_) {
    data = null;
  }
  if (!resp.ok) {
    const err = new Error((data && data.error) || `HTTP ${resp.status}`);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}

export function createLogSocket(instanceName, { onMessage, onStatus }) {
  let ws = null;
  let closedByClient = false;
  let retryDelay = 800;
  let timer = null;

  function connect() {
    if (closedByClient) return;
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const qs = authKey ? `?key=${encodeURIComponent(authKey)}` : '';
    const wsUrl = `${proto}//${location.host}/api/ws/logs/${encodeURIComponent(instanceName)}${qs}`;
    onStatus && onStatus('connecting');
    try {
      ws = new WebSocket(wsUrl);
    } catch (_) {
      scheduleReconnect();
      return;
    }

    ws.onopen = () => {
      retryDelay = 800;
      onStatus && onStatus('connected');
    };
    ws.onmessage = (ev) => {
      try {
        const payload = JSON.parse(ev.data);
        onMessage && onMessage(payload);
      } catch (_) {}
    };
    ws.onclose = () => {
      onStatus && onStatus('disconnected');
      if (!closedByClient) {
        scheduleReconnect();
      }
    };
    ws.onerror = () => {
      try { ws && ws.close(); } catch (_) {}
    };
  }

  function scheduleReconnect() {
    if (closedByClient) return;
    clearTimeout(timer);
    timer = setTimeout(() => {
      retryDelay = Math.min(5000, Math.round(retryDelay * 1.5));
      connect();
    }, retryDelay);
  }

  connect();

  return {
    close() {
      closedByClient = true;
      clearTimeout(timer);
      if (ws) {
        try { ws.close(); } catch (_) {}
        ws = null;
      }
    },
  };
}

export function escHtml(str) {
  return String(str == null ? '' : str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function formatBytes(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  if (b < 1024 * 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
  return `${(b / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function formatNum(num) {
  if (num === null || num === undefined) return '--';
  const n = Number(num);
  if (Number.isNaN(n)) return '--';
  if (n >= 100000) return `${(n / 10000).toFixed(1)}w`;
  return n.toLocaleString('en-US');
}
