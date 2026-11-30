"""Fill the supplied laboratory forms without rebuilding their DOCX packages."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import json
from lxml import etree as ET

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "documents"
QA = ROOT / "test-output" / "labs"
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
W = "{" + NS["w"] + "}"
XML = "{http://www.w3.org/XML/1998/namespace}"
SOURCES = [Path(r"C:\Users\user\Downloads\Лабораторная 02 (1).docx"), Path(r"C:\Users\user\Downloads\Лабораторная 03.docx")]


def text(node):
    return "".join(node.xpath(".//w:t/text()", namespaces=NS))


def set_paragraph(paragraph, value):
    run_properties = paragraph.find("w:r/w:rPr", NS)
    if run_properties is None:
        run_properties = paragraph.find("w:pPr/w:rPr", NS)
    run_properties = deepcopy(run_properties) if run_properties is not None else None
    for child in list(paragraph):
        if child.tag != W + "pPr":
            paragraph.remove(child)
    run = ET.SubElement(paragraph, W + "r")
    if run_properties is not None:
        run.append(run_properties)
    value_node = ET.SubElement(run, W + "t")
    value_node.set(XML + "space", "preserve")
    value_node.text = value


def fill(root, table, row, column, values):
    tables = root.findall("w:body/w:tbl", NS)
    cell = tables[table].findall("w:tr", NS)[row].findall("w:tc", NS)[column]
    original = cell.find("w:p", NS)
    sample = deepcopy(original)
    for child in list(cell):
        if child.tag != W + "tcPr":
            cell.remove(child)
    if isinstance(values, str):
        values = [values]
    for value in values:
        paragraph = deepcopy(sample)
        set_paragraph(paragraph, value)
        cell.append(paragraph)


def replace_body(root, existing_text, value):
    paragraphs = root.findall("w:body/w:p", NS)
    paragraph = next(p for p in paragraphs if text(p) == existing_text)
    set_paragraph(paragraph, value)


def fill_empty_after(root, anchor, values):
    paragraphs = root.findall("w:body/w:p", NS)
    index = next(i for i, p in enumerate(paragraphs) if anchor in text(p))
    empty = [p for p in paragraphs[index + 1:] if not text(p).strip()]
    if len(empty) < len(values):
        raise ValueError("Not enough template answer paragraphs")
    for paragraph, value in zip(empty, values):
        set_paragraph(paragraph, value)


def baseline(source):
    with ZipFile(source) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
        sections = [ET.tostring(n).decode() for n in root.findall(".//w:sectPr", NS)]
        inventory = {i.filename: {"size": i.file_size, "sha256": sha256(archive.read(i.filename)).hexdigest()} for i in archive.infolist()}
        app = ET.fromstring(archive.read("docProps/app.xml")) if "docProps/app.xml" in archive.namelist() else None
        pages = app.xpath("//*[local-name()='Pages']/text()") if app is not None else []
        tables = root.findall("w:body/w:tbl", NS)
        geometry = [[dict(n.attrib) for n in section] for section in root.findall(".//w:sectPr", NS)]
        return root, {"source": str(source), "sha256": sha256(source.read_bytes()).hexdigest(), "cached_page_count_not_verified": pages, "sections": sections, "geometry": geometry, "table_shapes": [[len(t.findall('w:tr', NS)), len(t.find('w:tr', NS).findall('w:tc', NS))] for t in tables], "parts": inventory}


def write_result(source, root, destination, record):
    document_xml = ET.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    with ZipFile(source) as reference, ZipFile(destination, "w") as output:
        for entry in reference.infolist():
            output.writestr(entry, document_xml if entry.filename == "word/document.xml" else reference.read(entry.filename))
    with ZipFile(source) as reference, ZipFile(destination) as result:
        assert reference.namelist() == result.namelist()
        changed = [name for name in reference.namelist() if reference.read(name) != result.read(name)]
        assert changed == ["word/document.xml"], changed
        final = ET.fromstring(result.read("word/document.xml"))
        assert [ET.tostring(n).decode() for n in final.findall(".//w:sectPr", NS)] == record["sections"]
        for table in final.findall("w:body/w:tbl", NS):
            for row in table.findall("w:tr", NS):
                for cell in row.findall("w:tc", NS):
                    assert text(cell).strip(), "Unfilled table cell"
    assert sha256(source.read_bytes()).hexdigest() == record["sha256"]
    record.update(output=str(destination), changed_parts=changed, all_table_cells_filled=True)
    print(destination)


def fill_lab2(root):
    fill(root, 0, 0, 1, "Разбор — AI Study Assistant")
    fill(root, 0, 1, 1, "Telegram-бот для студентов, который превращает присланный учебный материал в краткий конспект и тест для самопроверки, а затем показывает ошибки и темы для повторения.")
    fill(root, 1, 0, 1, [
        "Пользователь отправляет обычный текст в Telegram либо файл DOCX или PDF с текстовым слоем. Ссылки на документы бот не скачивает. Один материал — одна учебная сессия.",
        "Предварительные ограничения: файл до 10 МБ; материал от 100 до 120 000 символов и не менее 15 слов. Длинный текст делится на смысловые части. Фото, сканы, OCR, аудио, видео, PPTX и XLSX не входят в первую версию.",
        "Команды: /start и /reset. В тесте пользователь выбирает ответы кнопками, затем пишет три открытых ответа своими словами. Открытый ответ — до 4000 символов. Интерфейс рассчитан на телефон.",
    ])
    scenario = [
        ("1. Открывает личный чат с ботом и нажимает /start.", "Приветствует, объясняет сценарий: отправить материал, получить конспект, пройти тест. Перечисляет поддерживаемые форматы.", "Отдельная регистрация не нужна. Пользователь определяется по Telegram user_id; работа ведётся в личном чате."),
        ("2. Отправляет текст лекции, DOCX или текстовый PDF.", "Проверяет формат и объём, извлекает и нормализует текст, сообщает о начале обработки.", "Для скана, пустого документа или короткого текста выдаёт понятную причину и просит другой материал. Новый файл во время теста не заменяет сессию."),
        ("3. Читает полученный конспект и нажимает «Начать тест».", "Показывает тему, ключевые понятия, тезисы, определения, формулы и важные факты. Предлагает «Начать тест» и «Новый материал».", "Конспект строится только по источнику. Отсутствующие разделы пропускаются. Длинный ответ разбивается на несколько сообщений."),
        ("4. По очереди отвечает на семь вопросов с вариантами.", "Генерирует тест из 10 вопросов; присылает только текущий вопрос и четыре кнопки. Сравнивает выбранный вариант с правильным, даёт пояснение и следующий вопрос.", "Проверка вариантов выполняется программно. Сохраняются ответы и текущая позиция; повторное нажатие не засчитывается дважды."),
        ("5. Пишет ответы на три открытых вопроса своими словами.", "Отправляет каждый вопрос отдельно. ИИ сравнивает смысл ответа с источником и эталоном, выставляет оценку от 0 до 1 и кратко объясняет недочёты.", "Дословное совпадение не требуется. Эталон до ответа не показывается. При ошибке API текущий вопрос сохраняется для повторной попытки."),
        ("6. Просматривает итог после десятого ответа.", "Суммирует баллы, показывает хорошо усвоенные темы и не более трёх слабых тем. Для каждой ошибки указывает, что перечитать в материале.", "Итог: баллы из 10, включая частичные оценки открытых ответов. Рекомендации не должны добавлять сведения извне."),
        ("7. Нажимает «Повторить ошибки», «Новый тест» или «Новый материал».", "Повторяет только ошибочные вопросы; либо создаёт новый тест по текущему источнику; либо начинает приём нового материала.", "При повторе ошибок число вопросов равно числу ошибок. Если ошибок нет, кнопка повторения не нужна. Старые кнопки не изменяют новую сессию."),
        ("8. При необходимости отправляет /reset.", "Очищает активный материал, ответы и состояние теста; просит отправить новый материал.", "Возвращает в состояние ожидания. Данные разных пользователей изолированы. Планировщик и напоминания не требуются."),
        ("Результат для пользователя: изученный материал и проверка понимания в одном чате.", "Краткий структурированный конспект; 10 вопросов (7 с вариантами и 3 открытых); обратная связь по ответам; итоговый балл; до трёх слабых тем и фрагменты для повторения.", "Результат выдаётся сообщениями и кнопками Telegram, удобными на телефоне. PDF-отчёт, веб-кабинет и экспорт в первой версии не нужны."),
    ]
    for row_index, values in enumerate(scenario, 1):
        for col_index, value in enumerate(values):
            fill(root, 2, row_index, col_index, value)
    answers = [
        "Да. Нужны inline-кнопки «Начать тест», варианты ответа, «Повторить ошибки», «Новый тест» и «Новый материал». На телефоне они уменьшают ввод и число ошибок. Текст нужен для материала и открытых ответов; /start и /reset остаются командами.",
        "Да. В пределах текущей сессии: Telegram user_id/chat_id, идентификатор сессии, исходный текст, конспект, вопросы, текущий номер, ответы и статус. Без памяти нельзя последовательно провести тест и собрать результат. Долгосрочный учебный профиль пока не нужен.",
        "Да, простое хранилище состояния. Для локального прототипа уже используется SQLite; при переносе сценария в n8n нужно определить доступный способ хранения. Сохраняются текущая сессия и защита от повторных событий. PostgreSQL или Supabase можно подключить позднее при необходимости.",
        "Нет. Все действия запускаются входящим сообщением, командой или нажатием кнопки. Напоминания и автоматические тесты по расписанию не проверяют основную ценность MVP и добавляют настройку.",
        "Нужны ответы текущего теста и минимальный технический журнал ошибок. Это позволяет посчитать результат и найти сбой. Полный архив переписки и аналитика за месяцы не обязательны. Секреты и полный текст материалов в технические логи не записываются.",
        "Да. OpenAI анализирует источник, создаёт конспект и вопросы, проверяет смысл открытых ответов и формирует рекомендации. Варианты ответов проверяются обычным сравнением без ИИ. Структура ответа ИИ валидируется; все выводы ограничены исходным материалом.",
    ]
    for i, value in enumerate(answers):
        fill(root, 3, i, 1, value)
    fill(root, 4, 0, 1, [
        "Целевой стек по мастер-ТЗ: Telegram Bot API — интерфейс; n8n — маршрутизация, состояние и логика сценария; OpenAI API — конспект, вопросы, смысловая проверка и рекомендации. Стандартные узлы Telegram, Webhook/Telegram Trigger, HTTP Request, ветвления и Code с JavaScript. Сложная инфраструктура не нужна.",
        "Для DOCX/PDF — извлечение текста; при необходимости небольшой локальный модуль Python (OOXML и pypdf). Хранилище — простое состояние сессий, с возможностью поздней замены на PostgreSQL/Supabase. JSON Schema — проверка ответов ИИ; ключи — Credentials n8n или переменные окружения.",
        "Локальный запуск без публичного адреса: приёмник Telegram через long polling передаёт события в n8n. Telegram Trigger с webhook потребует доступного HTTPS-адреса. Основной пользовательский интерфейс остаётся в Telegram; браузерный чат используется только как стенд.",
        "Текущее состояние: создан локальный Python-прототип и workflow для n8n, вызывающий этот прототип. Перенос основной логики в n8n ещё предстоит. Без ключей доступен фиксированный демопример; реальная связка Telegram и OpenAI пока не проверена.",
    ])


def fill_lab3(root):
    fill(root, 0, 0, 0, "Пользователь отправляет учебный текст или DOCX/PDF в Telegram, а сервис готовит конспект, проводит тест из 10 вопросов и показывает ошибки с темами для повторения.")
    components = [
        ("Кнопки", "Да — запуск теста, варианты, повтор ошибок и новый материал.", "2"),
        ("Память пользователя", "Да — только текущая учебная сессия и ответы.", "3"),
        ("База данных", "Да — простое хранилище сессий; без сложной структуры.", "2"),
        ("Планировщик", "Нет — все действия запускает пользователь.", "1"),
        ("Интеграция ИИ", "Да — конспект, вопросы и смысловая проверка.", "4"),
        ("Логирование (сохранение истории)", "Да — ошибки и ответы текущего теста. Полный архив — позже.", "2"),
        ("Регистрация пользователя", "Нет — достаточно идентификатора Telegram.", "1"),
        ("Приём текста, DOCX и текстового PDF", "Да — извлечение, очистка текста и проверка формата.", "3"),
        ("Последовательный тест, результат и сброс сессии", "Да — 7 вопросов с вариантами, 3 открытых, /reset и защита от старых кнопок.", "4"),
    ]
    for row, values in enumerate(components, 1):
        for col, value in enumerate(values):
            fill(root, 1, row, col, value)
    fill_empty_after(root, "Можно ли упростить MVP", [
        "Упростить можно: сначала проверить цепочку на одном текстовом сообщении, затем подключить DOCX/PDF. Это промежуточный этап; согласованный объём мастер-ТЗ включает все три источника, 10 вопросов и разбор ошибок.",
        "Компоненты «на всякий случай»: отдельная регистрация, расписание, полный архив переписки, OCR и веб-кабинет. Их исключаем. Сохраняем только сессию, без которой нельзя провести тест; SQLite достаточно для локального прототипа.",
    ])
    fill(root, 2, 0, 0, [
        "Тест с одногруппником на телефоне: открыть бота, отправить /start и короткий учебный материал с известными фактами. Например, три абзаца по фотосинтезу: место процесса, световая фаза и цикл Кальвина.",
        "Получить конспект и проверить, что он соответствует источнику. Нажать «Начать тест», ответить на все 10 вопросов: семь кнопками и три текстом. Намеренно допустить одну ошибку в вопросе с вариантами, открытые ответы дать по смыслу источника.",
        "Ожидается: вопросы идут по одному, повторное нажатие не меняет счёт; итог учитывает ошибку и оценки открытых ответов; нужная тема отмечена для повторения. «Повторить ошибки» возвращает ошибочный вопрос, /reset позволяет начать заново. Балл 9/10 ожидается только при полной оценке остальных ответов.",
        "Для завершения приёмки повторить отправку того же материала как DOCX и текстового PDF; скан и неподдерживаемый файл должны дать понятный отказ. Реальный тест проводится после подключения ключей; фиксированное демо подтверждает только сценарий интерфейса.",
    ])
    fill_empty_after(root, "План реализации", [
        "Плановая оценка: 5 рабочих дней после согласования объёма и получения доступов. День 1 — первый день работ; календарный дедлайн уточняется. Трудоёмкость: 1 — низкая, 5 — высокая. План описывает целевой MVP, а не уже завершённые работы.",
    ])
    plan = [
        ("1", "Зафиксировать сценарий, форматы, лимиты и критерии приёмки по лабораторной 2.", "1", "День 1"),
        ("2", "Настроить локальный n8n, бота Telegram и безопасное хранение ключей OpenAI/Telegram.", "2", "День 1; нужны доступы"),
        ("3", "Настроить получение Telegram-событий и команды /start, /reset; выбрать polling или webhook.", "2", "Дни 1–2"),
        ("4", "Выделить состояния сессии и хранилище; изолировать пользователей и повторные события.", "3", "День 2"),
        ("5", "Реализовать маршрутизацию текста/DOCX/PDF, извлечение и проверку лимитов; отказ для сканов.", "3", "День 2"),
        ("6", "Добавить разбиение длинного текста, промпт конспекта и проверку JSON от OpenAI.", "3", "День 3"),
        ("7", "Вывести конспект и кнопки «Начать тест», «Новый материал» в Telegram.", "2", "День 3"),
        ("8", "Генерировать и валидировать 10 вопросов: 7 с вариантами и 3 открытых, с темами и эталонами.", "3", "День 3"),
        ("9", "Перенести последовательную выдачу вопросов и программную проверку вариантов в n8n.", "3", "День 4"),
        ("10", "Перенести проверку смысла открытых ответов через OpenAI в n8n; сохранять частичные баллы.", "4", "День 4"),
        ("11", "Подсчитать итог, сгруппировать ошибки по темам и дать рекомендации по исходному тексту.", "3", "День 4"),
        ("12", "Добавить повтор ошибок, новый тест, новый материал; отклонять старые кнопки и двойные ответы.", "3", "День 5"),
        ("13", "Обработать таймауты, неверный JSON, пустые файлы и сбои API; проверить сохранность сессии.", "3", "День 5"),
        ("14", "Пройти сценарий с телефона на тексте, DOCX и PDF; исправить ошибки и передать workflow с инструкцией.", "2", "День 5; нужны ключи"),
    ]
    for row, values in enumerate(plan, 1):
        for col, value in enumerate(values):
            fill(root, 3, row, col, value)
    # The source stores fractional twips, which are invalid in OOXML integer widths.
    # Rounding changes dimensions by less than one twip; no visual redesign.
    for grid in root.findall(".//w:gridCol", NS):
        value = grid.get(W + "w")
        if value and "." in value:
            grid.set(W + "w", str(round(float(value))))
    # Keep the source's very narrow number column, but let two-digit numbers fit.
    plan_table = root.findall("w:body/w:tbl", NS)[3]
    for row in plan_table.findall("w:tr", NS):
        cell = row.find("w:tc", NS)
        props = cell.find("w:tcPr", NS)
        margins = props.find("w:tcMar", NS)
        if margins is None:
            margins = ET.SubElement(props, W + "tcMar")
        for edge in ("left", "right"):
            node = margins.find("w:" + edge, NS)
            if node is None:
                node = ET.SubElement(margins, W + edge)
            node.set(W + "w", "15")
            node.set(W + "type", "dxa")


def main():
    OUT.mkdir(exist_ok=True)
    QA.mkdir(parents=True, exist_ok=True)
    records = [baseline(path) for path in SOURCES]
    (QA / "baseline.json").write_text(json.dumps([record for _, record in records], ensure_ascii=False, indent=2), encoding="utf-8")
    contract = """# Laboratory form filling contract

Two retained DOCX files in Downloads are authoritative; SHA-256 and package
inventories are recorded in baseline.json. Lab 2 has one landscape A4 section
(29.6933 × 21.0062 cm), Lab 3 one portrait A4 section; all margins are 2.54 cm.
Default font is Arial 11 pt, line spacing 1.15. Titles are bold 13 pt; Lab 2
section headings bold 14 pt. Tables have black single-line borders, fixed source
column grids, and source cell margins. No fields, drawings, content controls,
footnotes, or comments were found. Header/footer parts and all styles are preserved.

Editable slots: Lab 2 table 0 value column; table 1 input description value cell;
table 2 rows 1..9 all columns; table 3 value column; table 4 stack value cell.
Lab 3 table 0 scenario; table 1 rows 1..9; table 2 test; table 3 rows 1..14.
Two existing blank body paragraphs after reflection questions and one after
the implementation-plan heading receive answers and an explicitly estimated
relative schedule. Other body instructions and blank paragraphs are preserved.
Cell contents can expand vertically; no font shrinking or fixed row heights.
Only word/document.xml may change. Package relationships and section geometry
must remain identical; originals must remain byte-for-byte unchanged.

Lab 3 source width repair: round invalid fractional grid twips (<1 twip change),
reduce horizontal padding only in the existing narrow number column to fit
two-digit step numbers. No page geometry or table structure change.

Content describes the intended Telegram/n8n/OpenAI MVP. It does not claim that
the current Python prototype is already the n8n implementation or that a real
API test has passed. Five days is a planning estimate, not an agreed deadline.

Rendering status: canonical render_docx.py was attempted and failed because
soffice.exe is unavailable. The bundled runtime contains no LibreOffice and
Microsoft Word was not found. Actual pagination and visual fidelity cannot be
certified; cached page counts are not treated as verified. Structural checks
still cover every cell, every preserve-only package part and original hashes.
"""
    (QA / "artifact.md").write_text(contract, encoding="utf-8")
    for (root, record), source, filler, filename in zip(records, SOURCES, [fill_lab2, fill_lab3], ["Лабораторная 02 — заполнено.docx", "Лабораторная 03 — заполнено.docx"]):
        filler(root)
        write_result(source, root, OUT / filename, record)
    (QA / "verification.json").write_text(json.dumps([record for _, record in records], ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
