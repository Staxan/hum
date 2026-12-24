/* hum 2.0.0 — переводы панели. Ключ словаря — текст на русском, поэтому
   новые языки и строки добавляются здесь, без изменения логики интерфейса. */
(() => {
  'use strict';

  /* [русский, английский, китайский] */
  const PAIRS = [
    ['hum 2.0.0 — Агенты и провайдеры', 'hum 2.0.0 — Agents and providers', 'hum 2.0.0 — 智能体与提供商'],
    ['Каталоги', 'Catalogs', '目录'],
    ['＋ Добавить провайдера', '＋ Add provider', '＋ 添加提供商'],
    ['Журнал', 'Journal', '日志'],
    ['Настройки', 'Settings', '设置'],
    ['Обзор', 'Overview', '概览'],
    ['Агенты', 'Agents', '智能体'],
    ['Провайдеры', 'Providers', '提供商'],
    ['Период', 'Period', '时间段'],
    ['24 часа', '24 hours', '24 小时'],
    ['7 дней', '7 days', '7 天'],
    ['30 дней', '30 days', '30 天'],
    ['☷ Список', '☷ List', '☷ 列表'],
    ['Обновить обзор', 'Refresh overview', '刷新概览'],
    ['Можно перенести секреты агентов', 'Agent secrets can be migrated', '可以迁移智能体密钥'],
    ['Загрузка…', 'Loading…', '加载中…'],
    ['По сессиям, начатым за период, по всем моделям агента. Прочерк означает отсутствие данных.',
      'By sessions started in the period, across all agent models. A dash means no data.',
      '按所选时间段内开始的会话统计，涵盖智能体的全部模型。短横线表示没有数据。'],
    ['Кружок закрепляет вкладку · тяните за ⠿ для сортировки',
      'The circle pins a tab · drag ⠿ to reorder', '圆点可固定标签页 · 拖动 ⠿ 可排序'],
    ['Обновить данные', 'Refresh data', '刷新数据'],
    ['Проверить все бесплатные', 'Check all free', '检查所有免费模型'],
    ['Правила', 'Rules', '规则'],
    ['Поиск по модели или провайдеру…', 'Search model or provider…', '搜索模型或提供商…'],
    ['Модальность', 'Modality', '模态'],
    ['Все', 'All', '全部'],
    ['Текст', 'Text', '文本'],
    ['Изображение', 'Image', '图像'],
    ['Аудио', 'Audio', '音频'],
    ['Видео', 'Video', '视频'],
    ['Эмбеддинги', 'Embeddings', '嵌入'],
    ['Цена', 'Price', '价格'],
    ['Бесплатные', 'Free', '免费'],
    ['Платные', 'Paid', '付费'],
    ['Нет цены', 'No price', '无价格'],
    ['Контекст от', 'Context from', '上下文不少于'],
    ['токенов', 'tokens', '个 token'],
    ['Цена ввода до', 'Input price up to', '输入价格不高于'],
    ['Цена вывода до', 'Output price up to', '输出价格不高于'],
    ['Инструменты', 'Tools', '工具'],
    ['Вызов функций', 'Function calling', '函数调用'],
    ['Зрение', 'Vision', '视觉'],
    ['Рассуждения', 'Reasoning', '推理'],
    ['Кэш', 'Cache', '缓存'],
    ['Только доступные', 'Available only', '仅限可用'],
    ['Все провайдеры', 'All providers', '全部提供商'],
    ['Сортировка: провайдер', 'Sort: provider', '排序：提供商'],
    ['Сортировка: имя', 'Sort: name', '排序：名称'],
    ['Контекст: по убыванию', 'Context: high to low', '上下文：从高到低'],
    ['Цена ввода: по возрастанию', 'Input price: low to high', '输入价格：从低到高'],
    ['Цена вывода: по возрастанию', 'Output price: low to high', '输出价格：从低到高'],
    ['Задержка: по возрастанию', 'Latency: low to high', '延迟：从低到高'],
    ['Только избранное', 'Favorites only', '仅收藏'],
    ['Избранное', 'Favorites', '收藏'],
    ['Модель', 'Model', '模型'],
    ['Провайдер', 'Provider', '提供商'],
    ['Ввод', 'Input', '输入'],
    ['Вывод', 'Output', '输出'],
    ['Контекст', 'Context', '上下文'],
    ['Доступность', 'Availability', '可用性'],
    ['Успешность', 'Success rate', '成功率'],
    ['Задержка', 'Latency', '延迟'],
    ['Выпущено', 'Released', '发布时间'],
    ['Действия', 'Actions', '操作'],
    ['Ничего не найдено', 'Nothing found', '未找到任何内容'],
    ['Проверить', 'Check', '检查'],
    ['Подключить', 'Connect', '连接'],
    ['Модель не назначена', 'No model assigned', '未分配模型'],
    ['Выбрать модель', 'Choose model', '选择模型'],
    ['Токены', 'Tokens', 'Token'],
    ['Запросы', 'Requests', '请求'],
    ['Списано', 'Spent', '已扣费'],
    ['Запущен', 'Running', '运行中'],
    ['Остановлен', 'Stopped', '已停止'],
    ['Статус неизвестен', 'Status unknown', '状态未知'],
    ['Настройки агента', 'Agent settings', '智能体设置'],
    ['Агенты не найдены', 'No agents found', '未找到智能体'],
    ['Подключений пока нет', 'No connections yet', '暂无连接'],
    ['Выберите UnoRouter, Xingchi или другой API.', 'Choose UnoRouter, Xingchi or another API.',
      '选择 UnoRouter、Xingchi 或其他 API。'],
    ['Добавить подключение', 'Add connection', '添加连接'],
    ['Изменить', 'Edit', '编辑'],
    ['Удалить', 'Delete', '删除'],
    ['Выключить', 'Disable', '停用'],
    ['Включить', 'Enable', '启用'],
    ['Каталог →', 'Catalog →', '目录 →'],
    ['Открепить', 'Unpin', '取消固定'],
    ['Закрепить', 'Pin', '固定'],
    ['Выключен', 'Disabled', '已停用'],
    ['Нет ключа', 'No key', '无密钥'],
    ['Используется', 'In use', '使用中'],
    ['Управляется в профиле', 'Managed in profile', '在配置文件中管理'],
    ['Поднять выше', 'Move up', '上移'],
    ['не проверена', 'not checked', '未检查'],
    ['доступна', 'available', '可用'],
    ['недоступна', 'unavailable', '不可用'],
    ['Проверяются только бесплатные модели', 'Only free models can be checked', '只能检查免费模型'],
    ['В избранное', 'Add to favorites', '加入收藏'],
    ['не запущен', 'not running', '未运行'],
    ['не задана', 'not set', '未设置'],
    ['сейчас:', 'now:', '当前：'],
    ['Выберите агента', 'Choose an agent', '选择智能体'],
    ['Отмена', 'Cancel', '取消'],
    ['Сохранить', 'Save', '保存'],
    ['Закрыть', 'Close', '关闭'],
    ['Правила автопереключения', 'Auto-switch rules', '自动切换规则'],
    ['Журнал действий', 'Action journal', '操作日志'],
    ['Время', 'Time', '时间'],
    ['Правило', 'Rule', '规则'],
    ['Агент', 'Agent', '智能体'],
    ['Событие', 'Event', '事件'],
    ['Модели', 'Models', '模型'],
    ['Сообщение', 'Message', '消息'],
    ['Записей пока нет', 'No records yet', '暂无记录'],
    ['Открыть', 'Open', '打开'],
    ['Пользовательский', 'Custom', '自定义'],
    ['Из профилей · неполный список', 'From profiles · partial list', '来自配置文件 · 不完整列表'],
    ['Заданы вручную', 'Set manually', '手动设置'],
    ['Список API', 'API list', 'API 列表'],
    ['Каталог UnoRouter', 'UnoRouter catalog', 'UnoRouter 目录'],
    ['Прокси', 'Proxy', '代理'],
    ['Тип подключения', 'Connection type', '连接类型'],
    ['Без прокси', 'No proxy', '不使用代理'],
    ['Хост', 'Host', '主机'],
    ['Порт', 'Port', '端口'],
    ['Логин', 'Login', '用户名'],
    ['Пароль', 'Password', '密码'],
    ['Проверить IP', 'Check IP', '检查 IP'],
    ['Перенос секретов', 'Secret migration', '密钥迁移'],
    ['Подождите…', 'Please wait…', '请稍候…'],
    ['▦ Карточки', '▦ Cards', '▦ 卡片'],
    ['Добавить провайдера', 'Add provider', '添加提供商'],
    ['Изменить подключение', 'Edit connection', '编辑连接'],
    ['Подключение к API', 'API connection', 'API 连接'],
    ['Другой API', 'Other API', '其他 API'],
    ['Название', 'Name', '名称'],
    ['Базовый URL', 'Base URL', '基础 URL'],
    ['Протокол', 'Protocol', '协议'],
    ['API-ключ', 'API key', 'API 密钥'],
    ['Список моделей', 'Model list', '模型列表'],
    ['Источник', 'Source', '来源'],
    ['Загрузить через /models', 'Load via /models', '通过 /models 加载'],
    ['Указать вручную', 'Enter manually', '手动输入'],
    ['Проверка модели', 'Model check', '模型检查'],
    ['Модель для короткого запроса', 'Model for short request', '用于短请求的模型'],
    ['Подтверждение', 'Confirmation', '确认'],
    ['Назад', 'Back', '返回'],
    ['Далее →', 'Next →', '下一步 →'],
    ['Сохранить изменения', 'Save changes', '保存更改'],
    ['Правило автопереключения', 'Auto-switch rule', '自动切换规则'],
    ['— без правила —', '— no rule —', '— 无规则 —'],
    ['+ Новое правило', '+ New rule', '+ 新规则'],
    ['Перезагрузить Hermes после подключения', 'Restart Hermes after connecting', '连接后重启 Hermes'],
    ['Модели агентов останутся прежними.', 'Agent models stay unchanged.', '智能体模型保持不变。'],
    ['Проверка модели может тарифицироваться провайдером.', 'Model check may be billed by the provider.',
      '模型检查可能由提供商计费。'],
    ['Перезагрузка затрагивает все gateway сразу — агенты не отвечают 10–30 секунд.',
      'Restart affects all gateways at once — agents are unresponsive for 10–30 seconds.',
      '重启会同时影响所有 gateway——智能体将 10–30 秒无响应。'],
    ['Ключ только для проверяемой модели', 'Key only for the tested model', '密钥仅用于被检查的模型'],
    ['Ключ провайдера', 'Provider key', '提供商密钥'],
    ['Провайдер', 'Provider', '提供商'],
    ['Сохранить ключ', 'Save key', '保存密钥'],
    ['Вставьте ключ API', 'Paste the API key', '粘贴 API 密钥'],
    ['Ключ уже сохранён для этого провайдера', 'Key is already saved for this provider', '该提供商的密钥已保存'],
    ['Ключ для этого провайдера не задан', 'No key for this provider', '未设置该提供商的密钥'],
    ['Сохраняю…', 'Saving…', '保存中…'],
    ['Ключ сохранён', 'Key saved', '密钥已保存'],
    ['Если /models не поддерживается, укажите модели вручную.',
      'If /models is not supported, enter models manually.', '如果不支持 /models，请手动输入模型。'],
    ['ID моделей по одному в строке', 'Model IDs, one per line', '模型 ID，每行一个'],
    ['Выбранная модель получит короткое сообщение. Возможны расходы по тарифу провайдера.',
      'The selected model receives a short message. Provider charges may apply.',
      '所选模型将收到一条短消息。可能产生提供商费用。'],
    ['✓ Модель ответила. При сохранении запрос повторится и может быть платным.',
      '✓ The model responded. On save the request repeats and may be billed.',
      '✓ 模型已响应。保存时会再次请求，可能计费。'],
    ['Для запросов будет использован прокси выбранного агента.',
      "Requests will use the selected agent's proxy.", '请求将使用所选智能体的代理。'],
    ['Оставьте пустым, чтобы сохранить ключ', 'Leave empty to keep the key', '留空以保留密钥'],
    ['Провайдер используется агентами. Проверьте настройки перед сохранением.',
      'The provider is used by agents. Check settings before saving.', '该提供商正被智能体使用。保存前请检查设置。'],
    ['Провайдер используется агентами.', 'The provider is used by agents.', '该提供商正被智能体使用。'],
    ['Название правила', 'Rule name', '规则名称'],
    ['Переключать на', 'Switch to', '切换到'],
    ['— выберите модель —', '— choose a model —', '— 选择模型 —'],
    ['Порог входа, $ за 1M', 'Input threshold, $ per 1M', '输入阈值，$ / 1M'],
    ['Порог выхода, $ за 1M', 'Output threshold, $ per 1M', '输出阈值，$ / 1M'],
    ['При превышении', 'When exceeded', '超过时'],
    ['Переключить на другую модель', 'Switch to another model', '切换到其他模型'],
    ['Уведомить и поставить профиль на паузу', 'Notify and pause the profile', '通知并暂停配置文件'],
    ['Проверять каждые, мин', 'Check every, min', '检查间隔，分钟'],
    ['Целевая модель:', 'Target model:', '目标模型：'],
    ['Подключение модели', 'Model connection', '模型连接'],
    ['Правил пока нет. Создайте правило в мастере подключения.',
      'No rules yet. Create a rule in the connection wizard.', '暂无规则。请在连接向导中创建规则。'],
    ['активно', 'active', '已启用'],
    ['выключено', 'disabled', '已停用'],
    ['не подключено', 'not connected', '未连接'],
    ['Не удалось сохранить', 'Could not save', '无法保存'],
    ['Не удалось удалить', 'Could not delete', '无法删除'],
    ['Правило удалено', 'Rule deleted', '规则已删除'],
    ['Правило сохранено; применится на следующей проверке',
      'Rule saved; it applies on the next check', '规则已保存，将在下次检查时生效'],
    ['Продолжить на целевой модели', 'Continue with the target model', '继续使用目标模型'],
    ['Переключить', 'Switch', '切换'],
    ['Не удалось выполнить', 'Could not complete', '无法执行'],
    ['Цена целевой модели вышла за порог. Агент:', 'The target model price exceeded the threshold. Agent:',
      '目标模型价格超过阈值。智能体：'],
    ['Профиль приостановлен.', 'Profile paused.', '配置文件已暂停。'],
    ['Ответ не JSON', 'Response is not JSON', '响应不是 JSON'],
    ['Не удалось выполнить запрос', 'Could not complete the request', '无法执行请求'],
    ['В конфигурации', 'In config', '在配置中'],
    ['В окружении', 'In environment', '在环境中'],
    ['Старый формат', 'Legacy format', '旧格式'],
    ['Отсутствует', 'Missing', '缺失'],
    ['Конфликт', 'Conflict', '冲突'],
    ['Проверяю…', 'Checking…', '检查中…'],
    ['Нет секретов для переноса', 'No secrets to migrate', '无需迁移的密钥'],
    ['Перенести', 'Migrate', '迁移'],
    ['Переношу…', 'Migrating…', '迁移中…'],
    ['Секрет перенесён', 'Secret migrated', '密钥已迁移'],
    ['Не удалось перенести секрет. Откройте настройки повторно.',
      'Could not migrate the secret. Reopen settings.', '无法迁移密钥。请重新打开设置。'],
    ['Не удалось проверить секреты.', 'Could not check secrets.', '无法检查密钥。'],
    ['Данные входа сохранены. Оставьте оба поля пустыми для прежнего адреса.',
      'Login is saved. Leave both fields empty to keep the current address.',
      '登录信息已保存。两栏留空即保持原地址。'],
    ['Удалить логин и пароль', 'Delete login and password', '删除用户名和密码'],
    ['Внешний IP', 'External IP', '外部 IP'],
    ['Прокси сохранён', 'Proxy saved', '代理已保存'],
    ['Не удалось прочитать настройки прокси.', 'Could not read proxy settings.', '无法读取代理设置。'],
    ['Проверьте адрес, порт и данные входа.', 'Check the host, port and credentials.', '请检查主机、端口和登录信息。'],
    ['Не удалось загрузить агентов.', 'Could not load agents.', '无法加载智能体。'],
    ['Не удалось загрузить провайдеров.', 'Could not load providers.', '无法加载提供商。'],
    ['Проверка отправит запрос модели. Возможны расходы. Продолжить?',
      'The check sends a model request. Charges may apply. Continue?', '检查将发送模型请求。可能产生费用。继续？'],
    ['Выберите агента для проверки', 'Choose an agent to check', '选择要检查的智能体'],
    ['Бесплатных моделей нет', 'No free models', '没有免费模型'],
    ['Работает', 'Works', '可用'],
    ['Ошибка', 'Error', '错误'],
    ['не отвечает', 'not responding', '无响应'],
    ['Запрос не подтверждён', 'Request was not confirmed', '请求未确认'],
    ['Не удалось подтвердить сохранение', 'Could not confirm the save', '无法确认保存'],
    ['Укажите название правила', 'Enter a rule name', '请输入规则名称'],
    ['Не удалось сохранить правило', 'Could not save the rule', '无法保存规则'],
    ['Не удалось подключить', 'Could not connect', '无法连接'],
    ['Укажите уникальное название', 'Enter a unique name', '请输入唯一的名称'],
    ['Нужен HTTPS-адрес без ключей и параметров', 'HTTPS address without credentials or parameters required',
      '需要不含密钥和参数的 HTTPS 地址'],
    ['Укажите API-ключ', 'Enter the API key', '请输入 API 密钥'],
    ['При изменении адреса укажите новый ключ API', 'When changing the address, enter a new API key',
      '更改地址时请输入新的 API 密钥'],
    ['Список пуст. Укажите хотя бы одну модель вручную.', 'The list is empty. Enter at least one model manually.',
      '列表为空。请至少手动输入一个模型。'],
    ['Проверена', 'Checked', '已检查'],
    ['Изменения сохранены', 'Changes saved', '更改已保存'],
    ['Провайдер добавлен', 'Provider added', '提供商已添加'],
    ['Общий gateway перезапущен и готов', 'Shared gateway restarted and ready', '共享 gateway 已重启并就绪'],
    ['Перезапуск gateway ещё выполняется; проверьте журнал операций',
      'Gateway restart is still running; check the operation journal', 'gateway 重启仍在进行，请查看操作日志'],
    ['неизвестная ошибка', 'unknown error', '未知错误'],
  ];

  /* Правила для текста с числами и именами. */
  const RULES = {
    en: [
      [/^Показано (\d+) из (\d+) · избранных (\d+)$/, 'Showing $1 of $2 · favorites $3'],
      [/^(\d+) моделей$/, '$1 models'],
      [/^скидка (\d+)%$/, 'discount $1%'],
      [/^Ошибка загрузки: (.*)$/, 'Load error: $1'],
      [/^Проверка не прошла: (.*)$/, 'Check failed: $1'],
      [/^Проверяю (\d+)\/(\d+)…$/, 'Checking $1/$2…'],
      [/^Готово: работают (\d+), не отвечают (\d+)$/, 'Done: $1 ok, $2 failed'],
      [/^(\d+) с моделью$/, '$1 with model'],
      [/^Настройки · (.*)$/, 'Settings · $1'],
      [/^Модели · (.*)$/, 'Models · $1'],
      [/^Агенты · (\d+)$/, 'Agents · $1'],
      [/^ШАГ (\d+) ИЗ (\d+)$/, 'STEP $1 OF $2'],
      [/^Внешний IP · (.*)$/, 'External IP · $1'],
      [/^Работает: (.*)$/, 'Works: $1'],
      [/^(.+) — модель отвечает$/, '$1 — model responds'],
      [/^(.+): (.+) подключена$/, '$1: $2 connected'],
      [/^Переключено на (.*)$/, 'Switched to $1'],
      [/^Работа продолжена на (.*)$/, 'Resumed with $1'],
      [/^Правило «(.*)»$/, 'Rule "$1"'],
      [/^Перенести секрет «(.*)» агента (.*)\?$/, 'Migrate secret "$1" of agent $2?'],
      [/^Изменения вступят в силу на следующей проверке — через (\d+) мин\.$/,
        'Changes take effect on the next check — in $1 min.'],
      [/^вход ≤ (.*) · выход ≤ (.*) · (.*)$/, 'input ≤ $1 · output ≤ $2 · $3'],
      [/^от (.+) · (\d+) (?:канал|канала|каналов)$/, 'from $1 · $2 channels'],
      [/^от (.+) \/ запрос · (\d+) (?:канал|канала|каналов)$/, 'from $1 / request · $2 channels'],
      [/^цены (.+)$/, 'prices $1'],
      [/^Переключить на (.+)\?$/, 'Switch to $1?'],
      [/^\?$/, '?'],
    ],
    zh: [
      [/^Показано (\d+) из (\d+) · избранных (\d+)$/, '显示 $1 / $2 · 收藏 $3'],
      [/^(\d+) моделей$/, '$1 个模型'],
      [/^скидка (\d+)%$/, '折扣 $1%'],
      [/^Ошибка загрузки: (.*)$/, '加载错误：$1'],
      [/^Проверка не прошла: (.*)$/, '检查失败：$1'],
      [/^Проверяю (\d+)\/(\d+)…$/, '检查中 $1/$2…'],
      [/^Готово: работают (\d+), не отвечают (\d+)$/, '完成：可用 $1，无响应 $2'],
      [/^(\d+) с моделью$/, '$1 个已分配模型'],
      [/^Настройки · (.*)$/, '设置 · $1'],
      [/^Модели · (.*)$/, '模型 · $1'],
      [/^Агенты · (\d+)$/, '智能体 · $1'],
      [/^ШАГ (\d+) ИЗ (\d+)$/, '第 $1 步，共 $2 步'],
      [/^Внешний IP · (.*)$/, '外部 IP · $1'],
      [/^Работает: (.*)$/, '可用：$1'],
      [/^(.+) — модель отвечает$/, '$1 — 模型已响应'],
      [/^(.+): (.+) подключена$/, '$1: $2 已连接'],
      [/^Переключено на (.*)$/, '已切换到 $1'],
      [/^Работа продолжена на (.*)$/, '已继续使用 $1'],
      [/^Правило «(.*)»$/, '规则「$1」'],
      [/^Перенести секрет «(.*)» агента (.*)\?$/, '迁移智能体 $2 的密钥「$1」？'],
      [/^Изменения вступят в силу на следующей проверке — через (\d+) мин\.$/,
        '更改将在下次检查时生效——$1 分钟后。'],
      [/^вход ≤ (.*) · выход ≤ (.*) · (.*)$/, '输入 ≤ $1 · 输出 ≤ $2 · $3'],
      [/^от (.+) · (\d+) (?:канал|канала|каналов)$/, '起 $1 · $2 个渠道'],
      [/^от (.+) \/ запрос · (\d+) (?:канал|канала|каналов)$/, '起 $1 / 次 · $2 个渠道'],
      [/^цены (.+)$/, '价格 $1'],
      [/^Переключить на (.+)\?$/, '切换到 $1？'],
      [/^\?$/, '？'],
    ],
  };

  const DICT = { en: Object.create(null), zh: Object.create(null) };
  for (const [ru, en, zh] of PAIRS) { DICT.en[ru] = en; DICT.zh[ru] = zh; }

  const ATTRS = ['placeholder', 'title', 'aria-label'];
  let lang = 'ru';

  function tr(text) {
    if (lang === 'ru' || !text) return text;
    const dict = DICT[lang];
    if (dict && Object.prototype.hasOwnProperty.call(dict, text)) return dict[text];
    for (const [re, out] of RULES[lang] || []) if (re.test(text)) return text.replace(re, out);
    return text;
  }

  function inSettings(node) {
    const el = node.nodeType === 1 ? node : node.parentElement;
    return !!(el && el.closest && el.closest('#settings'));
  }

  function applyText(node) {
    if (inSettings(node)) return;
    // Запоминаем исходный русский текст, чтобы вернуть его при смене языка.
    if (node.__humSrc === undefined) node.__humSrc = node.nodeValue;
    const src = node.__humSrc;
    const m = /^(\s*)([\s\S]*?)(\s*)$/.exec(src);
    if (!m || !m[2]) return;
    const out = tr(m[2]);
    const next = out === m[2] ? src : m[1] + out + m[3];
    if (node.nodeValue !== next) node.nodeValue = next;
  }

  function applyAttr(el, name) {
    if (inSettings(el)) return;
    if (!el.__humAttr) el.__humAttr = {};
    if (el.__humAttr[name] === undefined) el.__humAttr[name] = el.getAttribute(name);
    const src = el.__humAttr[name];
    if (src === null) return;
    const out = tr(src);
    if (el.getAttribute(name) !== out) el.setAttribute(name, out);
  }

  function walk(root) {
    if (!root) return;
    if (root.nodeType === 3) { applyText(root); return; }
    if (root.nodeType !== 1 && root.nodeType !== 11) return;
    if (root.nodeType === 1 && root.id === 'settings') return;
    const iterator = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = iterator.nextNode(); n; n = iterator.nextNode()) applyText(n);
    if (root.nodeType === 1) {
      for (const el of [root, ...root.querySelectorAll('*')]) {
        for (const a of ATTRS) if (el.hasAttribute(a)) applyAttr(el, a);
      }
    }
  }

  function set(next) {
    lang = ['ru', 'en', 'zh'].includes(next) ? next : 'en';
    document.documentElement.lang = lang;
    document.title = tr('hum 2.0.0 — Агенты и провайдеры');
    walk(document.body);
  }

  /* Переводим новые узлы сразу после отрисовки интерфейса. */
  const observer = new MutationObserver(list => {
    if (lang === 'ru') return;
    for (const m of list) {
      if (m.type === 'childList') { for (const n of m.addedNodes) walk(n); }
      else if (m.type === 'characterData') applyText(m.target);
      else if (m.type === 'attributes') applyAttr(m.target, m.attributeName);
    }
  });
  if (document.body) {
    observer.observe(document.body, {
      childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS,
    });
  }

  window.humI18n = { set, tr };
})();
