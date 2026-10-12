(function () {
  'use strict';
  const TAB_KEY = 'codex.cooperate.tab.v1';
  const TAB_HEADER = 'X-Codex-Cooperate-Tab';
  const REQUEST_HEADER = 'X-Codex-Cooperate-Request';
  const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
  const CID = /^[0-9a-f]{48}$/;
  const ROUTES = new Set(['/__pdd_agent_status', '/__pdd_agent_query', '/__pdd_agent_result']);
  const STATUS_PATH = '/__codex_cooperate/status';
  const RESET_PATH = '/__codex_cooperate/reset';

  function humanMessage(value, fallback) {
    if (typeof value !== 'string' || value.length > 500) return fallback;
    const text = value.trim().replace(/\s+/g, ' ');
    if (!text || !/[\u3400-\u9fff]/.test(text) || /[{}]|```|<\/?[a-z][^>]*>|Traceback|https?:\/\/|[a-z]:\\/i.test(text)) return fallback;
    return text.slice(0, 240);
  }

  function targetRoute(input, init, origin) {
    try {
      const url = new URL(typeof input === 'string' || input instanceof URL ? String(input) : input.url, origin);
      if (url.origin !== origin || !ROUTES.has(url.pathname)) return null;
      return {path: url.pathname, method: String(init && init.method || input && input.method || 'GET').toUpperCase()};
    } catch (_) { return null; }
  }

  function bannerCopy(state) {
    if (state.identityError) return '协作标识暂不可用，请刷新此联调页面。';
    if (state.resetting) return '正在清空旧协作等待，新消息会在确认后接入。';
    if (state.resetBlocked) return '旧协作等待尚未确认清空，请再次点“新对话”后发送。';
    if (state.online === false) return '接手暂离线 · ' + humanMessage(state.connectionMessage, '当前 Codex 尚未接手，请保持本次联调对话并稍后再发送。');
    if (state.online !== true) return humanMessage(state.connectionMessage, '正在检查当前 Codex 的临时接手状态…');
    if (state.phase === 'waiting') return '接手等待 · ' + humanMessage(state.progressMessage, '当前 Codex 正在领取并核对你的问题。');
    if (state.phase === 'failed') return humanMessage(state.progressMessage, '本次协作回复尚未取得，请保留输入并重新核对。');
    if (state.phase === 'completed') return '本次回复已送达，你可以继续确认或提出调整。仅本次联调会话可用。';
    return '临时联调在线 · 你发送后由当前 Codex 接手，原网站和采集进度保持运行。';
  }

  function createClient(win) {
    const doc = win.document, originalFetch = win.fetch, nativeFetch = (...args) => originalFetch.apply(win, args), origin = win.location.origin;
    const state = {tabId: null, conversationId: null, requestId: null, epoch: 0, online: null, phase: 'idle', connectionMessage: '', progressMessage: '', resetting: false, resetBlocked: false, identityError: false};
    const requestIds = new WeakMap(), banners = new WeakMap();
    let alive = false, pollTimer = null, statusController = null, observer = null, domScheduled = false, resetPromise = null;
    const randomUUID = () => {
      if (typeof win.crypto.randomUUID === 'function') return win.crypto.randomUUID();
      const bytes = new Uint8Array(16);win.crypto.getRandomValues(bytes);bytes[6] = (bytes[6] & 15) | 64;bytes[8] = (bytes[8] & 63) | 128;
      const hex = Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('');
      return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    };
    try {
      const saved = win.sessionStorage.getItem(TAB_KEY);
      state.tabId = UUID.test(saved || '') ? saved : randomUUID();
      if (!UUID.test(state.tabId)) throw new Error('Invalid tab identifier');
      win.sessionStorage.setItem(TAB_KEY, state.tabId);
    } catch (_) {
      // Storage restrictions must not turn into cross-tab identity reuse.
      try { state.tabId = randomUUID();if (!UUID.test(state.tabId)) throw new Error('Invalid tab identifier'); }
      catch (_) { state.identityError = true; }
    }

    function mountBanner() {
      if (!alive) return;
      for (const heading of doc.querySelectorAll('.agent-chat-workspace .agent-chat-heading')) {
        const label = heading.querySelector('strong');
        if (label && label.textContent !== '当前 Codex · 协作联调') label.textContent = '当前 Codex · 协作联调';
        let banner = banners.get(heading);
        if (!banner || !banner.isConnected) {
          banner = doc.createElement('aside');banner.className = 'codex-cooperate-banner';banner.setAttribute('role', 'status');banner.setAttribute('aria-live', 'polite');
          heading.insertAdjacentElement('afterend', banner);banners.set(heading, banner);
        }
        const copy = bannerCopy(state);if (banner.textContent !== copy) banner.textContent = copy;
        const phase = state.online === false || state.resetBlocked || state.identityError ? 'offline' : state.phase;
        if (banner.getAttribute('data-phase') !== phase) banner.setAttribute('data-phase', phase);
      }
    }
    function scheduleDOM() {
      if (!alive || domScheduled) return;domScheduled = true;
      Promise.resolve().then(() => {domScheduled = false;mountBanner();});
    }
    function observeMetadata(response, atEpoch, route) {
      if (!response || typeof response.clone !== 'function') return;
      let copy;try { copy = response.clone(); } catch (_) { return; }
      // Only these four public metadata fields are retained. Answers, operation
      // bodies, authentication and other requests are never copied into a queue.
      copy.json().then(data => {
        if (!alive || atEpoch !== state.epoch || !data || typeof data !== 'object' || Array.isArray(data)) return;
        if (CID.test(data.conversation_id || '')) state.conversationId = data.conversation_id;
        if (CID.test(data.request_id || '')) state.requestId = data.request_id;
        if (route.path !== '/__pdd_agent_status') {
          if (data.status === 'running') state.phase = 'waiting';
          else if (data.status === 'completed') state.phase = 'completed';
          else if (['failed', 'unavailable', 'cancelled'].includes(data.status)) state.phase = 'failed';
          state.progressMessage = humanMessage(data.message, '');scheduleDOM();
        }
      }).catch(() => {});
    }

    function operationUUID(input, init, route, headers) {
      const supplied = headers.get(REQUEST_HEADER);if (UUID.test(supplied || '')) return supplied;
      const owner = init && typeof init === 'object' ? init : input && typeof input === 'object' ? input : null;
      const body = init && Object.hasOwn(init, 'body') ? init.body : null;
      const previous = owner && requestIds.get(owner);
      if (previous && previous.body === body && previous.path === route.path && previous.method === route.method) return previous.id;
      const id = randomUUID();if (!UUID.test(id)) throw new Error('协作请求标识暂不可用，请保留输入并刷新。');
      if (owner) requestIds.set(owner, {id, body, path: route.path, method: route.method});
      return id;
    }

    async function wrappedFetch(input, init) {
      const route = targetRoute(input, init, origin);
      if (!route || !alive) return nativeFetch(input, init);
      if (!state.tabId) throw new Error('协作标识暂不可用，请保留输入并刷新联调页面。');
      if (route.path === '/__pdd_agent_query' && route.method === 'POST') {
        const pendingReset = resetPromise;
        if (pendingReset && !await pendingReset || state.resetBlocked) throw new Error('新对话尚未与协作端确认，请稍后再次点“新对话”；当前问题已保留。');
      }
      const headers = new win.Headers(init && init.headers || input && input.headers);
      headers.set(TAB_HEADER, state.tabId);
      if (route.path === '/__pdd_agent_query' && route.method === 'POST') headers.set(REQUEST_HEADER, operationUUID(input, init, route, headers));
      const atEpoch = state.epoch;
      const response = await nativeFetch(input, {...init, headers});
      observeMetadata(response, atEpoch, route);return response;
    }

    async function resetSession() {
      if (!alive || !state.tabId) return false;
      const oldConversation = state.conversationId, earlierReset = resetPromise;
      state.epoch += 1;state.conversationId = null;state.requestId = null;state.phase = 'idle';state.progressMessage = '';state.resetting = true;state.resetBlocked = false;scheduleDOM();
      const task = (async () => {
        if (earlierReset) await earlierReset;
        const controller = new win.AbortController();let timeout;
        try {
          const stop = new Promise((_, reject) => {timeout = win.setTimeout(() => {controller.abort();reject(new Error('Reset timeout'));}, 5000);});
          const read = nativeFetch(RESET_PATH, {method: 'POST',credentials: 'same-origin',cache: 'no-store',keepalive: true,signal: controller.signal,headers: {'Accept': 'application/json','Content-Type': 'application/json',[TAB_HEADER]: state.tabId},body: JSON.stringify(oldConversation ? {conversation_id: oldConversation} : {})}).then(async response => {
            if (!response.ok) throw new Error('Reset unconfirmed');
            const acknowledgement = await response.json();
            if (!acknowledgement || !['completed', 'ok'].includes(acknowledgement.status)) throw new Error('Reset unconfirmed');
            return true;
          });
          return await Promise.race([stop, read]);
        } catch (_) { return false; }
        finally { win.clearTimeout(timeout); }
      })();
      resetPromise = task;
      const success = await task;
      if (resetPromise === task) {resetPromise = null;state.resetting = false;state.resetBlocked = !success;scheduleDOM();}
      return success;
    }
    function captureReset(event) {
      if (event.isTrusted === false) return;
      const button = event.target && event.target.closest && event.target.closest('button');
      if (!button || !button.closest('.pdd-agent-search')) return;
      if (!['新对话', '清空查询'].includes(button.textContent.trim())) return;
      // Dispatch before React clears its conversation state. No click or form
      // is simulated, prevented or resent; original confirmation stays intact.
      resetSession();
    }

    async function readStatus() {
      if (!alive) return;
      if (doc.visibilityState === 'hidden') {pollTimer = win.setTimeout(readStatus, 5000);return;}
      const controller = new win.AbortController();statusController = controller;let timeout;
      try {
        const stop = new Promise((_, reject) => {timeout = win.setTimeout(() => {controller.abort();reject(new Error('Status timeout'));}, 8000);});
        const read = nativeFetch(STATUS_PATH, {credentials: 'same-origin',cache: 'no-store',signal: controller.signal,headers: {'Accept': 'application/json',...(state.tabId ? {[TAB_HEADER]: state.tabId} : {})}}).then(async response => {
          const data = await response.json();
          if (!response.ok || !data || typeof data.online !== 'boolean') throw new Error('Status unconfirmed');
          return data;
        });
        const data = await Promise.race([stop, read]);if (!alive) return;
        state.online = data.online;state.connectionMessage = humanMessage(data.message, '');
      } catch (_) {
        if (alive) {state.online = false;state.connectionMessage = '协作连接暂不可读，请保持本次联调对话并稍后核对。';}
      } finally {
        win.clearTimeout(timeout);if (statusController === controller) statusController = null;
        if (alive) {scheduleDOM();pollTimer = win.setTimeout(readStatus, 5000);}
      }
    }
    function start() {
      if (alive) return;alive = true;win.fetch = wrappedFetch;doc.addEventListener('click', captureReset, true);
      if (!doc.getElementById('codex-cooperate-style')) {
        const style = doc.createElement('style');style.id = 'codex-cooperate-style';
        style.textContent = '.codex-cooperate-banner{margin:12px 20px 0;padding:9px 12px;border:1px solid var(--border,#393543);border-radius:10px;background:var(--surface,#1d1b24);color:var(--secondary,#b7b0c5);font-size:12px;line-height:1.6}.codex-cooperate-banner[data-phase="offline"]{border-color:#8c765c;color:#dfc4a4}@media(max-width:800px){.codex-cooperate-banner{margin-left:16px;margin-right:16px}}';
        doc.head.appendChild(style);
      }
      if (win.MutationObserver && doc.documentElement) {observer = new win.MutationObserver(scheduleDOM);observer.observe(doc.documentElement, {childList: true,subtree: true});}
      scheduleDOM();readStatus();
    }
    function stop() {
      alive = false;state.epoch += 1;win.clearTimeout(pollTimer);statusController && statusController.abort();observer && observer.disconnect();doc.removeEventListener('click', captureReset, true);if (win.fetch === wrappedFetch) win.fetch = originalFetch;
    }
    return {start,stop,resetSession,readStatus,getState: () => ({...state})};
  }

  if (typeof module === 'object' && module.exports) module.exports = {humanMessage,targetRoute,bannerCopy,createClient};
  if (typeof window !== 'undefined' && window.document && typeof window.fetch === 'function') {
    const marker = '__codexCooperateInstalledV1';
    if (!window[marker]) {window[marker] = true;createClient(window).start();}
  }
})();
