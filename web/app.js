/* hum — логика интерфейса каталога моделей. Без внешних зависимостей. */
'use strict';

const state = {
  models: [],
  agents: [],
  provider: '',
  favs: new Set(),
  // pin/pout — пустая строка, а не 0: условие фильтра «!== ''» отсеивает всё,
  // у чего цена выше 0, и при стартовом 0 в таблице оставались только бесплатные.
  filters: { type: '', price: 'all', ctx: 0, pin: '', pout: '', tools: new Set(), vendor: '', q: '' },
  sort: 'vendor',
  onlyFav: false,
};

const $ = (s) => document.querySelector(s);
const body = $('#body');

/* ── утилиты ───────────────────────────────────────────────────────── */
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function fmtCtx(n) {
  if (!n) return '—';
  if (n >= 1000000) return (n / 1000000).toFixed(n % 1000000 ? 1 : 0) + 'M';
  if (n >= 1000) return Math.round(n / 1000) + 'K';
  return String(n);
}
function fmtPrice(v) {
  if (v === null || v === undefined) return '—';
  const n = Number(v);
  if (!Number.isFinite(n)) return '—';
  if (n === 0) return '$0';
  // Суммы ниже цента за 1M токенов: два знака после точки съедают цену.
  if (n >= 1) return '$' + (Math.round(n * 100) / 100).toString();
  return '$' + Number(n.toPrecision(3)).toString();
}
function fmtDate(ts) {
  if (!ts) return '—';
  const d = new Date(Number(ts));
  if (isNaN(d)) return '—';
  return d.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', year: 'numeric' });
}
function fmtLat(ms) {
  if (!ms) return '—';
  return ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : Math.round(ms) + 'ms';
}
function toast(msg, kind) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'toast ' + (kind || '');
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, 4200);
}

/* ── загрузка ──────────────────────────────────────────────────────── */
async function loadCatalog(refresh) {
  if (!connected(providerById(state.provider))) return;
  const version = ++catalogVersion, provider = state.provider;
  const sub = $('#sub');
  sub.textContent = refresh ? 'Обновляю цены и доступность…' : 'Загружаю каталог…';
  try {
    // Каталог собирается из нескольких источников, а цены a6api — по модели,
    // поэтому таймаут заведомо больше: обрыв на середине выглядит как пустой каталог.
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 300000);
    const r = await fetch('/api/catalog?provider=' + encodeURIComponent(provider) + (refresh ? '&refresh=1' : ''), { signal: ctrl.signal });
    clearTimeout(timer);
    const data = await r.json();
    if (version !== catalogVersion) return;
    if (!r.ok || data.error) throw Error(data.error || 'HTTP ' + r.status);
    state.models = data.models || [];
    const meta = providerById(provider);
    if (meta) meta.catalogSize = state.models.length;
    state.favs = new Set(data.favorites || []);
    const src = data.sources || {};
    const bits = [`${state.models.length} моделей`];
    // Источник цен выбирает адаптер на сервере; подпись показывает его имя.
    if (src.price_source) bits.push('цены ' + src.price_source);
    else bits.push(sourceName(meta));
    if (src.api_models) bits.push('список API');
    if (data.stale) bits.push('⚠ показаны прошлые данные');
    if (src.errors && src.errors.length) bits.push('источник недоступен');
    sub.textContent = bits.join(' · ');
    fillVendors();
    render();
  } catch (e) {
    if (version !== catalogVersion) return;
    sub.textContent = 'Ошибка загрузки: ' + e.message;
  }
}

function fillVendors() {
  const sel = $('#vendor');
  const cur = sel.value;
  const set = [...new Set(state.models.map((m) => m.vendor).filter(Boolean))].sort();
  sel.innerHTML = '<option value="">Все провайдеры</option>' +
    set.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
  sel.value = cur;
}

/* ── фильтрация и сортировка ───────────────────────────────────────── */
function visible() {
  const f = state.filters;
  const q = f.q.trim().toLowerCase();
  let out = state.models.filter((m) => {
    if (q && !(m.id.toLowerCase().includes(q) || (m.vendor || '').toLowerCase().includes(q))) return false;
    if (f.type && m.type !== f.type) return false;
    if (f.price === 'free' && !m.is_free) return false;
    const unknown = !m.is_free && m.input_price == null && m.output_price == null;
    if (f.price === 'unknown' && !unknown) return false;
    if (f.price === 'paid' && (m.is_free || unknown)) return false;
    if (f.vendor && m.vendor !== f.vendor) return false;
    if (f.ctx && (m.context_window || 0) < f.ctx) return false;
    if (f.pin !== '' && (m.input_price == null || m.input_price > f.pin)) return false;
    if (f.pout !== '' && (m.output_price == null || m.output_price > f.pout)) return false;
    if (f.tools.has('online') && !m.online) return false;
    if (f.tools.has('tools') && !m.supports_tools) return false;
    if (f.tools.has('vision') && !m.supports_vision) return false;
    if (f.tools.has('reasoning') && !m.is_reasoning) return false;
    if (f.tools.has('cache') && !m.supports_cache) return false;
    if (state.onlyFav && !state.favs.has(m.id)) return false;
    return true;
  });

  const key = state.sort;
  const num = (v) => (v === null || v === undefined ? -1 : Number(v));
  out.sort((a, b) => {
    if (key === 'name') return a.id.localeCompare(b.id);
    if (key === 'ctx-desc') return num(b.context_window) - num(a.context_window);
    if (key === 'in-asc') return num(a.input_price) - num(b.input_price);
    if (key === 'out-asc') return num(a.output_price) - num(b.output_price);
    if (key === 'lat-asc') return num(a.avg_latency_ms) - num(b.avg_latency_ms);
    if (key === 'succ-desc') return num(b.success_rate) - num(a.success_rate);
    if (key === 'rel-desc') return num(b.release_ts) - num(a.release_ts);
    // По умолчанию: провайдер, затем имя. Избранные не трогаем — их порядок задаёт сортировка.
    return (a.vendor || '').localeCompare(b.vendor || '') || a.id.localeCompare(b.id);
  });

  // Избранные всегда сверху, как на сайте: закреплённые строки приподнимаются.
  const favs = out.filter((m) => state.favs.has(m.id));
  const rest = out.filter((m) => !state.favs.has(m.id));
  return favs.concat(rest);
}

/* ── отрисовка ─────────────────────────────────────────────────────── */
// Число каналов по-русски: 1 канал, 2 канала, 5 каналов.
function channelsWord(n) {
  const lastTwo = n % 100, last = n % 10;
  if (lastTwo >= 11 && lastTwo <= 14) return n + ' каналов';
  if (last === 1) return n + ' канал';
  if (last >= 2 && last <= 4) return n + ' канала';
  return n + ' каналов';
}
// Подпись «от $X · N каналов» для минимальной цены среди каналов.
function fromLabel(m) {
  if (!m.price_from || !m.channels) return '';
  const token = m.input_price != null;
  const price = token ? m.input_price : m.per_request_price;
  if (price == null) return '';
  return `от ${fmtPrice(price)}${token ? '' : ' / запрос'} · ${channelsWord(m.channels)}`;
}

function row(m) {
  const isFav = state.favs.has(m.id);
  const dIn = (m.input_price != null && m.original_input_price && m.original_input_price > m.input_price)
    ? `<span class="discount">скидка ${Math.round((1 - m.input_price / m.original_input_price) * 100)}%</span>` : '';
  const dOut = (m.output_price != null && m.original_output_price && m.original_output_price > m.output_price)
    ? `<span class="discount">скидка ${Math.round((1 - m.output_price / m.original_output_price) * 100)}%</span>` : '';
  const tags = (m.is_free ? '<span class="tag free">free</span>' : '') +
    (m.supports_tools ? '<span class="tag">tools</span>' : '') +
    (m.is_reasoning ? '<span class="tag">reasoning</span>' : '');
  const from = fromLabel(m);
  const mainPrice = m.input_price != null ? fmtPrice(m.input_price)
    : m.per_request_price != null ? fmtPrice(m.per_request_price) + ' / запрос' : '—';
  return `<tr data-id="${esc(m.id)}" class="${isFav ? 'fav-row' : ''}">
    <td class="c-fav"><button class="star ${isFav ? 'on' : ''}" data-fav="${esc(m.id)}" title="В избранное">★</button></td>
    <td>
      <div class="model-name">${esc(m.id)}</div>
      <div>${tags} <span class="blue">${state.agents.filter(a => a.provider_id === state.provider && a.model === m.id).map(a => esc(a.label || a.id)).join(', ')}</span></div>
    </td>
    <td class="vendor">${esc(m.vendor || '—')}</td>
    <td class="price">${mainPrice}${from ? `<span class="from">${from}</span>` : ''}${dIn}</td>
    <td class="price">${fmtPrice(m.output_price)}${dOut}</td>
    <td class="price">${fmtCtx(m.context_window)}</td>
    <td><span class="dot ${m.online ? 'on' : 'off'}"></span>${m.online == null ? 'не проверена' : m.online ? 'доступна' : 'недоступна'}</td>
    <td class="price">${m.success_rate !== null && m.success_rate !== undefined ? m.success_rate + '%' : '—'}</td>
    <td class="price">${fmtLat(m.avg_latency_ms)}</td>
    <td class="muted">${fmtDate(m.release_ts)}</td>
    <td class="c-act">
      <div class="act">
        <button class="mini" data-check="${esc(m.id)}" ${m.is_free || state.provider !== 'unorouter' ? '' : 'disabled title="Проверяются только бесплатные модели"'}>Проверить</button>
        <button class="mini" data-connect="${esc(m.id)}">Подключить</button>
      </div>
      <div class="check-res" data-res="${esc(m.id)}"></div>
    </td>
  </tr>`;
}

function render() {
  const rows = visible();
  body.innerHTML = rows.map(row).join('');
  $('#empty').hidden = rows.length > 0;
  const favCount = state.favs.size;
  $('#counter').textContent =
    `Показано ${rows.length} из ${state.models.length} · избранных ${favCount}`;
}

/* ── действия ──────────────────────────────────────────────────────── */
document.addEventListener('click', async (ev) => {
  const favBtn = ev.target.closest('[data-fav]');
  if (favBtn) {
    const id = favBtn.dataset.fav;
    const provider = state.provider;
    favBtn.disabled = true;
    try {
      const r = await apiJson('/api/favorite', 'POST', { provider, model: id });
      if (provider !== state.provider) return;
      if (r.error) throw Error(r.error);
      if (r.favorite) state.favs.add(id); else state.favs.delete(id);
      render();
    } catch (e) { toast(e.message, 'err'); }
    finally { favBtn.disabled = false; }
    return;
  }

  const chk = ev.target.closest('[data-check]');
  if (chk) {
    const id = chk.dataset.check, profile = $('#target').value;
    if (!profile) return toast('Выберите агента для проверки', 'err');
    if (!state.models.find(m => m.id === id)?.is_free && !providerById(state.provider)?.local &&
        !confirm('Проверка отправит запрос модели. Возможны расходы. Продолжить?')) return;
    chk.disabled = true; chk.textContent = 'Проверяю…';
    const res = document.querySelector(`[data-res="${CSS.escape(id)}"]`);
    if (res) res.textContent = '';
    try {
      const r = await fetch('/api/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider: state.provider, model: id, profile }),
      }).then((x) => x.json());
      if (r.ok) {
        chk.classList.add('ok'); chk.textContent = 'Работает';
        if (res) res.textContent = '«' + (r.prompt || '').slice(0, 40) + '…» → ' + (r.reply || '').slice(0, 90);
        toast(id + ' — модель отвечает', 'ok');
      } else {
        chk.classList.add('bad'); chk.textContent = 'Ошибка';
        if (res) res.textContent = r.error || 'не отвечает';
        toast(id + ' — ' + (r.error || 'не отвечает'), 'err');
      }
    } catch (e) {
      chk.classList.add('bad'); chk.textContent = 'Ошибка';
      toast('Проверка не прошла: ' + e.message, 'err');
    }
    return;
  }

  const con = ev.target.closest('[data-connect]');
  if (con) {
    if ($('#target').value) openWizard(con.dataset.connect, $('#target').value);
    else openDropdown(con, con.dataset.connect);
    return;
  }

  // Клик вне выпадающего списка — закрыть.
  const dd = ev.target.closest('.dropdown');
  document.querySelectorAll('.dropdown').forEach((d) => {
    if (!dd || d !== dd) d.remove();
  });
});

function openDropdown(btn, modelId) {
  const existing = btn.parentElement.querySelector('.dropdown');
  if (existing) { existing.remove(); return; }
  document.querySelectorAll('.dropdown').forEach((d) => d.remove());

  const dd = document.createElement('div');
  dd.className = 'dropdown';
  dd.innerHTML = state.agents.map((a) => `
    <button data-agent="${esc(a.id)}" data-model="${esc(modelId)}">
      <div class="ag-name">
        ${a.provider_id === state.provider && a.model === modelId ? '<span class="dot on"></span>' : ''}
        ${esc(a.label)}
        ${a.running === false ? '<span class="tag off">не запущен</span>' : ''}
      </div>
      <div class="ag-model">сейчас: <b>${esc(a.model || 'не задана')}</b> → ${esc(modelId)}</div>
    </button>`).join('');
  btn.parentElement.appendChild(dd);

  dd.addEventListener('click', async (ev) => {
    const item = ev.target.closest('[data-agent]');
    if (!item) return;
    const agent = item.dataset.agent;
    const model = item.dataset.model;
    dd.remove();
    // Подключение не происходит сразу: мастер решает, подключать как есть
    // или с правилом автопереключения по цене.
    openWizard(model, agent);
  });
}

/* ── фильтры ───────────────────────────────────────────────────────── */
$('#q').addEventListener('input', (e) => { state.filters.q = e.target.value; render(); });
$('#ctx').addEventListener('input', (e) => { state.filters.ctx = Number(e.target.value) || 0; render(); });
$('#price-in').addEventListener('input', (e) => {
  const v = e.target.value.trim();
  state.filters.pin = v === '' ? '' : Number(v);
  render();
});
$('#price-out').addEventListener('input', (e) => {
  const v = e.target.value.trim();
  state.filters.pout = v === '' ? '' : Number(v);
  render();
});
$('#vendor').addEventListener('change', (e) => { state.filters.vendor = e.target.value; render(); });
$('#sort').addEventListener('change', (e) => { state.sort = e.target.value; render(); });
$('#only-fav').addEventListener('change', (e) => { state.onlyFav = e.target.checked; render(); });

function chipGroup(id, apply) {
  $(id).addEventListener('click', (ev) => {
    const chip = ev.target.closest('.chip');
    if (!chip) return;
    $(id).querySelectorAll('.chip').forEach((c) => c.classList.remove('active'));
    chip.classList.add('active');
    apply(chip.dataset.val);
    render();
  });
}
chipGroup('#chips-type', (v) => { state.filters.type = v; });
chipGroup('#chips-price', (v) => { state.filters.price = v; });
$('#chips-tool').addEventListener('click', (ev) => {
  const chip = ev.target.closest('.chip');
  if (!chip) return;
  const v = chip.dataset.val;
  if (state.filters.tools.has(v)) { state.filters.tools.delete(v); chip.classList.remove('active'); }
  else { state.filters.tools.add(v); chip.classList.add('active'); }
  render();
});

document.querySelectorAll('thead th[data-sort]').forEach((th) => {
  th.addEventListener('click', () => { state.sort = th.dataset.sort; render(); });
});

$('#btn-refresh').addEventListener('click', async (e) => {
  e.target.disabled = true;
  await loadCatalog(true);
  e.target.disabled = false;
});

$('#btn-checkall').addEventListener('click', async (e) => {
  const btn = e.target;
  const provider = state.provider, profile = $('#target').value;
  if (!profile) return toast('Выберите агента для проверки', 'err');
  const free = state.models.filter((m) => m.is_free);
  if (!free.length) { toast('Бесплатных моделей нет', 'err'); return; }
  if (!confirm(`Проверить ${free.length} бесплатных моделей? Каждой будет отправлен один короткий запрос.`)) return;
  btn.disabled = true;
  let ok = 0, fail = 0;
  for (let i = 0; i < free.length; i++) {
    const m = free[i];
    btn.textContent = `Проверяю ${i + 1}/${free.length}…`;
    try {
      const r = await fetch('/api/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ provider, model: m.id, profile }),
      }).then((x) => x.json());
      if (provider !== state.provider) continue;
      const cell = document.querySelector(`[data-res="${CSS.escape(m.id)}"]`);
      if (r.ok) { ok++; if (cell) cell.textContent = 'Работает: ' + (r.reply || '').slice(0, 80); }
      else { fail++; if (cell) cell.textContent = r.error || 'не отвечает'; }
    } catch (e) { fail++; }
    const b = document.querySelector(`[data-check="${CSS.escape(m.id)}"]`);
    if (b) { b.classList.toggle('ok', fail === 0 && ok > 0); }
  }
  btn.disabled = false;
  btn.textContent = 'Проверить все бесплатные';
  toast(`Готово: работают ${ok}, не отвечают ${fail}`, fail ? 'err' : 'ok');
});

/* ── правила автопереключения ──────────────────────────────────────── */
state.rules = [];
state.bindings = [];

const MODE_LABELS = {
  switch: 'Переключить на другую модель',
  pause: 'Уведомить и поставить профиль на паузу',
};
const EVENT_LABELS = {
  created: 'правило создано',
  updated: 'правило изменено',
  deleted: 'правило удалено',
  bound: 'подключено к агенту',
  pause: 'профиль на паузе',
  resumed: 'пауза снята',
  switch: 'переключение',
  switch_confirmed: 'переключение подтверждено',
  return: 'возврат модели',
  cancel_pending: 'цена вернулась',
  confirmed_noop: 'оставлено как есть',
  error: 'ошибка',
};

async function apiJson(url, method, body) {
  const opts = { method: method || 'GET', headers: { 'Content-Type': 'application/json' } };
  if (body !== undefined) opts.body = JSON.stringify(body);
  const r = await fetch(url, opts);
  let data = {};
  try { data = await r.json(); } catch (e) { data = { ok: false, error: 'Ответ не JSON' }; }
  if (!r.ok && data.error === undefined) data.error = 'HTTP ' + r.status;
  return data;
}

async function loadRules() {
  try {
    const d = await apiJson('/api/rules');
    state.rules = d.rules || [];
    state.bindings = d.bindings || [];
  } catch (e) { state.rules = []; state.bindings = []; }
  const badge = $('#rules-badge');
  if (badge) {
    badge.hidden = state.rules.length === 0;
    badge.textContent = String(state.rules.length);
  }
}

function modelOptions(selected) {
  const list = state.models.filter((m) => m.type === 'text');
  return list.map((m) => `<option value="${esc(m.id)}"${m.id === selected ? ' selected' : ''}>` +
    `${esc(m.id)} — ${fmtPrice(m.input_price)}/${fmtPrice(m.output_price)}</option>`).join('');
}

function ruleFormHtml(rule, targetModel) {
  const r = rule || {};
  return `
    <div class="form-grid">
      <label class="field">Название правила
        <input id="rf-name" value="${esc(r.name || '')}" placeholder="Например: Экономный режим">
      </label>
      <label class="field">Переключать на
        <select id="rf-switch"><option value="">— выберите модель —</option>${modelOptions(r.switch_model || '')}</select>
      </label>
      <label class="field">Порог входа, $ за 1M
        <input id="rf-in" type="number" min="0" step="0.01" value="${r.max_in === null || r.max_in === undefined ? '' : r.max_in}">
      </label>
      <label class="field">Порог выхода, $ за 1M
        <input id="rf-out" type="number" min="0" step="0.01" value="${r.max_out === null || r.max_out === undefined ? '' : r.max_out}">
      </label>
      <label class="field">При превышении
        <select id="rf-mode">
          <option value="switch"${r.mode === 'switch' ? ' selected' : ''}>Переключить на другую модель</option>
          <option value="pause"${r.mode === 'pause' ? ' selected' : ''}>Уведомить и поставить профиль на паузу</option>
        </select>
      </label>
      <label class="field">Проверять каждые, мин
        <input id="rf-interval" type="number" min="1" step="1" value="${r.interval_min || 15}">
      </label>
    </div>
    <div class="hint">Целевая модель: <b>${esc(targetModel || r.target_model || '')}</b></div>`;
}

function readRuleForm(root, targetModel, autoRestart) {
  const val = (sel) => { const el = root.querySelector(sel); return el ? el.value : ''; };
  const num = (sel) => { const v = val(sel).trim(); return v === '' ? null : Number(v); };
  return {
    name: val('#rf-name').trim(),
    target_model: targetModel,
    switch_model: val('#rf-switch').trim(),
    max_in: num('#rf-in'),
    max_out: num('#rf-out'),
    mode: val('#rf-mode') || 'switch',
    interval_min: Number(val('#rf-interval') || 15),
    auto_restart: autoRestart === undefined ? true : !!autoRestart,
  };
}

function showModal(html, cls) {
  const root = $('#modal-root');
  root.innerHTML = `<div class="backdrop"><div class="modal ${cls || ''}">${html}</div></div>`;
  const backdrop = root.querySelector('.backdrop');
  backdrop.addEventListener('click', (e) => { if (e.target === backdrop) closeModal(); });
  root.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', closeModal));
}
function closeModal() { $('#modal-root').innerHTML = ''; }

/* Мастер подключения: модель + агент + правило */
async function openWizard(modelId, agentId) {
  const provider = state.provider;
  if (provider === 'unorouter') await loadRules();
  if (provider !== state.provider) return;
  const agent = state.agents.find((a) => a.id === agentId) ||
    { id: agentId, label: agentId, model: '' };
  const needKey = !!(agent.keys && agent.keys[provider] === false);
  showModal(`
    <div class="modal-head"><h2>Подключение модели</h2><button class="icon" data-close>×</button></div>
    <div class="modal-body">
      <div class="summary">
        <div><span class="lbl">Модель</span><b>${esc(providerById(provider).name)} / ${esc(modelId)}</b></div>
        <div><span class="lbl">Агент</span><b>${esc(agent.label || agent.id)}</b>
          <span class="muted"> · сейчас: ${esc(providerById(agent.provider_id)?.name || agent.provider_id)} / ${esc(agent.model || 'не задана')}</span></div>
      </div>
      ${needKey ? `<label class="field">API-ключ ${esc(providerById(provider)?.name || provider)}
        <input id="wz-key" type="password" autocomplete="new-password" placeholder="Вставьте ключ API">
        <small>Ключ сохранится в .env профиля ${esc(agent.label || agentId)} и будет использоваться только им.</small></label>` : ''}
      ${provider === 'unorouter' ? `<label class="field">Правило автопереключения
        <select id="wz-rule">
          <option value="">— без правила —</option>
          <option value="new">+ Новое правило</option>
          ${state.rules.map((r) => `<option value="${r.id}">${esc(r.name)}</option>`).join('')}
        </select>
      </label>
      <div id="wz-fields" hidden></div>` : `<p>${providerById(provider)?.local
        ? 'Локальная модель: запрос уйдёт на локальный сервер, плата не взимается.'
        : 'Проверка модели может тарифицироваться провайдером.'}</p>`}
      <label class="check"><input type="checkbox" id="wz-restart" checked> Перезагрузить Hermes после подключения</label>
      <div class="hint">Перезагрузка затрагивает все gateway сразу — агенты не отвечают 10–30 секунд.</div>
    </div>
    <div class="modal-foot">
      <button class="btn" data-close>Отмена</button>
      <button class="btn primary" id="wz-go">Подключить</button>
    </div>`, 'wide');

  const sel = $('#wz-rule');
  const fields = $('#wz-fields');
  const renderFields = () => {
    const v = sel.value;
    if (!v) { fields.hidden = true; fields.innerHTML = ''; return; }
    const rule = v === 'new' ? null : state.rules.find((r) => String(r.id) === v);
    fields.hidden = false;
    fields.innerHTML = ruleFormHtml(rule, modelId);
  };
  sel?.addEventListener('change', renderFields);

  $('#wz-go').addEventListener('click', async () => {
    const btn = $('#wz-go');
    const keyInput = $('#wz-key');
    if (keyInput && !keyInput.value.trim()) { toast('Укажите API-ключ', 'err'); return; }
    btn.disabled = true; btn.textContent = 'Подключаю…';
    try {
      let rule = null;
      let ruleId = null;
      const v = sel?.value;
      if (v) {
        // Выбранная в мастере модель всегда имеет приоритет. Для существующего
        // правила обновляем target_model — старый target не подставляется молча.
        const target = modelId;
        const payload = readRuleForm(fields, target, $('#wz-restart').checked);
        if (!payload.name) throw new Error('Укажите название правила');
        const res = v === 'new'
          ? await apiJson('/api/rules', 'POST', payload)
          : await apiJson('/api/rules/' + v, 'PATCH', payload);
        if (!res.ok) throw new Error(res.error || 'Не удалось сохранить правило');
        rule = res.rule; ruleId = rule.id;
      }
      const targetModel = rule ? rule.target_model : modelId;
      const res = await apiJson('/api/connect', 'POST', {
        provider, model: targetModel, profile: agentId,
        restart: $('#wz-restart').checked, rule_id: ruleId,
        api_key: keyInput ? keyInput.value.trim() : '',
      });
      if (!res.ok) throw new Error(res.error || 'Не удалось подключить');
      closeModal();
      toast(`${agent.label || agentId}: ${targetModel} подключена` +
        (rule ? ` с правилом «${rule.name}»` : ''), 'ok');
      const operation = res.restart_operation;
      if (operation && operation.operation_id) {
        watchRestartOperation(operation.operation_id);
      }
      await loadAgents(); await loadRules(); render();
    } catch (e) {
      toast(e.message, 'err');
      btn.disabled = false; btn.textContent = 'Подключить';
    }
  });
}

async function watchRestartOperation(operationId) {
  for (let attempt = 0; attempt < 120; attempt++) {
    const data = await apiJson('/api/operations/restart?id=' + encodeURIComponent(operationId));
    const operation = data.operation || {};
    if (operation.state === 'ready') {
      toast('Общий gateway перезапущен и готов', 'ok');
      await loadAgents();
      return;
    }
    if (operation.state === 'failed') {
      toast('Перезапуск gateway не подтверждён: ' + (operation.error || 'неизвестная ошибка'), 'err');
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  toast('Перезапуск gateway ещё выполняется; проверьте журнал операций', 'err');
}

/* Раздел «Правила» — карточки */
function ruleCard(r) {
  const binds = state.bindings.filter((b) => Number(b.rule_id) === Number(r.id));
  const agents = binds.length
    ? binds.map((b) => `<span class="tag">${esc(b.profile_id)}` +
        (b.state === 'pending' ? ' · ждёт' : b.state === 'switched' ? ' · переключён'
          : b.state === 'paused' ? ' · пауза' : '') + '</span>').join('')
    : '<span class="muted">не подключено</span>';
  return `<div class="card" data-rule="${r.id}">
    <div class="card-head"><b>${esc(r.name)}</b>
      <span class="tag ${r.enabled ? 'free' : 'off'}">${r.enabled ? 'активно' : 'выключено'}</span></div>
    <div class="card-line"><b>${esc(r.target_model)}</b> → ${esc(r.switch_model || '—')}</div>
    <div class="card-line muted">вход ≤ ${r.max_in === null ? '—' : r.max_in} · выход ≤ ${r.max_out === null ? '—' : r.max_out} · ${MODE_LABELS[r.mode] || r.mode} · каждые ${r.interval_min} мин</div>
    <div class="card-line">${agents}</div>
    <div class="card-actions">
      <button class="mini" data-rule-edit="${r.id}">Изменить</button>
      <button class="mini bad" data-rule-del="${r.id}">Удалить</button>
    </div>
  </div>`;
}

async function openRules() {
  await loadRules();
  const cards = state.rules.length
    ? state.rules.map(ruleCard).join('')
    : '<div class="empty">Правил пока нет. Создайте правило в мастере подключения.</div>';
  showModal(`
    <div class="modal-head"><h2>Правила автопереключения</h2><button class="icon" data-close>×</button></div>
    <div class="modal-body"><div class="cards">${cards}</div></div>
    <div class="modal-foot"><button class="btn" data-close>Закрыть</button></div>`, 'wide');
}

async function openRuleEdit(ruleId) {
  await loadRules();
  const rule = state.rules.find((r) => Number(r.id) === Number(ruleId));
  if (!rule) return;
  showModal(`
    <div class="modal-head"><h2>Правило «${esc(rule.name)}»</h2><button class="icon" data-close>×</button></div>
    <div class="modal-body">
      ${ruleFormHtml(rule, rule.target_model)}
      <div class="hint">Изменения вступят в силу на следующей проверке — через ${rule.interval_min} мин.</div>
    </div>
    <div class="modal-foot">
      <button class="btn" data-close>Отмена</button>
      <button class="btn primary" id="re-save">Сохранить</button>
    </div>`, 'wide');

  $('#re-save').addEventListener('click', async () => {
    const payload = readRuleForm($('#modal-root'), rule.target_model, rule.auto_restart);
    const res = await apiJson('/api/rules/' + rule.id, 'PATCH', payload);
    if (!res.ok) { toast(res.error || 'Не удалось сохранить', 'err'); return; }
    closeModal();
    toast('Правило сохранено; применится на следующей проверке', 'ok');
    await loadRules();
  });
}

/* Подтверждение ожидающего переключения */
function openConfirm(ruleId, profileId) {
  const rule = state.rules.find((r) => Number(r.id) === Number(ruleId));
  const name = rule ? rule.name : ('правило ' + ruleId);
  const target = rule ? (rule.switch_model || rule.reserve_model || '—') : '—';
  const isPaused = rule && rule.mode === 'pause';
  showModal(`
    <div class="modal-head"><h2>${esc(name)}</h2><button class="icon" data-close>×</button></div>
    <div class="modal-body">
      <p>Цена целевой модели вышла за порог. Агент: <b>${esc(profileId)}</b>.</p>
      <p>${isPaused ? 'Профиль приостановлен. ' : ''}Переключить на <b>${esc(target)}</b>?</p>
    </div>
    <div class="modal-foot">
      <button class="btn" id="cf-no">Отмена</button>
      ${isPaused ? '<button class="btn" id="cf-resume">Продолжить на целевой модели</button>' : ''}
      <button class="btn primary" id="cf-go">Переключить</button>
    </div>`);

  const send = async (action) => {
    const res = await apiJson(`/api/rules/${ruleId}/confirm`, 'POST', { profile: profileId, action });
    if (!res.ok) { toast(res.error || 'Не удалось выполнить', 'err'); return; }
    closeModal();
    toast(action === 'resume' ? `Работа продолжена на ${res.to || target}` : `Переключено на ${res.to || target}`, 'ok');
    await loadAgents(); await loadRules(); render();
  };
  const no = $('#cf-no');
  if (no) no.addEventListener('click', () => {
    closeModal();
  });
  const go = $('#cf-go');
  if (go) go.addEventListener('click', () => send('switch'));
  const resume = $('#cf-resume');
  if (resume) resume.addEventListener('click', () => send('resume'));
}

/* Журнал */
async function openJournal() {
  const d = await apiJson('/api/journal?limit=200');
  const items = d.items || [];
  const rows = items.map((e) => `<tr>
    <td class="muted nowrap">${new Date(e.ts * 1000).toLocaleString('ru-RU')}</td>
    <td>${esc(e.rule_name || '—')}</td>
    <td>${esc(e.profile_id || '—')}</td>
    <td>${esc(EVENT_LABELS[e.event] || e.event)}</td>
    <td class="muted">${esc(e.from_model || '—')}${e.to_model ? ' → ' + esc(e.to_model) : ''}</td>
    <td class="muted">${esc(e.message || '')}</td>
  </tr>`).join('');
  showModal(`
    <div class="modal-head"><h2>Журнал действий</h2><button class="icon" data-close>×</button></div>
    <div class="modal-body">
      ${items.length ? `<table class="journal"><thead><tr>
        <th>Время</th><th>Правило</th><th>Агент</th><th>Событие</th><th>Модели</th><th>Сообщение</th>
      </tr></thead><tbody>${rows}</tbody></table>`
        : '<div class="empty">Записей пока нет</div>'}
    </div>
    <div class="modal-foot"><button class="btn" data-close>Закрыть</button></div>`, 'wide');
}

/* Уведомления в интерфейсе: звук + плашка */
let _audio = null;
function beep() {
  try {
    _audio = _audio || new (window.AudioContext || window.webkitAudioContext)();
    if (_audio.state === 'suspended') _audio.resume();
    const t0 = _audio.currentTime;
    [880, 1180].forEach((freq, i) => {
      const osc = _audio.createOscillator();
      const gain = _audio.createGain();
      osc.type = 'sine'; osc.frequency.value = freq;
      const at = t0 + i * 0.18;
      gain.gain.setValueAtTime(0.0001, at);
      gain.gain.exponentialRampToValueAtTime(0.25, at + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, at + 0.16);
      osc.connect(gain); gain.connect(_audio.destination);
      osc.start(at); osc.stop(at + 0.18);
    });
  } catch (e) { /* звук недоступен — молча */ }
}
// Браузер разрешает звук только после взаимодействия пользователя.
document.addEventListener('click', () => {
  try {
    _audio = _audio || new (window.AudioContext || window.webkitAudioContext)();
    if (_audio.state === 'suspended') _audio.resume();
  } catch (e) { /* нет WebAudio */ }
}, { once: true });

function notificationPermission() {
  return ('Notification' in window) ? Notification.permission : 'unsupported';
}

function systemNotification(ev) {
  if (!('Notification' in window) || Notification.permission !== 'granted') return;
  try {
    const note = new Notification(ev.title || 'Hermes hum', {
      body: ev.body || '', tag: 'hum-' + (ev.id || ev.kind || 'event'),
    });
    note.onclick = () => { window.focus(); note.close(); };
  } catch (e) { /* системное уведомление недоступно — остаётся окно в странице */ }
}

function showAlert(ev) {
  const box = $('#alerts');
  if (!box) return;
  const kind = ev.kind === 'error' ? 'err' : (ev.kind === 'confirm' || ev.kind === 'pause') ? 'warn' : 'ok';
  const el = document.createElement('div');
  el.className = 'alert ' + kind;
  el.innerHTML = `<div class="alert-title">${esc(ev.title)}</div>
    <div class="alert-body">${esc(ev.body || '')}</div>
    <div class="alert-actions">
      ${(ev.kind === 'confirm' || ev.kind === 'pause') && ev.rule_id
        ? `<button class="mini" data-confirm="${ev.rule_id}" data-profile="${esc(ev.profile_id || '')}">Открыть</button>`
        : ''}
      <button class="mini" data-dismiss>Закрыть</button>
    </div>`;
  box.appendChild(el);
  el.querySelector('[data-dismiss]').addEventListener('click', () => el.remove());
  const open = el.querySelector('[data-confirm]');
  if (open) open.addEventListener('click', async () => {
    await loadRules();
    openConfirm(Number(open.dataset.confirm), open.dataset.profile);
    el.remove();
  });
  setTimeout(() => el.remove(), 25000);
}

let lastEventId = Number(localStorage.getItem('hum-last-event') || '0');
async function pollEvents() {
  try {
    const d = await apiJson('/api/events?since=' + lastEventId);
    const items = d.items || [];
    for (const ev of items) {
      lastEventId = Math.max(lastEventId, Number(ev.id));
      showAlert(ev);
      if (localStorage.getItem('hum-system') !== 'false') systemNotification(ev);
      if (localStorage.getItem('hum-sound') !== 'false') beep();
    }
    if (items.length) localStorage.setItem('hum-last-event', String(lastEventId));
  } catch (e) { /* сеть недоступна — следующий тик */ }
}

/* Делегирование кликов по карточкам правил */
document.addEventListener('click', async (ev) => {
  const edit = ev.target.closest('[data-rule-edit]');
  if (edit) { ev.stopPropagation(); openRuleEdit(Number(edit.dataset.ruleEdit)); return; }
  const del = ev.target.closest('[data-rule-del]');
  if (del) {
    ev.stopPropagation();
    const id = Number(del.dataset.ruleDel);
    const rule = state.rules.find((r) => Number(r.id) === id);
    if (!confirm(`Удалить правило «${rule ? rule.name : id}»? Привязки к агентам тоже удалятся.`)) return;
    const res = await apiJson('/api/rules/' + id, 'DELETE');
    if (!res.ok) { toast('Не удалось удалить', 'err'); return; }
    toast('Правило удалено', 'ok');
    await loadRules();
    openRules();
    return;
  }
  const card = ev.target.closest('[data-rule]');
  if (card && !ev.target.closest('button')) openRuleEdit(Number(card.dataset.rule));
});

$('#btn-rules').addEventListener('click', openRules);
$('#btn-journal').addEventListener('click', openJournal);

/* Кнопки разрешения и теста системных уведомлений. */
async function requestNotificationPermission() {
  return 'Notification' in window ? Notification.requestPermission() : 'unsupported';
}

/* Обзор. Порядок хранится по ID, независимо от порядка ответа API. */
let providers = [], pins = [], dragged = null;
let catalogVersion = 0, agentsVersion = 0;
const providerById = id => providers.find(p => p.id === id);
const ordered = () => [...pins.map(providerById).filter(Boolean), ...providers.filter(p => !pins.includes(p.id))];
const fmt = n => n == null ? '—' : Number(n).toLocaleString('ru-RU');
const sourceName = p => p.local ? 'Локальный сервер · без ключа'
  : ({custom:'Пользовательский', builtin:'Из профилей · неполный список', profiles:'Из профилей · неполный список', manual:'Заданы вручную', api:'Список API', catalog:'Каталог UnoRouter'})[p.source] || p.source || '';

/* Локальный адрес работает без ключа: петля, частная сеть или имя внутри сети. */
function localHost(host) {
  const h = String(host || '').toLowerCase().replace(/^\[|\]$/g, '');
  return h === 'localhost' || h === '::1' || /^127\./.test(h) || /^10\./.test(h) ||
    /^192\.168\./.test(h) || /^172\.(1[6-9]|2\d|3[01])\./.test(h) ||
    /\.(local|lan|internal|localhost)$/.test(h) || !h.includes('.');
}

const connected = p => p?.enabled && (p.has_key || p.local);
function drawProviders() {
  const list = ordered();
  $('#total').textContent = list.length;
  $('nav').innerHTML = [{id:'', name:'Обзор'}, ...list.filter(connected)].map(p =>
    `<button class="btn ${state.provider === p.id ? 'active' : ''}" data-page="${esc(p.id)}">${esc(p.name)}</button>`).join('');
  $('#providers').innerHTML = list.map((p, i) => {
    const pinned = pins.includes(p.id);
    const count = state.agents.filter(a => a.provider_id === p.id && a.model).length;
    return `<section class="provider line" data-id="${esc(p.id)}">
      <span class="handle" draggable="${pinned}">${pinned ? '⠿' : '·'}</span>
      <button class="pin ${pinned ? 'pinned' : ''}" title="${pinned ? 'Открепить' : 'Закрепить'}" aria-pressed="${pinned}"></button>
      <button class="line grow btn plain" data-page="${esc(p.id)}" ${connected(p) ? '' : 'disabled'}>
        <span class="avatar" style="--h:${i % 2 ? 265 : 218}">${esc(p.name[0])}</span>
        <b class="blue">${esc(p.name)}</b><small>${esc(sourceName(p))}</small>
        ${!p.enabled ? '<small>Выключен</small>' : ''}${!p.has_key && !p.local ? '<small>Нет ключа</small>' : ''}
        ${p.in_use ? '<small>Используется</small>' : ''}
        <span class="push">Модели · ${p.id === 'unorouter' ? p.catalogSize ?? p.models?.length ?? '—' : p.models?.length ?? '—'}</span><span>Агенты · ${count}</span>
      </button>
      ${pinned && i ? '<button class="btn plain up" title="Поднять выше">↑</button>' : ''}
      ${connected(p) ? `<button class="btn plain blue arrow" data-page="${esc(p.id)}">Каталог →</button>` : ''}
      ${p.editable ? `<div class="line actions">
        <button class="btn" data-action="edit">Изменить</button>
        <button class="btn" data-action="${p.enabled ? 'disable' : 'enable'}">${p.enabled ? 'Выключить' : 'Включить'}</button>
        <button class="btn" data-action="delete" ${p.in_use ? 'disabled title="Сначала переключите агентов на другого провайдера"' : ''}>Удалить</button></div>` : '<small>Управляется в профиле</small>'}
    </section>`;
  }).join('') || `<section class="provider line">
    <b>Подключений пока нет</b><span class="muted">Выберите UnoRouter, Xingchi или другой API.</span>
    <button class="btn primary push" data-add>Добавить подключение</button></section>`;
}
function savePins() {
  localStorage.setItem('hum-pins', JSON.stringify(pins));
  drawProviders();
}
function reorder(from, to) {
  const pos = pins.indexOf(to);
  if (pos < 0 || !pins.includes(from)) return;
  pins.splice(pins.indexOf(from), 1);
  pins.splice(pos, 0, from);
  savePins();
}
async function manage(p, action, button) {
  if (action === 'edit') return providerWizard(p);
  const warning = p.in_use ? 'Провайдер используется агентами. ' : '';
  if ((action === 'delete' || (action === 'disable' && p.in_use)) &&
      !confirm(`${warning}${button.textContent} «${p.name}»?`)) return;
  button.parentElement.inert = true;
  try {
    const result = await apiJson('/api/providers/manage', 'POST', {provider_id:p.id, action});
    if (result.error) throw Error(result.error);
    await loadProviders();
  } catch (e) { toast(e.message, 'err'); }
  finally { button.parentElement.inert = false; }
}
const rows = $('#providers');
rows.onclick = e => {
  if (e.target.closest('[data-add]')) return providerWizard();
  const id = e.target.closest('.provider')?.dataset.id;
  const button = e.target.closest('[data-action]');
  if (button) return manage(providerById(id), button.dataset.action, button);
  if (e.target.closest('.pin')) {
    pins = pins.includes(id) ? pins.filter(x => x !== id) : [...pins, id];
    savePins();
  }
  if (e.target.closest('.up')) reorder(id, pins[pins.indexOf(id)-1]);
};
rows.ondragstart = e => {
  if (!e.target.matches('.handle')) return;
  dragged = e.target.closest('.provider').dataset.id;
  e.dataTransfer.setData('text/plain', dragged);
};
rows.ondragover = e => { if (dragged) e.preventDefault(); };
rows.ondrop = e => {
  e.preventDefault();
  reorder(dragged, e.target.closest('.provider')?.dataset.id);
  dragged = null;
};
rows.ondragend = () => { dragged = null; };

function drawAgents() {
  const target = $('#target'), current = target.value;
  target.replaceChildren(new Option('Выбрать агента', ''), ...state.agents.map(a => new Option(a.label || a.id, a.id)));
  target.value = state.agents.some(a => a.id === current) ? current : '';
  $('#summary').textContent = `${state.agents.filter(a => a.model).length} с моделью`;
  $('#cards').innerHTML = state.agents.map((a, i) => {
    const p = providerById(a.provider_id), label = a.label || a.id;
    const status = a.running === true ? 'Запущен' : a.running === false ? 'Остановлен' : 'Статус неизвестен';
    const tokens = a.tokens >= 1e6 ? fmt(Math.round(a.tokens / 10000) / 100) + ' млн' : fmt(a.tokens);
    const dest = connected(p) ? p : ordered().find(connected);
    return `<div class="agent"><button class="card" ${dest ? `data-page="${esc(dest.id)}"` : 'disabled'} data-target="${esc(a.id)}">
      <span class="line"><span title="Gateway · ${status}" class="avatar ${a.running == null ? '' : a.running ? 'running' : 'stopped'}" style="--h:${214 + 57*i}">${esc(label[0])}</span>
      <b>${esc(label)}</b><span class="push blue">${esc(p?.name || a.provider_id || 'Выбрать модель')} ↗</span></span>
      <span class="model" title="${esc(a.model)}">${esc(a.model || 'Модель не назначена')}</span>
      ${a.stats_error ? `<small>${esc(a.stats_error)}</small>` : ''}
      <span class="stats"><span title="${fmt(a.tokens)}"><small>Токены</small>${tokens}</span>
      <span><small>Запросы</small>${fmt(a.requests)}</span>
      <span><small>Списано</small>${a.cost == null ? '—' : '$' + Number(a.cost).toFixed(2)}</span></span></button>
      <button class="icon" data-settings="${esc(a.id)}" aria-label="Настройки · ${esc(label)}" title="Настройки агента">⚙</button></div>`;
  }).join('') || 'Агенты не найдены';
}
$('#cards').onclick = e => {
  const button = e.target.closest('[data-settings]');
  if (button) agentSettings(button.dataset.settings);
};

async function agentPost(path, profile, fields = {}) {
  const result = await apiJson('/api/' + path, 'POST', {profile, ...fields});
  if (!result.ok || result.error) throw Error(result.error || 'Не удалось выполнить запрос');
  return result;
}

async function migrationNotice(agent) {
  const key = 'hum-migration-seen-' + agent.id;
  const notice = $('#migration-notice');
  try {
    if (localStorage.getItem(key)) return;
    const {items} = await agentPost('migration/scan', agent.id);
    if (!items.some(item => item.can_migrate)) return;
    const button = document.createElement('button');
    button.className = 'btn';
    button.textContent = agent.label || agent.id;
    button.onclick = () => {
      button.remove();
      notice.hidden = !notice.childElementCount;
      agentSettings(agent.id);
    };
    notice.append(button);
    notice.hidden = false;
    localStorage.setItem(key, '1');
  } catch { /* Проверка также доступна в настройках агента. */ }
}

async function migrations(profile, list, message = '') {
  const status = {inline:'В конфигурации', env:'В окружении', legacy:'Старый формат',
                  missing:'Отсутствует', conflict:'Конфликт'};
  list.textContent = 'Проверяю…';
  try {
    const {items} = await agentPost('migration/scan', profile);
    list.textContent = message || (items.length ? '' : 'Нет секретов для переноса');
    for (const item of items) {
      const row = document.createElement('div');
      row.className = 'line';
      row.innerHTML = `<span>${esc(item.label)}<br><small>${esc(status[item.status] || item.status)}</small></span>`;
      if (item.can_migrate) {
        const button = document.createElement('button');
        button.className = 'btn push';
        button.textContent = 'Перенести';
        button.onclick = async () => {
          if (!confirm(`Перенести секрет «${item.label}» агента ${profile}?`)) return;
          list.textContent = 'Переношу…';
          try {
            await agentPost('migration/apply', profile, {item_id:item.id});
            await migrations(profile, list, 'Секрет перенесён');
          } catch { list.textContent = 'Не удалось перенести секрет. Откройте настройки повторно.'; }
        };
        row.append(button);
      }
      list.append(row);
    }
  } catch { list.textContent = 'Не удалось проверить секреты.'; }
}

function agentSettings(profile) {
  const box = $('#agent-settings');
  const label = state.agents.find(a => a.id === profile)?.label || profile;
  box.innerHTML = `<div class="line"><h2 id="agent-title">Настройки · ${esc(label)}</h2>
    <button class="icon push" aria-label="Закрыть">×</button></div>
    <fieldset disabled><legend>Прокси</legend>
      <label class="field">Тип подключения<select id="proxy-type"><option value="direct">Без прокси</option>
        <option value="http">HTTP</option><option value="https">HTTPS</option><option value="socks5">SOCKS5</option></select></label>
      <div id="proxy-fields" hidden>
        <label class="field">Хост<input id="proxy-host" autocomplete="off"></label>
        <label class="field">Порт<input id="proxy-port" type="number" min="1" max="65535"></label>
        <label class="field">Логин<input id="proxy-user" autocomplete="off"></label>
        <label class="field">Пароль<input id="proxy-password" type="password" autocomplete="new-password"></label>
        <div id="proxy-auth" hidden><small>Данные входа сохранены. Оставьте оба поля пустыми для прежнего адреса.</small>
          <label><input id="proxy-clear" type="checkbox"> Удалить логин и пароль</label></div>
      </div>
      <div class="line"><button class="btn" id="proxy-check">Проверить IP</button>
        <button class="btn primary push" id="proxy-save">Сохранить</button></div>
    </fieldset><p role="status" id="proxy-result"></p>
    <fieldset><legend>Ключ провайдера</legend>
      <label class="field">Провайдер<select id="key-provider">${providers.map(p =>
        `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('')}</select></label>
      <label class="field">API-ключ<input id="key-value" type="password" autocomplete="new-password" placeholder="Вставьте ключ API"></label>
      <div class="line"><button class="btn primary" id="key-save">Сохранить ключ</button></div>
      <p role="status" id="key-result"></p>
    </fieldset>
    <fieldset><legend>Перенос секретов</legend><div id="migrations" role="status"></div></fieldset>`;
  const group = box.querySelector('fieldset'), result = $('#proxy-result');
  const type = $('#proxy-type'), host = $('#proxy-host'), port = $('#proxy-port');
  const user = $('#proxy-user'), password = $('#proxy-password'), clear = $('#proxy-clear');
  const fields = $('#proxy-fields'), auth = $('#proxy-auth');
  function wipe() { user.value = password.value = ''; }
  function close() { wipe(); box.oncancel = null; box.replaceChildren(); box.close(); }
  box.querySelector('.icon').onclick = close;
  box.oncancel = e => { e.preventDefault(); close(); };
  group.oninput = () => { result.textContent = ''; };
  type.onchange = () => {
    fields.hidden = type.value === 'direct';
    if (fields.hidden) wipe();
  };
  clear.onchange = () => {
    if (clear.checked) wipe();
    user.disabled = password.disabled = clear.checked;
  };
  async function proxy(action) {
    const direct = type.value === 'direct';
    group.disabled = true;
    result.textContent = 'Подождите…';
    try {
      const data = await agentPost('proxy/' + action, profile, action === 'read' ? {} : {
        type:type.value, host:direct ? '' : host.value.trim(), port:direct ? 0 : Number(port.value),
        username:user.value, password:password.value, clear_auth:clear.checked
      });
      if (action === 'check') {
        result.textContent = 'Внешний IP · ' + data.ip;
      } else {
        wipe();
        type.value = data.type;
        host.value = data.host || '';
        port.value = data.port || '';
        auth.hidden = !data.has_auth;
        clear.checked = false;
        clear.onchange();
        type.onchange();
        result.textContent = action === 'save' ? 'Прокси сохранён' : '';
      }
    } catch {
      result.textContent = action === 'read' ? 'Не удалось прочитать настройки прокси.' : 'Проверьте адрес, порт и данные входа.';
      if (action === 'read') return;
    }
    group.disabled = false;
  }
  $('#proxy-check').onclick = () => proxy('check');
  $('#proxy-save').onclick = () => proxy('save');
  const keyAgent = state.agents.find(a => a.id === profile) || {};
  const keyProvider = $('#key-provider'), keyValue = $('#key-value'), keyResult = $('#key-result');
  if (keyAgent.provider_id) keyProvider.value = keyAgent.provider_id;
  const showKeyStatus = () => {
    keyResult.textContent = keyAgent.keys && keyAgent.keys[keyProvider.value]
      ? 'Ключ уже сохранён для этого провайдера' : 'Ключ для этого провайдера не задан';
  };
  keyProvider.onchange = showKeyStatus;
  showKeyStatus();
  $('#key-save').onclick = async () => {
    const value = keyValue.value.trim();
    if (!value) { keyResult.textContent = 'Укажите API-ключ'; return; }
    keyResult.textContent = 'Сохраняю…';
    try {
      await agentPost('profile/key', profile, { provider: keyProvider.value, api_key: value });
      keyValue.value = '';
      if (!keyAgent.keys) keyAgent.keys = {};
      keyAgent.keys[keyProvider.value] = true;
      keyResult.textContent = 'Ключ сохранён';
    } catch (e) { keyResult.textContent = e.message; }
  };
  box.showModal();
  proxy('read');
  migrations(profile, $('#migrations'));
}

async function loadAgents() {
  const version = ++agentsVersion;
  $('#cards').textContent = 'Загрузка…';
  try {
    const data = await apiJson('/api/agents?days=' + $('#period').value);
    if (version !== agentsVersion) return;
    if (data.error) throw Error(data.error);
    const previous = state.agents;
    state.agents = data.agents || [];
    for (const a of state.agents) {
      if (!previous.some(old => old.id === a.id)) migrationNotice(a);
    }
    drawAgents();
    drawProviders();
  } catch (e) {
    if (version === agentsVersion) $('#cards').textContent = 'Не удалось загрузить агентов. ' + e.message;
  }
}
async function loadProviders() {
  try {
    const data = await apiJson('/api/providers');
    if (data.error) throw Error(data.error);
    providers = data.providers;
    let saved;
    try { saved = JSON.parse(localStorage.getItem('hum-pins')); } catch {}
    pins = Array.isArray(saved) ? [...new Set(saved)].filter(providerById) : providers.map(p => p.id);
    drawProviders();
    drawAgents();
  } catch (e) { $('#providers').textContent = 'Не удалось загрузить провайдеров. ' + e.message; }
}
function go(id, agent = '') {
  const p = providerById(id);
  if (id && !connected(p)) return;
  const changed = state.provider !== id;
  ++catalogVersion;
  state.provider = id;
  $('#overview').hidden = !!p;
  $('#catalog').hidden = !p;
  drawProviders();
  if (p) {
    $('#provider-title').textContent = p.name;
    $('#target').value = agent;
    $('#btn-rules').hidden = $('#btn-checkall').hidden = id !== 'unorouter';
    state.models = [];
    state.favs.clear();
    if (changed) {
      for (const input of document.querySelectorAll('.filters input')) {
        if (input.type === 'checkbox') input.checked = false;
        else input.value = '';
        input.dispatchEvent(new Event(input.type === 'checkbox' ? 'change' : 'input'));
      }
      $('#chips-type .chip').click();
      $('#chips-price .chip').click();
      document.querySelectorAll('#chips-tool .active').forEach(el => el.click());
      state.filters.vendor = $('#vendor').value = '';
    }
    render();
    loadCatalog(false);
  }
  scrollTo(0, 0);
}
document.addEventListener('click', e => {
  const tab = e.target.closest('[data-page]');
  if (tab) go(tab.dataset.page, tab.dataset.target ?? (tab.dataset.page ? $('#target').value : ''));
  if (tab?.dataset.page === '') $('#target').value = '';
});
$('#reload').onclick = () => { loadProviders(); loadAgents(); };
function period(days) {
  $('#period').value = days;
  localStorage.setItem('hum-days', days);
}
period(localStorage.getItem('hum-days') || '7');
$('#period').onchange = e => { period(e.target.value); loadAgents(); };
function density(dense) {
  $('#cards').classList.toggle('dense', dense);
  $('#dense').textContent = dense ? '▦ Карточки' : '☷ Список';
  localStorage.setItem('hum-dense', dense);
}
density(localStorage.getItem('hum-dense') === 'true');
$('#dense').onclick = () => density(!$('#cards').classList.contains('dense'));
/* Мастер добавления. Ключ хранится только в поле текущего диалога. */
const presets = [
  {name:'UnoRouter', base_url:'https://api.unorouter.com/v1', api_mode:'chat_completions'},
  {name:'Xingchi', base_url:'https://api.xingchiapi.com/v1', api_mode:'codex_responses'},
  {name:'Ollama (локально)', base_url:'http://localhost:11434/v1', api_mode:'chat_completions'},
];
$('#add').onclick = () => providerWizard();
function providerWizard(edit) {
  const box = $('#wizard');
  box.innerHTML = `
    <div class="line"><h2 id="wizard-title">${edit ? 'Изменить подключение' : 'Добавить провайдера'}</h2><button class="icon push" aria-label="Закрыть">×</button></div>
    ${edit?.in_use ? '<p>Провайдер используется агентами. Проверьте настройки перед сохранением.</p>' : ''}
    <div class="steps"><i></i><i></i><i></i><i></i><i></i></div>
    <small class="blue" id="progress"></small>
    <section><h2>Выберите агента</h2>
      <label class="field">Агент<select id="profile"><option value="">Выбрать агента</option></select></label>
      <p>Для запросов будет использован прокси выбранного агента.</p>
    </section>
    <section><h2>Подключение к API</h2>
      <label class="field" ${edit ? 'hidden' : ''}>Провайдер<select id="preset"><option value="">Другой API</option></select></label>
      <label class="field">Название<input id="nm" maxlength="32" placeholder="Мой провайдер"></label>
      <label class="field">Базовый URL<input id="url" type="url" placeholder="https://api.example.com/v1"></label>
      <label class="field">Протокол<select id="mode"><option value="chat_completions">OpenAI · Chat Completions</option><option value="codex_responses">OpenAI · Responses</option></select></label>
      <label class="field">API-ключ<input id="key" type="password" autocomplete="off" placeholder="Для локального сервера не нужен"></label>
      <small class="muted">Локальный сервер (Ollama, LM Studio, vLLM) подключается без ключа — укажите адрес вида http://192.168.1.108:11434/v1.</small>
      <label><input type="checkbox" id="model-only"> Ключ только для проверяемой модели</label>
    </section>
    <section><h2>Список моделей</h2>
      <label class="field">Источник<select id="method"><option value="api">Загрузить через /models</option><option value="manual">Указать вручную</option></select></label>
      <label class="field" hidden>ID моделей по одному в строке<textarea rows="5" id="ids"></textarea></label>
      <p>Если /models не поддерживается, укажите модели вручную.</p>
    </section>
    <section><h2>Проверка модели</h2>
      <label class="field">Модель для короткого запроса<select id="test"></select></label>
      <p>Выбранная модель получит короткое сообщение. Возможны расходы по тарифу провайдера.</p>
    </section>
    <section><h2>Подтверждение</h2><p>✓ Модель ответила. При сохранении запрос повторится и может быть платным.</p>
      <div class="summary" id="confirmation"></div>
      <small>Модели агентов останутся прежними.</small>
    </section>
    <p id="err" role="alert"></p>
    <div class="line"><button class="btn" id="back"></button><button class="btn primary push" id="next"></button></div>`;
  const next = $('#next'), back = $('#back'), key = $('#key'), error = $('#err');
  function fill(p) {
    $('#nm').value = p?.name || '';
    $('#url').value = p?.base_url || '';
    $('#mode').value = p?.api_mode || 'chat_completions';
    key.value = '';
  }
  presets.forEach(p => $('#preset').add(new Option(p.name, p.name)));
  $('#preset').onchange = e => fill(presets.find(p => p.name === e.target.value));
  const profile = $('#profile');
  for (const a of state.agents) profile.add(new Option(a.label || a.id, a.id));
  profile.value = $('#target').value;
  profile.onchange = () => { key.value = ''; };
  $('#model-only').checked = !!edit?.model_only;
  let step = 0, models = [];
  function show(n) {
    step = n;
    error.textContent = '';
    $('#progress').textContent = `ШАГ ${n+1} ИЗ 5`;
    box.querySelectorAll('.steps i').forEach((el,i) => el.classList.toggle('done', i <= n));
    box.querySelectorAll('section').forEach((el,i) => { el.hidden = i !== n; });
    back.textContent = n ? 'Назад' : 'Отмена';
    next.textContent = ['Далее →','Далее →','Далее →','Проверить',edit ? 'Сохранить изменения' : 'Добавить провайдера'][n];
    box.scrollTop = 0;
  }
  function closeWizard() {
    key.value = '';
    box.oncancel = null;
    box.replaceChildren();
    box.close();
  }
  box.querySelector('.icon').onclick = closeWizard;
  box.oncancel = e => { e.preventDefault(); if (!next.disabled) closeWizard(); };
  back.onclick = () => step ? show(step-1) : closeWizard();
  $('#method').onchange = e => { $('#ids').parentElement.hidden = e.target.value !== 'manual'; };
  if (edit) {
    fill(edit);
    if (edit.has_key) key.placeholder = 'Оставьте пустым, чтобы сохранить ключ';
    $('#ids').value = (edit.models || []).join('\n');
    $('#method').value = edit.source === 'manual' ? 'manual' : 'api';
    $('#method').dispatchEvent(new Event('change'));
  }
  async function request(action, data) {
    const result = await apiJson('/api/providers/' + action, 'POST', data);
    if (!result.ok || result.error) throw Error(result.error || 'Запрос не подтверждён');
    return result;
  }
  next.onclick = async () => {
    const name = $('#nm').value.trim(), base_url = $('#url').value.trim();
    const manual = $('#method').value === 'manual', api_mode = $('#mode').value;
    const draft = {
      profile:profile.value, model_only:$('#model-only').checked, name, base_url, api_mode, manual,
      api_key:key.value.trim(), models:step >= 3 ? models : [], test_model:step >= 3 ? $('#test').value : ''
    };
    if (edit) draft.edit_id = edit.id;
    const controls = box.querySelectorAll('button,input,select,textarea');
    controls.forEach(el => { el.disabled = true; });
    const caption = next.textContent;
    next.textContent = 'Подождите…';
    error.textContent = '';
    try {
      if (step === 0) {
        if (!profile.value) throw Error('Выберите агента');
      } else if (step === 1) {
        if (!name || providers.some(p => p.id !== edit?.id && p.name.toLowerCase() === name.toLowerCase())) throw Error('Укажите уникальное название');
        let url;
        try { url = new URL(base_url); } catch {}
        if (!url || !['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.search || url.hash)
          throw Error('Нужен адрес http(s) без ключей и параметров');
        const local = localHost(url.hostname);
        if (url.protocol === 'http:' && !local) throw Error('HTTP допускается только для локального адреса');
        if (!draft.api_key && !local && !edit?.has_key) throw Error('Укажите API-ключ');
        if (!draft.api_key && !local && base_url !== edit.base_url) throw Error('При изменении адреса укажите новый ключ API');
      } else if (step === 2) {
        const ids = manual ? $('#ids').value.split(/\s+/) : (await request('models', draft)).models;
        models = [...new Set((ids || []).filter(Boolean))];
        if (!models.length) throw Error('Список пуст. Укажите хотя бы одну модель вручную.');
        $('#test').replaceChildren(...models.map(id => new Option(id,id)));
      } else if (step === 3) {
        const model = draft.test_model;
        await request('test', draft);
        $('#confirmation').innerHTML = `<b>${esc(name)}</b><span>${esc(base_url)}</span>
          <span>${esc($('#mode').selectedOptions[0].text)}</span>
          <span>${manual ? 'Заданы вручную' : 'Каталог /models'} · ${models.length}</span>
          <span>Проверена · ${esc(model)}</span>`;
      } else {
        const {provider} = await request('save', draft);
        if (!provider?.id) throw Error('Не удалось подтвердить сохранение');
        const index = providers.findIndex(p => p.id === provider.id);
        if (index < 0) providers.push(provider);
        else providers[index] = provider;
        drawAgents();
        closeWizard();
        go(connected(provider) ? provider.id : '', profile.value);
        toast(edit ? 'Изменения сохранены' : 'Провайдер добавлен', 'ok');
        return;
      }
      show(step+1);
    } catch (e) {
      next.textContent = caption;
      error.textContent = draft.api_key ? e.message.replaceAll(draft.api_key, '•••') : e.message;
    } finally { controls.forEach(el => { el.disabled = false; }); }
  };
  show(0);
  box.showModal();
  profile.focus();
}

window.addEventListener('pagehide', () => {
  for (const box of document.querySelectorAll('#wizard[open], #agent-settings[open]')) {
    for (const field of box.querySelectorAll('input')) field.value = '';
    box.oncancel = null;
    box.replaceChildren();
    box.close();
  }
});

loadProviders();
loadAgents();
loadRules();
pollEvents();
setInterval(pollEvents, 3000);
