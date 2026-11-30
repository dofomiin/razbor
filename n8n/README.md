# Локальный workflow

Файл `study-assistant-local.json` — заготовка для импорта в n8n. Живой запуск n8n/Telegram не проверен без ключей. Узлы стандартные; структура клавиатуры сверена с исходниками Telegram node. Основная логика находится в общем Python-движке: это упрощение для локального MVP, а не полный перенос мастер-ТЗ в Code nodes.

1. Запусти Python-сервис (`start.ps1`) и установленный локально n8n. n8n нужен только для этого режима, стенд запускается без него. На этой машине n8n не установлен.
2. Импортируй JSON через меню n8n **Import from File**.
3. Создай Credential типа **Header Auth**: Name `X-Study-Secret`, Value — случайный секрет. Тот же секрет запиши в `.env` как `AUTOMATION_SECRET`. Например, сгенерируй его локально: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
4. Выбери этот credential в **Local Telegram Updates** и **Process Study Turn**. Создай Telegram credential с Bot Token в **Send Telegram Message**. Секреты не вписываются в workflow JSON.
5. В `.env` заполни OpenAI/Telegram ключи, установи `TELEGRAM_ENABLED=true`, `N8N_WEBHOOK_URL=http://127.0.0.1:5678/webhook/study-local`.
6. Опубликуй/активируй workflow в локальном n8n и перезапусти Python-сервис. Не используй `/webhook-test/` для постоянного polling. Webhook должен отвечать после последнего узла: иначе событие будет подтверждено до доставки ответа.
7. Отправь `/start` своему боту в личном чате с телефона. Telegram получает updates через исходящий polling Python-сервиса, затем n8n обрабатывает локальный webhook и доставляет ответы. Публичный адрес для этого не нужен.

Workflow ожидает, что n8n запущен нативно на том же компьютере. Вариант Docker намеренно не настраивается: `127.0.0.1` внутри контейнера относится к контейнеру, а сервис по умолчанию доступен только на loopback.

## Expressions и клавиатуры

- Тело запроса в движок: `={{ JSON.stringify($json) }}`.
- Получатель: `={{ $json.chat_id }}`.
- Текст: `={{ $json.text }}`. Code node экранирует HTML до отправки.
- Тип клавиатуры: `={{ $json.has_buttons ? 'inlineKeyboard' : 'none' }}`.
- Объект n8n-клавиатуры: `={{ $json.keyboard }}`.
- Нормализация и клавиатуры: `normalize-update.js`, `expand-messages.js`.
- Структурированные промпты и JSON Schema: `../schemas/`.
- Callback: `<session_id>:a:<quiz_id>:<question_index>:<option_index>`; максимум 64 байта. Начать тест: `<session_id>:quiz`; новый материал: `<session_id>:new`; повтор ошибок: `<session_id>:retry`.

Для публичного варианта вход можно заменить стандартным Telegram Trigger, подключив его к Normalize Update. В этом режиме отключить Python polling (`TELEGRAM_ENABLED=false`), оставить сервис доступным n8n локально. Нужен доступный Telegram публичный HTTPS-адрес для n8n. Активация Telegram Trigger регистрирует webhook; не смешивай два приёмника одного бота.

При ошибке отправки возможна повторная доставка сообщения: transport работает как at-least-once. update_id и quiz_id предотвращают повторную проверку ответа, но после частичной отправки Telegram/n8n может повторить сообщения. n8n Error Trigger и операционное уведомление стоит добавить перед публичным запуском; текущий polling повторяет сбой и пишет обезличенную запись в локальный лог.

Справка: [Webhook n8n](https://docs.n8n.io/integrations/builtin/core-nodes/n8n-nodes-base.webhook/), [Telegram node n8n](https://docs.n8n.io/integrations/builtin/app-nodes/n8n-nodes-base.telegram/), [Telegram getUpdates](https://core.telegram.org/bots/api#getupdates).
