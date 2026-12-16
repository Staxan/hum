/* hum 1.2.0 — общие настройки: язык, оформление, статистика, уведомления, версии.
   Настройки хранятся в браузере и применяются после сохранения. */
(() => {
  'use strict';

  const LANGS = ['ru', 'en', 'zh'];

  /* Все строки окна настроек и панели. Индекс строки в ru/en/zh должен совпадать. */
  const WORDS = {
    ru: [
      'Общие настройки', 'Интерфейс', 'Статистика', 'Уведомления', 'Обновления', 'О плагине',
      'Отмена', 'Сохранить', 'Сохраняется в этом браузере', 'Язык панели', 'По языку браузера',
      'Оформление', 'Светлое', 'Тёмное', 'Системное', 'Период по умолчанию', '24 часа', '7 дней',
      '30 дней', 'Запросы', 'Агентов с данными',
      'Учтены сессии, начатые за выбранный период, по всем моделям агента.',
      'Звук событий', 'Уведомления в панели', 'Проверить уведомление', 'Тестовое уведомление hum',
      'Версии совпадают', 'Версии различаются. Обновите страницу и проверьте перезапуск Gateway.',
      'Доступна новая версия', 'Сервер', 'Проверить версии', 'Проверяю…',
      'Проверка не удалась. Показаны предыдущие данные.', 'Обзор', 'Агенты', 'Провайдеры',
      'Данные на', 'Панель управления агентами и провайдерами Hermes', 'Закрыть', 'Открыть проект',
      'Уведомления выключены', 'Сводка', 'Настройки панели не изменяют профили агентов.',
      'Открыть локальную проверку', 'Проверено', 'Настройки',
      'Ветка master отличается от установленной версии', 'Разрешить системные уведомления',
      'Системные уведомления', 'Доступ к уведомлениям закрыт', 'Сохранить не удалось',
      'Открыть настройки', 'Сервер недоступен', 'Проверка GitHub по кнопке',
      'Уведомления разрешены', 'Не удалось загрузить статистику',
    ],
    en: [
      'General settings', 'Interface', 'Statistics', 'Notifications', 'Updates', 'About',
      'Cancel', 'Save', 'Saved in this browser', 'Panel language', 'Browser language',
      'Appearance', 'Light', 'Dark', 'System', 'Default period', '24 hours', '7 days',
      '30 days', 'Requests', 'Agents with data',
      'Includes sessions started in the selected period across all models.',
      'Event sound', 'In-app notifications', 'Test notification', 'Test notification from hum',
      'Versions match', 'Versions differ. Refresh the page and check the Gateway restart.',
      'Update available', 'Server', 'Check versions', 'Checking...',
      'Check failed. Showing previous data.', 'Overview', 'Agents', 'Providers',
      'Data as of', 'Manage Hermes agents and providers', 'Close', 'View project',
      'Notifications are off', 'Summary', 'Panel settings do not change agent profiles.',
      'Open local version check', 'Checked', 'Settings',
      'The master branch differs from the installed version', 'Allow system notifications',
      'System notifications', 'Notifications are blocked', 'Could not save',
      'Open settings', 'Server unavailable', 'Check GitHub on demand',
      'Notifications allowed', 'Could not load statistics',
    ],
    zh: [
      '通用设置', '界面', '统计', '通知', '更新', '关于插件',
      '取消', '保存', '保存在此浏览器中', '界面语言', '跟随浏览器',
      '外观', '浅色', '深色', '跟随系统', '默认统计周期', '24 小时', '7 天',
      '30 天', '请求数', '有数据的智能体',
      '包含所选时间段内开始的会话，涵盖全部模型。',
      '事件提示音', '应用内通知', '测试通知', 'hum 测试通知',
      '版本一致', '版本不一致，请刷新页面并确认网关已重启。',
      '有新版本', '服务器', '检查版本', '检查中…',
      '检查失败，显示上次数据。', '概览', '智能体', '提供商',
      '数据时间', '管理 Hermes 智能体和提供商', '关闭', '查看项目',
      '通知已关闭', '摘要', '面板设置不会更改智能体配置。',
      '打开本地版本检查', '检查时间', '设置',
      '主分支与已安装版本不同', '允许系统通知',
      '系统通知', '通知已被阻止', '无法保存',
      '打开设置', '服务器不可用', '按需检查 GitHub',
      '已允许通知', '无法加载统计信息',
    ],
  };

  const PATHS = [
    'M3 5h18M3 12h18M3 19h18M8 3v4M16 10v4M10 17v4',
    'M4 3v17h17M9 15V9M14 15V5M19 15v-3',
    'M5 10a7 7 0 0 1 14 0v4l2 3H3l2-3zM10 20q2 3 4 0',
    'M21 11A9 9 0 1 0 18 19M21 4v7h-7',
    'M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20M12 11v6M12 7v.5',
    'M10 2h4l1 3 3-1 2 3-2 3 3 1v3l-3 1 2 3-2 2-3-1-1 3h-4l-1-3-3 1-2-2 2-3-3-1v-3l3-1-2-3 2-3 3 1zM15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0',
  ];
  const icon = i => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" ` +
    `stroke-linejoin="round" stroke-width="1.65" aria-hidden="true"><path d="${PATHS[i]}"/></svg>`;

  const modal = $('#settings'), find = s => modal.querySelector(s);
  const data = { ui: $('header small').textContent.trim(), api: '', git: '', date: '', agents: 0 };
  let tab = 0, t = WORDS.ru, busy = false, error = false, draft, stats = null, statId = 0;

  /* Текущие значения настроек из localStorage и селектора периода. */
  function readPrefs() {
    return {
      days: Number($('#period').value),
      sound: localStorage.getItem('hum-sound') !== 'false',
      system: localStorage.getItem('hum-system') !== 'false',
      lang: localStorage.getItem('hum-lang') || 'ru',
      theme: localStorage.getItem('hum-theme') || 'dark',
    };
  }

  /* Язык из настройки: auto — по языку браузера, неизвестный — английский. */
  function resolveLang(value) {
    const raw = value === 'auto' ? String(navigator.language || 'ru') : String(value || 'ru');
    const lang = raw.split('-')[0].toLowerCase();
    return LANGS.includes(lang) ? lang : 'en';
  }

  function setLanguage(value) {
    const lang = resolveLang(value);
    document.documentElement.lang = lang;
    t = WORDS[lang];
    if (window.humI18n) window.humI18n.set(lang);
    $('#gear').title = t[51];
    $('#gear').setAttribute('aria-label', t[51]);
  }

  function apply() {
    setLanguage(draft.lang);
    applyTheme(draft.theme);
    $('#version-warning').textContent = data.api ? t[27] : t[52];
  }

  function draw() {
    const period = t[16 + [1, 7, 30].indexOf(draft.days)];
    data.agents = state.agents.length;
    for (const [id, i] of Object.entries({ title: 0, cancel: 6, save: 7, note: 8 })) {
      find('#settings-' + id).textContent = t[i];
    }
    find('#settings-close').setAttribute('aria-label', t[38]);

    find('nav').innerHTML = PATHS.slice(0, 5).map((_, i) =>
      `<button data-tab="${i}" aria-pressed="${i === tab}" class="${i === tab ? 'chosen' : ''}">` +
      `${icon(i)}${t[i + 1]}</button>`).join('');

    const row = (label, control) => `<div class="row"><span>${label}</span>${control}</div>`;
    const choices = (key, values, start) => `<div class="options">${values.map((v, i) =>
      `<button data-id="${v}" data-pref="${key}" aria-pressed="${draft[key] === v}" ` +
      `class="${draft[key] === v ? 'chosen' : ''}">${t[start + i]}</button>`).join('')}</div>`;
    const toggle = (key, i) => row(t[i],
      `<input type="checkbox" role="switch" aria-label="${t[i]}" id="${key}" ${draft[key] ? 'checked' : ''}>`);

    const status = !data.api ? t[52]
      : data.ui !== data.api ? t[27]
        : error ? t[32]
          : !data.git ? t[53]
            : data.ui === data.git ? t[26]
              : data.git.localeCompare(data.ui, 'en', { numeric: true }) > 0 ? t[28] : t[46];
    const warning = error || data.api !== data.ui || (data.git && data.git !== data.ui);
    const check = `<button id="check-version" ${busy ? 'disabled' : ''}>${busy ? t[31] : t[30]}</button>`;
    const permission = notificationPermission();
    const summary = stats === false ? t[55] : !stats ? '…'
      : `${t[19]} · ${period}<b class="metric">${stats.value}</b>` +
        `<p>${t[20]} · ${stats.count}/${stats.total}</p>`;

    const sections = [
      row(t[9], `<select aria-label="${t[9]}">${['auto', 'ru', 'en', 'zh'].map((v, i) =>
        `<option value="${v}" ${draft.lang === v ? 'selected' : ''}>` +
        `${[t[10], 'Русский', 'English', '简体中文'][i]}</option>`).join('')}</select>`) +
      row(t[11], choices('theme', ['light', 'dark', 'auto'], 12)) +
      `<div class="box"><small>${t[41]}</small><div class="bar" style="padding:10px 0 0;border:0">` +
      `<b>${t[34]} · ${data.agents}</b><span class="tag">${period}</span></div></div>`,

      row(t[15], choices('days', [1, 7, 30], 16)) +
      `<div class="box">${summary}</div><p>${t[21]}</p>`,

      toggle('sound', 22) + toggle('system', 48) +
      `<div class="row"><button id="btn-notify-permission" ${permission === 'granted' ? 'disabled' : ''}>` +
      `${permission === 'granted' ? t[54] : t[47]}</button>` +
      `<button id="btn-notify-test">${t[24]}</button></div><p role="status" id="notice"></p>`,

      `<div class="box"><div id="version-status" role="status" class="${!warning ? '' : 'warn'}">${status}</div>` +
      `${data.date ? `<time>${t[44]} ${data.date}</time>` : ''}</div>` +
      [[t[1], data.ui], [t[29], data.api], ['GitHub · master', data.git]]
        .map(([k, v]) => `<div class="row mini">${k}<b>${esc(v || '—')}</b></div>`).join('') +
      `<div style="margin-top:14px">${check}</div>`,

      `<div class="box"><strong>hum</strong> <span class="tag">${data.ui}</span><p>${t[37]}</p></div>` +
      `<div class="row">Staxan/hum <a href="https://github.com/Staxan/hum" target="_blank" rel="noopener">` +
      `${t[39]} ↗</a></div><p>${t[42]}</p>`,
    ];
    find('section').innerHTML = `<h3>${t[tab + 1]}</h3>` + sections[tab];
  }

  /* Статистика за выбранный в черновике период (запросы агентов). */
  async function loadStats() {
    const id = ++statId;
    stats = null; draw();
    try {
      const result = await apiJson('/api/agents?days=' + draft.days);
      if (!Array.isArray(result.agents)) throw Error();
      if (id !== statId) return;
      const values = result.agents.map(a => a.requests).filter(Number.isFinite);
      stats = {
        value: values.length
          ? values.reduce((a, b) => a + b, 0).toLocaleString(document.documentElement.lang) : '—',
        count: values.length,
        total: result.agents.length,
      };
    } catch { if (id === statId) stats = false; }
    if (id === statId && modal.open && tab === 1) draw();
  }

  /* Версия из локального API или манифеста на GitHub; при ошибке — пустая строка. */
  async function getVersion(path) {
    try {
      const r = await fetch('/api/' + path, { cache: 'no-store', signal: AbortSignal.timeout(12000) });
      const v = (await r.json()).version;
      return r.ok && /^\d+\.\d+\.\d+$/.test(v) ? v : '';
    } catch { return ''; }
  }

  let healthId = 0;
  async function health() {
    const id = ++healthId;
    const version = await getVersion('health');
    if (id !== healthId) return;
    data.api = version;
    $('#version-warning').hidden = data.ui === version;
    $('#version-warning').textContent = t[version ? 27 : 52];
    if (modal.open && tab === 3) draw();
  }

  async function checkVersions() {
    busy = true; error = false; draw();
    const [, git] = await Promise.all([health(), getVersion('update-version')]);
    busy = false; error = !git;
    if (git) {
      data.git = git;
      data.date = new Date().toLocaleString(document.documentElement.lang);
    }
    if (modal.open && tab === 3) draw();
  }

  function openSettings(page = 0) {
    draft = readPrefs();
    tab = page;
    apply();
    draw();
    modal.showModal();
    health();
  }

  /* Закрытие без сохранения возвращает прежние язык и тему. */
  function cancel() {
    draft = readPrefs();
    apply();
    modal.close();
  }

  $('#gear').onclick = () => openSettings();
  $('#version-warning').onclick = () => openSettings(3);

  modal.oncancel = e => { e.preventDefault(); cancel(); };
  modal.onchange = e => {
    if (e.target.matches('select')) {
      draft.lang = e.target.value;
      apply();
      draw();
      find('select').focus();
    } else if (e.target.matches('input')) {
      draft[e.target.id] = e.target.checked;
    }
  };
  modal.onclick = async e => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.hasAttribute('data-tab')) {
      tab = Number(b.dataset.tab);
      if (tab === 1) loadStats(); else draw();
      find(`[data-tab="${tab}"]`).focus();
      return;
    }
    if (b.dataset.pref) {
      const key = b.dataset.pref;
      draft[key] = key === 'days' ? Number(b.dataset.id) : b.dataset.id;
      if (key === 'days') loadStats(); else { apply(); draw(); }
      find(`[data-id="${b.dataset.id}"]`).focus();
      return;
    }
    switch (b.id) {
      case 'check-version': return checkVersions();
      case 'settings-close': case 'settings-cancel': return cancel();
      case 'btn-notify-test':
        if (draft.sound) beep();
        if (draft.system) systemNotification({ title: t[25] });
        find('#notice').textContent =
          draft.system && notificationPermission() !== 'granted' ? t[49] : t[25];
        break;
      case 'btn-notify-permission': {
        let ok = false;
        try { ok = (await requestNotificationPermission()) === 'granted'; } catch { ok = false; }
        if (!b.isConnected) return;
        if (ok) { draft.system = true; draw(); }
        find('#notice').textContent = t[ok ? 54 : 49];
        break;
      }
      case 'settings-save':
        try {
          const changed = Number($('#period').value) !== draft.days;
          for (const key of ['lang', 'theme', 'sound', 'system']) {
            localStorage.setItem('hum-' + key, draft[key]);
          }
          period(String(draft.days));
          modal.close();
          if (changed) loadAgents();
        } catch { find('#settings-note').textContent = t[50]; }
        break;
    }
  };

  prefersLight.onchange = () => { if (draft) applyTheme(draft.theme); };

  /* Язык из сохранённых настроек применяется сразу при загрузке страницы. */
  setLanguage(localStorage.getItem('hum-lang') || 'ru');
})();
