"""Extraction and validation with bounded memory use."""
import io
import re
import zipfile
import xml.etree.ElementTree as ET

MAX_FILE = 10 * 1024 * 1024
MAX_TEXT = 120_000

class UserError(Exception):
    pass

def normalize(text):
    if not isinstance(text, str):
        raise UserError("Отправь текст, DOCX или текстовый PDF.")
    text = text.replace("\x00", "").replace("\r\n", "\n")
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) < 100 or len(text.split()) < 15:
        raise UserError("Материала слишком мало для анализа. Отправь более подробный учебный материал.")
    if len(text) > MAX_TEXT:
        raise UserError("Материал слишком большой. Отправь отдельную главу — до 120 000 символов.")
    return text

def extract(data, name):
    if not isinstance(name, str) or len(name) > 240:
        raise UserError("Некорректное имя файла.")
    if len(data) > MAX_FILE:
        raise UserError("Файл слишком большой. Максимальный размер — 10 МБ.")
    extension = name.rsplit(".", 1)[-1].lower()
    if extension not in ("docx", "pdf"):
        raise UserError("Сейчас я умею работать с текстом, DOCX и текстовыми PDF.")
    try:
        if extension == "docx":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                info = z.getinfo("word/document.xml")
                if info.file_size > 12 * 1024 * 1024 or info.file_size / max(1, info.compress_size) > 500:
                    raise UserError("Документ слишком большой после распаковки.")
                xml = z.read(info)
                if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
                    raise UserError("Не удалось прочитать документ. Сохрани его заново как DOCX.")
                root = ET.fromstring(xml)
                ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                text = "\n".join("".join(t.text or "" for t in p.findall(".//w:t", ns)) for p in root.findall(".//w:p", ns))
        else:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise UserError("PDF защищён паролем. Отправь копию без защиты.")
            if len(reader.pages) > 250:
                raise UserError("В PDF слишком много страниц. Отправь отдельную главу.")
            parts, total = [], 0
            for page in reader.pages:
                part = page.extract_text() or ""
                total += len(part)
                if total > MAX_TEXT:
                    raise UserError("Материал слишком большой. Отправь отдельную главу.")
                parts.append(part)
            text = "\n\n".join(parts)
            if not text.strip():
                raise UserError("Я не смог извлечь текст из PDF. Вероятно, документ состоит из изображений или сканов. В текущей версии такие документы не поддерживаются.")
        if not text.strip():
            raise UserError("В документе нет читаемого текста. Отправь другой файл или вставь текст.")
        return normalize(text), extension
    except UserError:
        raise
    except ImportError:
        raise UserError("Модуль чтения PDF не установлен. Выполни установку из requirements.txt.") from None
    except Exception:
        raise UserError("Не удалось прочитать файл. Проверь, что он открывается, и отправь его заново.") from None

def chunks(text, size=12_000):
    # Keep paragraphs and sentences where possible; only split oversized sentences.
    units = []
    for paragraph in text.split("\n\n"):
        if len(paragraph) <= size:
            units.append(paragraph)
        else:
            for sentence in re.split(r"(?<=[.!?])\s+", paragraph):
                units.extend(sentence[i:i + size] for i in range(0, len(sentence), size))
    result, current = [], ""
    for unit in units:
        if current and len(current) + len(unit) + 2 > size:
            result.append(current)
            current = ""
        current += ("\n\n" if current else "") + unit
    if current:
        result.append(current)
    return result
