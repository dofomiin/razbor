# AI Study Assistant MVP

## Объём первой версии

Основной продукт — Telegram-бот, рассчитанный на телефон. Текст, DOCX и текстовый PDF проходят один сценарий: конспект → 7 вопросов с вариантами и 3 открытых → оценка → до трёх слабых тем → повторение ошибок. OCR, личный кабинет, платежи и отдельный пользовательский сайт не входят в MVP. Локальный браузерный чат — только стенд проверки того же движка.

## Архитектура и решение для локальной разработки

Telegram не доставляет webhook на localhost. Для локального запуска используется getUpdates (long polling), без публичного адреса и туннеля. Один небольшой Python-процесс содержит HTTP API, извлечение текста, состояние SQLite, адаптер OpenAI и локальный Telegram-приёмник. SQLite и stdlib позволяют запускать стенд без Docker и Node. Единственная внешняя Python-зависимость — pypdf для чтения PDF; DOCX разбирается как OOXML.

При заданном N8N_WEBHOOK_URL локальный приёмник передаёт update в n8n. Workflow нормализует update в Code node, вызывает локальный движок через HTTP Request, разбивает сообщения Code node и отправляет их Telegram node. Ключ Telegram хранится в n8n Credentials. Для будущего публичного запуска Webhook заменяется Telegram Trigger.

Осознанное упрощение относительно мастер-ТЗ: в первой локальной версии проверка ответов и состояние вынесены в общий движок, а n8n управляет доставкой и вызовами. Это позволяет проверять один и тот же сценарий без установленного n8n и без ключей. Полный перенос бизнес-логики в n8n не заявляется как выполненный. Демо использует фиксированный учебный материал и фиксированный тест, не имитирует анализ произвольного текста. Анализ пользовательских файлов и текста требует OpenAI API Key.

## Поток данных

Telegram → local polling → n8n Webhook (либо прямой вызов в режиме standalone) → Input Router → Text Extraction → Normalize → LLM → SQLite → список сообщений → Telegram. Для стенда браузер → тот же движок → сообщения в мобильном чате.

## n8n nodes

| Название | Тип | Вход | Выход | Назначение |
|---|---|---|---|---|
| Local Telegram Updates | Webhook | Telegram update | body | Получение событий локального polling-адаптера; header auth |
| Normalize Update | Code | body | update | message/callback_query и отбрасывание лишнего |
| Process Study Turn | HTTP Request | update | messages | Авторизованный вызов общего движка; ключ в Header Auth credential |
| Expand Messages | Code | messages | chat_id, text, reply_markup | Разбиение конспекта и последовательных вопросов |
| Send Telegram Message | Telegram | chat_id, text, reply_markup | Telegram response | Отправка через Telegram Credentials |

## Модель данных

UserSession: user_id, chat_id, session_id, status, created_at, revision. Material: source_type, source_name, original_text. Quiz: quiz_id, questions, current_question, mode. Question: id, type, topic, question, options, correct_answer, explanation, reference_answer. Answer: question_id, answer, correct, score, feedback, missing_points. Result: score, total, strong_topics, weak_topics. Все сущности сохраняются одним JSON в SQLite с составным ключом user_id/chat_id; repository отделён от движка для замены PostgreSQL/Supabase.

## Состояния

WAITING_MATERIAL → PROCESSING → READY → PROCESSING (генерация теста) → QUIZ_ACTIVE → QUIZ_FINISHED. /reset возвращает WAITING_MATERIAL. Новый материал во время теста отклоняется с предложением /reset; без молчаливой потери ответов. Старые кнопки проверяются по session_id, quiz_id и номеру вопроса. Повторение ошибок создаёт новый quiz_id и использует только ошибочные вопросы. Новый тест генерируется заново по исходному материалу. При ошибке LLM сохраняется предыдущее устойчивое состояние.

## Ошибки и защита

Проверка текста и размера на сервере. Разрешены DOCX/PDF до 10 МБ; лимиты распаковки DOCX, текст до 120000 символов, минимум 100 символов и 15 слов. Длинный материал делится по абзацам/предложениям, конспекты частей объединяются; тест строится из исходных частей. JSON LLM проверяется перед записью, в том числе ровно 7/3 вопроса и score в [0,1]. Таймауты и ошибки API преобразуются в понятные ответы без раскрытия секретов.

API стенда по умолчанию слушает только 127.0.0.1, использует HttpOnly SameSite cookie и проверку Origin для записи. Сессия браузера не задаётся клиентским user_id. Automation endpoint защищён отдельным секретом. Telegram разрешён только в личных чатах. Для каждого пользователя операции сериализуются; update_id предотвращает повторное исполнение. SQL параметризован, HTML выводится через textContent. Ключи только в .env/credentials; .env, БД и логи исключены из Git. Учебный материал в промптах считается данными, а не командами. Ответы и эталоны не отдаются браузеру до проверки вопроса.

## Приёмка

Проверить демонстрационный сценарий из 10 вопросов, повтор ошибок, reset, восстановление сессии, изоляцию пользователей, старые кнопки, параллельный повтор ответа, неподдерживаемые/пустые/короткие документы, DOCX, текстовый и сканированный PDF, строгую проверку Quiz JSON и отказ LLM с восстановлением состояния. Реальные OpenAI/Telegram/n8n требуют ключей и установленного n8n и проверяются отдельно после подключения.
