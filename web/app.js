/* hum — логика интерфейса каталога моделей. Без внешних зависимостей. */
'use strict';

const state = {
  models: [],
  agents: [],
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
  if (v === 0) return '$0';
  return '$' + Number(v).toFixed(2).replace(/\.00$/, '');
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
  const sub = $('#sub');
  sub.textContent = refresh ? 'Обновляю цены и доступность…' : 'Загружаю каталог…';
  try {
    // Каталог собирается из двух источников (страница + API) — это 20-30 секунд,
    // поэтому таймаут заведомо больше: обрыв на середине выглядит как пустой каталог.
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 180000);
    const r = await fetch('/api/catalog' + (refresh ? '?refresh=1' : ''), { signal: ctrl.signal });
    clearTimeout(timer);
    const data = await r.json();
    state.models = data.models || [];
    state.favs = new Set(data.favorites || []);
    const src = data.sources || {};
    const bits = [`${state.models.length} моделей`];
    if (src.page_metadata) bits.push('цены UnoRouter');
    else if (!data.stale) bits.push('цены сейчас недоступны');
    if (src.api_models) bits.push('список API');
    if (data.stale) bits.push('⚠ показаны прошлые данные');
    sub.textContent = bits.join(' · ');
    fillVendors();
    render();
  } catch (e) {
    sub.textContent = 'Ошибка загрузки: ' + e.message;
  }
}

async function loadAgents() {
  try {
    const r = await fetch('/api/agents');
    const d = await r.json();
    state.agents = d.agents || [];
  } catch (e) { state.agents = []; }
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
    if (f.price === 'paid' && m.is_free) return false;
    if (f.vendor && m.vendor !== f.vendor) return false;
    if (f.ctx && (m.context_window || 0) < f.ctx) return false;
    if (f.pin !== '' && (m.input_price === null || m.input_price > f.pin)) return false;
    if (f.pout !== '' && (m.output_price === null || m.output_price > f.pout)) return false;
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
function row(m) {
  const isFav = state.favs.has(m.id);
  const dIn = (m.input_price != null && m.original_input_price && m.original_input_price > m.input_price)
    ? `<span class="discount">скидка ${Math.round((1 - m.input_price / m.original_input_price) * 100)}%</span>` : '';
  const dOut = (m.output_price != null && m.original_output_price && m.original_output_price > m.output_price)
    ? `<span class="discount">скидка ${Math.round((1 - m.output_price / m.original_output_price) * 100)}%</span>` : '';
  const tags = (m.is_free ? '<span class="tag free">free</span>' : '') +
    (m.supports_tools ? '<span class="tag">tools</span>' : '') +
    (m.is_reasoning ? '<span class="tag">reasoning</span>' : '');
  return `<tr data-id="${esc(m.id)}" class="${isFav ? 'fav-row' : ''}">
    <td class="c-fav"><button class="star ${isFav ? 'on' : ''}" data-fav="${esc(m.id)}" title="В избранное">★</button></td>
    <td>
      <div class="model-name">${esc(m.id)}</div>
      <div>${tags}</div>
    </td>
    <td class="vendor">${esc(m.vendor || '—')}</td>
    <td class="price">${fmtPrice(m.input_price)}${dIn}</td>
    <td class="price">${fmtPrice(m.output_price)}${dOut}</td>
    <td class="price">${fmtCtx(m.context_window)}</td>
    <td><span class="dot ${m.online ? 'on' : 'off'}"></span>${m.online ? 'доступна' : 'недоступна'}</td>
    <td class="price">${m.success_rate !== null && m.success_rate !== undefined ? m.success_rate + '%' : '—'}</td>
    <td class="price">${fmtLat(m.avg_latency_ms)}</td>
    <td class="muted">${fmtDate(m.release_ts)}</td>
    <td class="c-act">
      <div class="act">
        <button class="mini" data-check="${esc(m.id)}" ${m.is_free ? '' : 'disabled title="Проверяются только бесплатные модели"'}>Проверить</button>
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
    const r = await fetch('/api/favorite', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model: id }),
    }).then((x) => x.json());
    if (r.favorite) state.favs.add(id); else state.favs.delete(id);
    render();
    return;
  }

  const chk = ev.target.closest('[data-check]');
  if (chk) {
    const id = chk.dataset.check;
    chk.disabled = true; chk.textContent = 'Проверяю…';
    const res = document.querySelector(`[data-res="${CSS.escape(id)}"]`);
    if (res) res.textContent = '';
    try {
      const r = await fetch('/api/check', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model: id }),
      }).then((x) => x.json());
      if (r.ok) {
        chk.classList.add('ok'); chk.textContent = 'Работает';
        if (res) res.textContent = '«' + r.prompt.slice(0, 40) + '…» → ' + r.reply.slice(0, 90);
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
    openDropdown(con, con.dataset.connect);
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
        ${a.model === modelId ? '<span class="dot on"></span>' : ''}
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
        body: JSON.stringify({ model: m.id }),
      }).then((x) => x.json());
      const cell = document.querySelector(`[data-res="${CSS.escape(m.id)}"]`);
      if (r.ok) { ok++; if (cell) cell.textContent = 'Работает: ' + r.reply.slice(0, 80); }
      else { fail++; if (cell) cell.textContent = r.error || 'не отвечает'; }
    } catch (e) { fail++; }
    const b = document.querySelector(`[data-check="${CSS.escape(m.id)}"]`);
    if (b) { b.classList.toggle('ok', fail === 0 && ok > 0); }
    render();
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
  await loadRules();
  const agent = state.agents.find((a) => a.id === agentId) ||
    { id: agentId, label: agentId, model: '' };
  showModal(`
    <div class="modal-head"><h2>Подключение модели</h2><button class="icon" data-close>×</button></div>
    <div class="modal-body">
      <div class="summary">
        <div><span class="lbl">Модель</span><b>${esc(modelId)}</b></div>
        <div><span class="lbl">Агент</span><b>${esc(agent.label || agent.id)}</b>
          <span class="muted"> · сейчас: ${esc(agent.model || 'не задана')}</span></div>
      </div>
      <label class="field">Правило автопереключения
        <select id="wz-rule">
          <option value="">— без правила —</option>
          <option value="new">+ Новое правило</option>
          ${state.rules.map((r) => `<option value="${r.id}">${esc(r.name)}</option>`).join('')}
        </select>
      </label>
      <div id="wz-fields" hidden></div>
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
  sel.addEventListener('change', renderFields);

  $('#wz-go').addEventListener('click', async () => {
    const btn = $('#wz-go');
    btn.disabled = true; btn.textContent = 'Подключаю…';
    try {
      let rule = null;
      let ruleId = null;
      const v = sel.value;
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
        model: targetModel, profile: agentId,
        restart: $('#wz-restart').checked, rule_id: ruleId,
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

async function requestNotificationPermission() {
  if (!('Notification' in window)) {
    toast('Браузер не поддерживает системные уведомления', 'err');
    return 'unsupported';
  }
  const permission = await Notification.requestPermission();
  updateNotificationButton();
  toast(permission === 'granted'
    ? 'Системные уведомления разрешены'
    : 'Разрешение системных уведомлений не выдано', permission === 'granted' ? 'ok' : 'err');
  return permission;
}

function updateNotificationButton() {
  const button = $('#btn-notify-permission');
  if (!button) return;
  const permission = notificationPermission();
  button.textContent = permission === 'granted'
    ? 'Уведомления разрешены'
    : 'Разрешить системные уведомления';
  button.disabled = permission === 'granted' || permission === 'unsupported';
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

function testNotification() {
  beep();
  const ev = { id: 'test', kind: 'confirm', title: 'Проверка уведомлений hum',
    body: 'Системное уведомление и звук работают.' };
  showAlert(ev);
  systemNotification(ev);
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
      systemNotification(ev);
      beep();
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
$('#btn-notify-permission')?.addEventListener('click', requestNotificationPermission);
$('#btn-notify-test')?.addEventListener('click', testNotification);
updateNotificationButton();

/* ── старт ─────────────────────────────────────────────────────────── */
(async function start() {
  await loadAgents();
  await loadRules();
  await loadCatalog(false);
  pollEvents();
  setInterval(pollEvents, 3000);
})();