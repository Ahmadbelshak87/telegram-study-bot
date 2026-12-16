import os
import re
import json
import time
import shutil
import hashlib
import tempfile
import threading
import urllib.request
from urllib.parse import urlparse
from collections import OrderedDict
from http.server import HTTPServer, BaseHTTPRequestHandler
import requests
import telebot
import gdown
from google import genai
from google.genai import types
from fpdf import FPDF
import arabic_reshaper
from bidi.algorithm import get_display

BOT_TOKEN = os.environ["BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

# 4-model priority chain (strongest -> most reliable fallback)
DEFAULT_MODEL_CHAIN = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
]

bot = telebot.TeleBot(BOT_TOKEN)
client = genai.Client(api_key=GEMINI_API_KEY)

# Per-topic state stores keyed by (chat_id, thread_id)
session_queues = {}
active_task = {}
status_message_ids = {}
processing_topics = set()
topic_run_id = {}
bot_message_history = {}
user_message_history = {}

# Bounded deterministic cache
PROMPT_VERSION = "v13_fixed_clear_menus"
MAX_CACHE_ENTRIES = 20
result_cache = OrderedDict()

END_MARKER = "[[END_OF_LECTURE]]"

# Main Reply Keyboard button labels
BTN_BUILD = "📝 ساخت جزوه کامل"
BTN_SUMMARY = "⚡ خلاصه شب امتحان"
BTN_QUIZ = "🎯 ساخت آزمون تمرینی"
BTN_CLEAR = "🗑 پاک کردن"
BTN_HELP = "❓ راهنما"

# Clear Submenu button labels
BTN_CLEAR_QUEUE = "🗑 پاک کردن صف"
BTN_CLEAR_ALL = "🧹 پاک کردن همه"
BTN_CLEAR_MSGS = "💥 پاک کردن تمام پیام‌ها"

# Output Format Submenu button labels
BTN_FORMAT_TEXT = "📝 تبدیل به متن"
BTN_FORMAT_PDF = "📄 تبدیل به PDF"
BTN_NEW_NOTE = "🆕 ساخت جزوه جدید"
BTN_BACK = "🔙 بازگشت به منوی اصلی"

MENU_BUTTONS = {
    BTN_BUILD,
    BTN_SUMMARY,
    BTN_QUIZ,
    BTN_CLEAR,
    BTN_HELP,
}

CLEAR_MENU_BUTTONS = {
    BTN_CLEAR_QUEUE,
    BTN_CLEAR_ALL,
    BTN_CLEAR_MSGS,
    BTN_BACK,
}

FORMAT_MENU_BUTTONS = {
    BTN_FORMAT_TEXT,
    BTN_FORMAT_PDF,
    BTN_NEW_NOTE,
    BTN_BACK,
}

ALL_MENU_BUTTONS = MENU_BUTTONS.union(CLEAR_MENU_BUTTONS).union(FORMAT_MENU_BUTTONS)

URL_PATTERN = re.compile(r"https?://[^\s]+")
FARYAN_PLAY_PATTERN = re.compile(
    r"https?://(?:www\.)?faryan\.cloud/play/([a-zA-Z0-9\-_]+)"
)
DIRECT_MEDIA_EXTS = (".mp4", ".mp3", ".ogg", ".wav", ".m4a", ".webm", ".pdf")
NUMBERED_HEADING_PATTERN = re.compile(r"^[0-9\u06f0-\u06f9]+[\.\-\)]\s+")

FONT_DIR = tempfile.gettempdir()
FONT_REGULAR_PATH = os.path.join(FONT_DIR, "Vazirmatn-Regular.ttf")
FONT_BOLD_PATH = os.path.join(FONT_DIR, "Vazirmatn-Bold.ttf")

FONT_URLS = {
    FONT_REGULAR_PATH: [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Regular.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Regular.ttf",
    ],
    FONT_BOLD_PATH: [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Bold.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Bold.ttf",
    ],
}

# Exact Persian bracket tags encoded via Unicode escapes
TAG_EMPHASIS = "[\u062a\u0623\u06a9\u06cc\u062f \u0627\u0633\u062a\u0627\u062f]"
TAG_IMPORTANT = "[\u0646\u06a9\u062a\u0647 \u0645\u0647\u0645]"
TAG_EXTRA = "[\u0646\u06a9\u062a\u0647 \u062a\u06a9\u0645\u06cc\u0644\u06cc]"
TAG_UNCLEAR = "[\u0646\u0627\u0645\u0641\u0647\u0648\u0645]"
TAG_BOARD = "[\u062a\u062e\u062a\u0647]"

CONFIG_CANDIDATES = [
    {"temperature": 0.0, "seed": 42, "max_output_tokens": 65536},
    {"temperature": 0.0, "max_output_tokens": 65536},
    {"temperature": 0.0, "max_output_tokens": 16384},
    {"temperature": 0.0, "max_output_tokens": 8192},
    {"temperature": 0.0},
]

MATH_AND_SYMBOL_RULES = (
    "CRITICAL MATH & ALGEBRAIC NOTATION RULES:\n"
    "- NEVER spell out mathematical expressions, algebraic terms, variables, equations, "
    "inequalities, coordinates, powers, fractions, or operators in Persian words.\n"
    "- ALWAYS convert every spoken mathematical or algebraic phrase into clean symbolic "
    "mathematical notation using Latin letters, Western digits, and Unicode math symbols.\n"
    "- Examples of required conversions:\n"
    "  * spoken '2 x minus 3 y equals 5' -> 2x - 3y = 5\n"
    "  * spoken 'y equals x' -> y = x\n"
    "  * spoken 'y equals minus x' -> y = -x\n"
    "  * spoken 'x squared plus y squared equals r squared' -> x\u00b2 + y\u00b2 = r\u00b2\n"
    "  * spoken 'square root of x squared plus y squared' -> \u221a(x\u00b2 + y\u00b2)\n"
    "  * spoken 'y divided by x' -> y / x\n"
    "  * spoken 'x greater than 0 and y less than 0' -> x > 0, y < 0\n"
    "  * spoken 'R two' -> R\u00b2\n"
    "  * spoken 'point x and y' -> (x, y)\n"
    "  * spoken 'f of x' -> f(x)\n"
    "- NEVER use LaTeX dollar delimiters ($ or $$) and NEVER use LaTeX commands "
    "(such as \\theta, \\frac, \\sqrt, \\cos, \\sin). Use clean Unicode symbols directly: "
    "\u03b8, \u03b1, \u03b2, \u03c0, \u221a(...), x\u00b2, x\u00b3, \u2264, \u2265, \u2260, \u2248, \u00b1, \u00d7, \u00f7, \u2192, \u221e.\n"
)

TAGGING_RULES = (
    "MANDATORY BRACKET TAGS & BOARD SEPARATION:\n"
    f"- Whenever the instructor emphasizes an exam point, warns students to pay attention, "
    f"or repeats a key exam concept, place {TAG_EMPHASIS} immediately next to that sentence.\n"
    f"- Whenever a crucial rule, theorem, formula, or key takeaway appears, mark it with {TAG_IMPORTANT}.\n"
    f"- When written notes/PDF are also provided, label any extra spoken point missing from "
    f"the written notes with {TAG_EXTRA}.\n"
    f"- If a spoken word is genuinely unintelligible, do not guess—mark it as {TAG_UNCLEAR}.\n"
    f"- BOARD / SCREEN WRITING (CRITICAL FOR VIDEO & IMAGES): Whenever a video or slide/board "
    f"image shows the instructor writing formulas, equations, steps, or text on the board/screen, "
    f"ALWAYS separate it cleanly from the spoken explanation into its own block:\n"
    f"  1) Leave a blank line before it.\n"
    f"  2) Start the block on a new line with {TAG_BOARD} followed by the exact written text/formulas "
    f"(using clean Unicode math notation).\n"
    f"  3) Leave a blank line after the board block, then continue the instructor's spoken explanation.\n"
)

STUDY_NOTE_PROMPT = (
    "You are an expert academic transcriber and lecture note author. Carefully scan the "
    "ENTIRE attached lecture video, audio, PDF, and/or note images from the very first second "
    "(00:00) to the very last second, and produce a complete, faithful, well-structured "
    "lecture note in standard Persian (Farsi).\n"
    "Follow these rules strictly:\n"
    "1. FULL COVERAGE FROM START TO FINISH (ZERO OMISSION): Cover 100% of the lecture "
    "chronologically until the instructor's closing words. Include every explanation, "
    "definition, derivation, transition, board writing, and example in full detail. Do NOT summarize, "
    "shorten, skip sections, or stop early. Only fix punctuation and remove meaningless "
    "verbal hesitations or false starts.\n"
    "2. NUMBERED SECTIONS & FLOWING PARAGRAPHS (MANDATORY): Start with a clear main "
    "session title prefixed with '# '. Divide the entire lecture into logical, sequential "
    "numbered sections ('## 1. ...', '## 2. ...', '## 3. ...' using Persian digits) "
    "separated by '---'. Write the body under each numbered heading as full, cohesive, "
    "flowing paragraphs—do NOT turn regular sentences into bullet lists ('* '). Use "
    "bullet points ONLY when the instructor explicitly enumerates short distinct items "
    "(such as listing the four quadrants or cases).\n"
    "3. When written notes/PDF are also attached, align headings and exact technical "
    "spelling with them and integrate the complete spoken explanations underneath.\n"
    "4. Keep technical English terms alongside their Persian equivalents where mentioned.\n"
    + TAGGING_RULES
    + MATH_AND_SYMBOL_RULES
    + f"COMPLETION MARKER: ONLY after you have covered the entire lecture up to the "
    f"very last second of the audio/video/materials, put {END_MARKER} on a separate final line.\n"
)

EXAM_SUMMARY_PROMPT = (
    "You are an expert academic tutor preparing a high-yield night-before-exam review sheet. "
    "Based strictly on the ENTIRE attached lecture video, audio, PDF, and/or note images for this "
    "class session, write a concise, structured exam summary in standard Persian (Farsi).\n"
    "Follow these rules strictly:\n"
    "1. STRUCTURE & NUMBERED SECTIONS (MANDATORY): Start with a main title prefixed with '# ' "
    "(including the session topic). Divide the summary into clear numbered sections "
    "('## 1. ...', '## 2. ...' using Persian digits) separated by '---', covering: "
    "(a) Core Definitions & Concepts, (b) Essential Formulas, Rules & Conditions, "
    "(c) Key Problem-Solving Steps & Examples, and (d) Exam Traps & Instructor Emphases.\n"
    "2. Keep every point brief, scannable, and bullet-pointed ('* ') so a student can review "
    "the entire session in 10 minutes before an exam.\n"
    "3. Keep technical English terms alongside their Persian translations where appropriate.\n"
    "4. Do not invent information outside the provided materials.\n"
    + TAGGING_RULES
    + MATH_AND_SYMBOL_RULES
)

PRACTICE_QUIZ_PROMPT = (
    "You are an expert university examiner. Based strictly on the ENTIRE attached lecture "
    "video, audio, PDF, and/or note images for this class session, design a comprehensive practice "
    "exam with a complete answer key in standard Persian (Farsi).\n"
    "Follow these rules strictly:\n"
    "1. STRUCTURE & NUMBERED SECTIONS (MANDATORY): Start with a main title prefixed with '# '. "
    "Divide the output into three clearly numbered sections separated by '---':\n"
    "   - '## 1. ...' Multiple-Choice Questions (8 to 10 conceptual and problem-solving "
    "questions numbered 1 to 10, each with 4 options labeled with Persian letters).\n"
    "   - '## 2. ...' Descriptive & Problem-Solving Questions (3 to 4 exam-style open "
    "questions testing deeper understanding and derivations).\n"
    "   - '## 3. ...' Complete Answer Key & Step-by-Step Explanations (provide the exact "
    "correct choice and a brief, clear explanation for every single question in sections 1 and 2).\n"
    "2. Prioritize topics emphasized by the instructor during the lecture.\n"
    "3. Ensure every question is solvable strictly from the provided session materials.\n"
    "4. Keep technical English terms alongside their Persian translations where appropriate.\n"
    + MATH_AND_SYMBOL_RULES
)

TASKS = {
    "build": {
        "prompt": STUDY_NOTE_PROMPT,
        "task_label": "جزوه کامل جلسه",
        "pdf_filename": "Session_Note.pdf",
        "use_continuation": True,
    },
    "summary": {
        "prompt": EXAM_SUMMARY_PROMPT,
        "task_label": "خلاصه شب امتحان",
        "pdf_filename": "Exam_Summary.pdf",
        "use_continuation": False,
    },
    "quiz": {
        "prompt": PRACTICE_QUIZ_PROMPT,
        "task_label": "آزمون تمرینی",
        "pdf_filename": "Practice_Quiz.pdf",
        "use_continuation": False,
    },
}


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running.")

    def log_message(self, format, *args):
        return


def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


def get_model_chain():
    raw = os.environ.get("GEMINI_MODELS", "").strip()
    if raw:
        models = [m.strip() for m in raw.split(",") if m.strip()]
        if models:
            return models
    return list(DEFAULT_MODEL_CHAIN)


def cancel_active_job(key):
    topic_run_id[key] = topic_run_id.get(key, 0) + 1
    processing_topics.discard(key)


def is_job_cancelled(key, run_id):
    return topic_run_id.get(key) != run_id


def classify_and_normalize_url(raw_url):
    clean_url = raw_url.rstrip(".,;:!?)\"'")
    parsed = urlparse(clean_url)
    host = (parsed.netloc or "").lower()
    path_lower = (parsed.path or "").lower()

    if "drive.google.com" in host or "docs.google.com" in host:
        return {
            "type": "gdrive",
            "url": clean_url,
            "label": "Google Drive link",
        }

    match = FARYAN_PLAY_PATTERN.match(clean_url)
    if match:
        meeting_id = match.group(1)
        direct_audio_url = f"https://faryan.cloud/presentation/{meeting_id}/video/webcams.mp4"
        return {
            "type": "direct_url",
            "url": direct_audio_url,
            "ext": ".mp4",
            "label": "Faryan Class Audio",
        }

    if any(path_lower.endswith(ext) for ext in DIRECT_MEDIA_EXTS):
        ext = os.path.splitext(path_lower)[1] or ".mp4"
        return {
            "type": "direct_url",
            "url": clean_url,
            "ext": ext,
            "label": "Direct Media Link",
        }

    return None


def download_direct_stream_to_temp(url, ext, key=None, run_id=None):
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Referer": "https://faryan.cloud/",
    }
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    tmp_path = tmp.name
    tmp.close()

    try:
        with requests.get(url, headers=headers, stream=True, timeout=(15, 180)) as resp:
            resp.raise_for_status()
            content_type = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in content_type:
                raise ValueError("Server returned an HTML login/error page instead of media.")

            total_bytes = 0
            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=131072):
                    if key is not None and run_id is not None and is_job_cancelled(key, run_id):
                        raise InterruptedError("Cancelled by user.")
                    if chunk:
                        f.write(chunk)
                        total_bytes += len(chunk)

        if total_bytes < 5000:
            raise ValueError("Downloaded file is empty or too small.")

        return tmp_path
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def build_main_menu_markup(styled=True):
    if styled:
        rows = [
            [{"text": BTN_BUILD, "style": "success"}],
            [{"text": BTN_SUMMARY, "style": "primary"}, {"text": BTN_QUIZ}],
            [{"text": BTN_CLEAR}, {"text": BTN_HELP}],
        ]
    else:
        rows = [
            [{"text": BTN_BUILD}],
            [{"text": BTN_SUMMARY}, {"text": BTN_QUIZ}],
            [{"text": BTN_CLEAR}, {"text": BTN_HELP}],
        ]
    payload = {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": True,
    }
    return json.dumps(payload, ensure_ascii=False)


def build_clear_menu_markup(styled=True):
    if styled:
        rows = [
            [{"text": BTN_CLEAR_QUEUE}, {"text": BTN_CLEAR_ALL, "style": "primary"}],
            [{"text": BTN_CLEAR_MSGS, "style": "danger"}],
            [{"text": BTN_BACK}],
        ]
    else:
        rows = [
            [{"text": BTN_CLEAR_QUEUE}, {"text": BTN_CLEAR_ALL}],
            [{"text": BTN_CLEAR_MSGS}],
            [{"text": BTN_BACK}],
        ]
    payload = {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": True,
    }
    return json.dumps(payload, ensure_ascii=False)


def build_format_menu_markup(styled=True):
    if styled:
        rows = [
            [
                {"text": BTN_FORMAT_TEXT, "style": "primary"},
                {"text": BTN_FORMAT_PDF, "style": "success"},
            ],
            [{"text": BTN_NEW_NOTE}],
            [{"text": BTN_BACK}],
        ]
    else:
        rows = [
            [{"text": BTN_FORMAT_TEXT}, {"text": BTN_FORMAT_PDF}],
            [{"text": BTN_NEW_NOTE}],
            [{"text": BTN_BACK}],
        ]
    payload = {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": True,
    }
    return json.dumps(payload, ensure_ascii=False)


def get_active_markup_builder(key):
    return build_format_menu_markup if key in active_task else build_main_menu_markup


def record_bot_message_id(key, message_obj):
    if not message_obj:
        return
    bot_message_history.setdefault(key, set()).add(message_obj.message_id)


def record_user_message_id(key, message_obj):
    if not message_obj:
        return
    user_message_history.setdefault(key, set()).add(message_obj.message_id)


def send_message_with_menu(
    chat_id, thread_id, text, markup_builder=build_main_menu_markup, record_history=True
):
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    try:
        sent = bot.send_message(
            chat_id, text, reply_markup=markup_builder(styled=True), **kwargs
        )
    except Exception:
        sent = bot.send_message(
            chat_id, text, reply_markup=markup_builder(styled=False), **kwargs
        )
    if record_history and sent:
        record_bot_message_id((chat_id, thread_id), sent)
    return sent


def send_document_with_menu(
    chat_id,
    thread_id,
    pdf_path,
    visible_name,
    caption,
    markup_builder=build_format_menu_markup,
    record_history=True,
):
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    try:
        with open(pdf_path, "rb") as pdf_doc:
            sent = bot.send_document(
                chat_id,
                pdf_doc,
                visible_file_name=visible_name,
                caption=caption,
                reply_markup=markup_builder(styled=True),
                **kwargs,
            )
    except Exception:
        with open(pdf_path, "rb") as pdf_doc:
            sent = bot.send_document(
                chat_id,
                pdf_doc,
                visible_file_name=visible_name,
                caption=caption,
                reply_markup=markup_builder(styled=False),
                **kwargs,
            )
    if record_history and sent:
        record_bot_message_id((chat_id, thread_id), sent)
    return sent


def get_topic_key(message):
    return (message.chat.id, message.message_thread_id)


def compute_file_sha256(file_path):
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def cache_get(cache_key):
    if cache_key in result_cache:
        result_cache.move_to_end(cache_key)
        return result_cache[cache_key]
    return None


def cache_set(cache_key, value):
    result_cache[cache_key] = value
    result_cache.move_to_end(cache_key)
    while len(result_cache) > MAX_CACHE_ENTRIES:
        result_cache.popitem(last=False)


def delete_message_safe(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
        return True
    except Exception:
        return False


def schedule_delete(chat_id, message_id, delay=15):
    timer = threading.Timer(delay, delete_message_safe, args=(chat_id, message_id))
    timer.daemon = True
    timer.start()


def cleanup_status_messages(key):
    chat_id, _ = key
    msg_ids = status_message_ids.pop(key, [])
    bot_hist = bot_message_history.get(key)
    for mid in msg_ids:
        delete_message_safe(chat_id, mid)
        if bot_hist:
            bot_hist.discard(mid)


def send_status(
    chat_id,
    thread_id,
    text,
    auto_delete_seconds=None,
    markup_builder=None,
    record_history=True,
):
    key = (chat_id, thread_id)
    if not auto_delete_seconds:
        cleanup_status_messages(key)
    builder = markup_builder or get_active_markup_builder(key)
    sent = send_message_with_menu(
        chat_id,
        thread_id,
        text,
        markup_builder=builder,
        record_history=record_history and not auto_delete_seconds,
    )
    if auto_delete_seconds:
        schedule_delete(chat_id, sent.message_id, delay=auto_delete_seconds)
    else:
        status_message_ids.setdefault(key, []).append(sent.message_id)
    return sent


def send_permanent_to_topic(chat_id, thread_id, text, markup_builder=None):
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    safe_text = text or "خروجی تولید نشد."
    max_len = 4000
    chunks = [safe_text[i : i + max_len] for i in range(0, len(safe_text), max_len)]
    key = (chat_id, thread_id)
    for idx, chunk in enumerate(chunks):
        if markup_builder and idx == len(chunks) - 1:
            sent = send_message_with_menu(chat_id, thread_id, chunk, markup_builder=markup_builder)
        else:
            sent = bot.send_message(chat_id, chunk, **kwargs)
        if sent:
            record_bot_message_id(key, sent)


def is_transient_api_error(exc):
    err_str = str(exc).upper()
    transient_markers = (
        "503",
        "429",
        "500",
        "502",
        "504",
        "UNAVAILABLE",
        "RESOURCE_EXHAUSTED",
        "HIGH DEMAND",
        "OVERLOADED",
        "DEADLINE_EXCEEDED",
        "INTERNAL",
    )
    return any(marker in err_str for marker in transient_markers)


def is_quota_or_unavailable_model_error(exc):
    err_str = str(exc).upper()
    markers = ("429", "RESOURCE_EXHAUSTED", "403", "404", "NOT_FOUND", "PERMISSION_DENIED")
    return any(marker in err_str for marker in markers)


def upload_file_with_retry(file_path, max_retries=3):
    last_exc = None
    for attempt in range(max_retries):
        try:
            uploaded = client.files.upload(file=file_path)
            return wait_until_file_active(uploaded)
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries - 1 and is_transient_api_error(exc):
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise last_exc


def generate_content_with_retry(contents):
    models = get_model_chain()
    last_exc = None

    for idx, model_name in enumerate(models):
        is_last_model = idx == len(models) - 1
        retry_delays = [5, 10, 15] if is_last_model else [3]
        config_idx = 0
        transient_attempts = 0

        while config_idx < len(CONFIG_CANDIDATES):
            cfg_kwargs = CONFIG_CANDIDATES[config_idx]
            try:
                cfg = types.GenerateContentConfig(**cfg_kwargs)
            except Exception:
                config_idx += 1
                continue

            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=cfg,
                )
                print(f"[StudyBot] Generated successfully with model: {model_name}")
                return resp
            except Exception as exc:
                last_exc = exc
                err_upper = str(exc).upper()

                if (
                    ("INVALID_ARGUMENT" in err_upper or "400" in err_upper)
                    and config_idx < len(CONFIG_CANDIDATES) - 1
                ):
                    config_idx += 1
                    continue

                if not is_last_model and is_quota_or_unavailable_model_error(exc):
                    print(f"[StudyBot] Switching from {model_name} to next backup model...")
                    break

                if transient_attempts < len(retry_delays) and is_transient_api_error(exc):
                    time.sleep(retry_delays[transient_attempts])
                    transient_attempts += 1
                    continue

                print(f"[StudyBot] Model {model_name} failed, trying next backup...")
                break

    raise last_exc


def generate_complete_note(
    uploaded_files, prompt, chat_id, thread_id, key, run_id, max_continuations=3
):
    first_resp = generate_content_with_retry([*uploaded_files, prompt])
    if is_job_cancelled(key, run_id):
        raise InterruptedError("Cancelled by user.")

    first_text = (first_resp.text or "").strip()
    if END_MARKER in first_text:
        return first_text.replace(END_MARKER, "").strip(), True

    accumulated = first_text
    is_complete = False

    for part_num in range(2, max_continuations + 2):
        if is_job_cancelled(key, run_id):
            raise InterruptedError("Cancelled by user.")

        send_status(
            chat_id,
            thread_id,
            f"در حال تکمیل پایش بخش {part_num} فایل...",
            markup_builder=build_format_menu_markup,
        )
        tail_excerpt = accumulated[-700:] if len(accumulated) > 700 else accumulated
        continuation_prompt = (
            "You are continuing a complete chronological Persian lecture note for the "
            "attached lecture video, audio, and/or materials.\n"
            "Your previous output ended at the following excerpt:\n"
            "=== LAST EXCERPT ===\n"
            f"{tail_excerpt}\n"
            "=== END OF EXCERPT ===\n\n"
            "INSTRUCTIONS:\n"
            "1. Locate that exact point in the attached audio/video/materials and continue "
            "immediately from the VERY NEXT spoken sentence through the end of the lecture.\n"
            "2. Do NOT repeat any earlier heading or paragraph.\n"
            "3. Continue the sequential Persian numbered sections ('## ...') separated by "
            "'---', keeping full flowing paragraphs with zero summarizing.\n"
            f"4. If the attached lecture actually has NO remaining content after the "
            f"excerpt above, reply ONLY with {END_MARKER}.\n"
            f"5. Otherwise write the remaining part in full and place {END_MARKER} on "
            f"a separate final line once you reach the very last second of the lecture.\n"
            + TAGGING_RULES
            + MATH_AND_SYMBOL_RULES
        )

        cont_resp = generate_content_with_retry([*uploaded_files, continuation_prompt])
        if is_job_cancelled(key, run_id):
            raise InterruptedError("Cancelled by user.")

        cont_text = (cont_resp.text or "").strip()
        has_end = END_MARKER in cont_text
        cleaned_chunk = cont_text.replace(END_MARKER, "").strip()

        if not cleaned_chunk:
            if has_end:
                is_complete = True
            break

        probe = cleaned_chunk[:80]
        if len(probe) >= 60 and probe in accumulated:
            if has_end:
                is_complete = True
            break

        accumulated = f"{accumulated}\n\n{cleaned_chunk}" if accumulated else cleaned_chunk
        if has_end:
            is_complete = True
            break

    return accumulated.strip(), is_complete


def clean_math_and_markdown(text):
    text = text.replace(END_MARKER, "")

    for _ in range(3):
        text = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", text)

    for _ in range(3):
        text = re.sub(r"\\sqrt\{([^{}]+)\}", "\u221a(\\1)", text)

    text = re.sub(r"\\(?:text|mathrm|mathbf|mathit)\{([^{}]+)\}", r"\1", text)

    latex_map = {
        r"\theta": "\u03b8",
        r"\Theta": "\u0398",
        r"\alpha": "\u03b1",
        r"\beta": "\u03b2",
        r"\gamma": "\u03b3",
        r"\Gamma": "\u0393",
        r"\delta": "\u03b4",
        r"\Delta": "\u0394",
        r"\epsilon": "\u03b5",
        r"\varepsilon": "\u03b5",
        r"\pi": "\u03c0",
        r"\Pi": "\u03a0",
        r"\sigma": "\u03c3",
        r"\Sigma": "\u03a3",
        r"\omega": "\u03c9",
        r"\Omega": "\u03a9",
        r"\lambda": "\u03bb",
        r"\mu": "\u03bc",
        r"\phi": "\u03c6",
        r"\varphi": "\u03c6",
        r"\rho": "\u03c1",
        r"\tau": "\u03c4",
        r"\leq": "\u2264",
        r"\le": "\u2264",
        r"\geq": "\u2265",
        r"\ge": "\u2265",
        r"\neq": "\u2260",
        r"\ne": "\u2260",
        r"\approx": "\u2248",
        r"\equiv": "\u2261",
        r"\times": "\u00d7",
        r"\div": "\u00f7",
        r"\pm": "\u00b1",
        r"\mp": "\u2213",
        r"\cdot": "\u00b7",
        r"\infty": "\u221e",
        r"\rightarrow": "\u2192",
        r"\to": "\u2192",
        r"\leftarrow": "\u2190",
        r"\leftrightarrow": "\u2194",
        r"\Rightarrow": "\u21d2",
        r"\Leftrightarrow": "\u21d4",
        r"\in": "\u2208",
        r"\notin": "\u2209",
        r"\subset": "\u2282",
        r"\subseteq": "\u2286",
        r"\cup": "\u222a",
        r"\cap": "\u2229",
        r"\emptyset": "\u2205",
        r"\forall": "\u2200",
        r"\exists": "\u2203",
        r"\partial": "\u2202",
        r"\nabla": "\u2207",
        r"\sum": "\u2211",
        r"\prod": "\u220f",
        r"\int": "\u222b",
        r"\left": "",
        r"\right": "",
    }
    for k, v in latex_map.items():
        text = text.replace(k, v)

    text = re.sub(
        r"\\(sin|cos|tan|cot|sec|csc|arcsin|arccos|arctan|sinh|cosh|tanh|log|ln|lim|exp)\b",
        r"\1",
        text,
    )

    sup_map = {
        "^{0}": "\u2070",
        "^0": "\u2070",
        "^{1}": "\u00b9",
        "^1": "\u00b9",
        "^{2}": "\u00b2",
        "^2": "\u00b2",
        "^{3}": "\u00b3",
        "^3": "\u00b3",
        "^{n}": "\u207f",
        "^n": "\u207f",
        "^{-1}": "\u207b\u00b9",
    }
    for k, v in sup_map.items():
        text = text.replace(k, v)

    text = text.replace("$$", "").replace("$", "")

    cleaned_lines = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip().replace("**", "")
            cleaned_lines.append(f"📌 {title}" if title else "")
        else:
            line = line.replace("**", "")
            if (
                NUMBERED_HEADING_PATTERN.match(stripped)
                and len(stripped) <= 95
                and not stripped.endswith(".")
            ):
                cleaned_lines.append(f"📌 {stripped}")
            else:
                cleaned_lines.append(line)

    return "\n".join(cleaned_lines).strip()


def ensure_persian_fonts():
    for path, urls in FONT_URLS.items():
        if os.path.exists(path) and os.path.getsize(path) > 10000:
            continue
        for url in urls:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as resp, open(path, "wb") as out:
                    out.write(resp.read())
                if os.path.exists(path) and os.path.getsize(path) > 10000:
                    break
            except Exception:
                continue
    return os.path.exists(FONT_REGULAR_PATH) and os.path.exists(FONT_BOLD_PATH)


def to_rtl_visual(text):
    reshaped = arabic_reshaper.reshape(text)
    return get_display(reshaped)


def wrap_rtl_line(pdf, logical_text, max_width):
    if not logical_text.strip():
        return [""]

    words = logical_text.split(" ")
    lines = []
    current_words = []

    for word in words:
        candidate_words = current_words + [word]
        candidate_str = " ".join(candidate_words)
        if pdf.get_string_width(to_rtl_visual(candidate_str)) <= max_width:
            current_words = candidate_words
        else:
            if current_words:
                lines.append(" ".join(current_words))
                current_words = []
            if pdf.get_string_width(to_rtl_visual(word)) <= max_width:
                current_words = [word]
            else:
                chunk = ""
                for ch in word:
                    if pdf.get_string_width(to_rtl_visual(chunk + ch)) <= max_width:
                        chunk += ch
                    else:
                        if chunk:
                            lines.append(chunk)
                        chunk = ch
                if chunk:
                    current_words = [chunk]

    if current_words:
        lines.append(" ".join(current_words))

    return lines


def generate_rtl_pdf(note_text, output_pdf_path):
    if not ensure_persian_fonts():
        raise RuntimeError("Failed to download Persian PDF font.")

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_margins(left=16, top=16, right=16)
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_font("Vazir", "", FONT_REGULAR_PATH)
    pdf.add_font("Vazir", "B", FONT_BOLD_PATH)
    pdf.add_page()

    max_width = pdf.w - pdf.l_margin - pdf.r_margin
    raw_lines = note_text.splitlines()

    for idx, raw_line in enumerate(raw_lines):
        stripped = raw_line.strip()

        if not stripped:
            pdf.ln(3)
            continue

        if stripped in ("---", "***", "___"):
            pdf.ln(2.5)
            y = pdf.get_y()
            pdf.set_draw_color(180, 185, 195)
            pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
            pdf.ln(4.5)
            continue

        is_heading = False
        is_board = False
        if idx == 0 or stripped.startswith("📌"):
            is_heading = True
            clean_line = stripped.lstrip("📌").strip()
        elif stripped.startswith(TAG_BOARD):
            is_board = True
            clean_line = stripped
        elif (
            NUMBERED_HEADING_PATTERN.match(stripped)
            and len(stripped) <= 95
            and not stripped.endswith(".")
        ):
            is_heading = True
            clean_line = stripped
        elif stripped.startswith(("* ", "- ")):
            clean_line = "\u2022 " + stripped[2:].strip()
        else:
            clean_line = stripped

        if is_heading:
            pdf.ln(2.5)
            pdf.set_font("Vazir", "B", size=13 if idx > 0 else 15)
            pdf.set_text_color(20, 55, 110)
            line_h = 8.5
        elif is_board:
            pdf.ln(1.5)
            pdf.set_font("Vazir", "B", size=11)
            pdf.set_text_color(15, 100, 75)
            line_h = 7.5
        else:
            pdf.set_font("Vazir", "", size=11)
            pdf.set_text_color(30, 30, 35)
            line_h = 7

        wrapped = wrap_rtl_line(pdf, clean_line, max_width)
        for seg in wrapped:
            visual_seg = to_rtl_visual(seg)
            pdf.cell(
                w=max_width,
                h=line_h,
                text=visual_seg,
                align="R",
                new_x="LMARGIN",
                new_y="NEXT",
            )

        if is_heading or is_board:
            pdf.ln(1.5)

    pdf.output(output_pdf_path)


def wait_until_file_active(uploaded_file):
    while getattr(getattr(uploaded_file, "state", None), "name", "") == "PROCESSING":
        time.sleep(3)
        uploaded_file = client.files.get(name=uploaded_file.name)
    return uploaded_file


def process_queued_session(
    message, prompt, task_label, pdf_filename, use_continuation=False, output_format="pdf"
):
    key = get_topic_key(message)
    thread_id = message.message_thread_id
    items = session_queues.get(key, [])

    if key in processing_topics:
        send_status(
            message.chat.id,
            thread_id,
            "در حال پردازش درخواست قبلی هستم، لطفاً چند لحظه صبر کن یا برای توقف «بازگشت به منوی اصلی» را بزن.",
            auto_delete_seconds=6,
            markup_builder=build_format_menu_markup,
        )
        return

    if not items:
        send_status(
            message.chat.id,
            thread_id,
            "هیچ فایل یا لینکی در صف این تاپیک نیست. اول ویس، ویدیو، PDF، عکس، لینک Google Drive یا لینک کلاس فاریان بفرست و بعد دوباره دکمه تبدیل را بزن.",
            auto_delete_seconds=12,
            markup_builder=build_format_menu_markup,
        )
        return

    topic_run_id[key] = topic_run_id.get(key, 0) + 1
    run_id = topic_run_id[key]
    processing_topics.add(key)
    format_label = "متن" if output_format == "text" else "فایل PDF"

    local_paths = []
    temp_dirs = []
    downloaded_file_paths = []
    uploaded_files = []

    try:
        cached_output = None
        if all(item.get("sha256") for item in items):
            known_hashes = tuple(item["sha256"] for item in items)
            cache_key = (known_hashes, task_label, tuple(get_model_chain()), PROMPT_VERSION)
            cached_output = cache_get(cache_key)

        if cached_output is not None:
            send_status(
                message.chat.id,
                thread_id,
                f"در حال آماده‌سازی سریع {task_label} ({format_label}) از فایل فعلی...",
                markup_builder=build_format_menu_markup,
            )
            final_output = cached_output
        else:
            send_status(
                message.chat.id,
                thread_id,
                f"در حال دانلود و آماده‌سازی {len(items)} مورد برای {task_label} ({format_label})...",
                markup_builder=build_format_menu_markup,
            )

            for item in list(items):
                if is_job_cancelled(key, run_id):
                    return

                item_type = item.get("type")

                if item_type == "gdrive":
                    tmp_dir = tempfile.mkdtemp()
                    temp_dirs.append(tmp_dir)
                    try:
                        downloaded_path = gdown.download(
                            url=item["url"],
                            output=tmp_dir + os.sep,
                            fuzzy=True,
                            quiet=True,
                        )
                    except Exception:
                        downloaded_path = None

                    if is_job_cancelled(key, run_id):
                        return

                    if not downloaded_path or not os.path.exists(downloaded_path):
                        if item in session_queues.get(key, []):
                            session_queues[key].remove(item)
                        send_status(
                            message.chat.id,
                            thread_id,
                            "خطا در دانلود از Google Drive. مطمئن شو دسترسی فایل روی Anyone with the link باشد و لینک را دوباره بفرست.",
                            auto_delete_seconds=20,
                            markup_builder=build_format_menu_markup,
                        )
                        return

                    item["sha256"] = compute_file_sha256(downloaded_path)
                    downloaded_file_paths.append(downloaded_path)

                elif item_type == "direct_url":
                    try:
                        downloaded_path = download_direct_stream_to_temp(
                            item["url"], item.get("ext", ".mp4"), key=key, run_id=run_id
                        )
                    except InterruptedError:
                        return
                    except Exception as dl_err:
                        if is_job_cancelled(key, run_id):
                            return
                        if item in session_queues.get(key, []):
                            session_queues[key].remove(item)
                        send_status(
                            message.chat.id,
                            thread_id,
                            f"خطا در دانلود مستقیم از لینک سایت ({dl_err}). اگر سرور روی آی‌پی ایران قفل بود، فایل را دانلود کن و لینک Google Drive بده.",
                            auto_delete_seconds=25,
                            markup_builder=build_format_menu_markup,
                        )
                        return

                    local_paths.append(downloaded_path)
                    item["sha256"] = compute_file_sha256(downloaded_path)
                    downloaded_file_paths.append(downloaded_path)

                else:
                    try:
                        file_info = bot.get_file(item["file_id"])
                        downloaded = bot.download_file(file_info.file_path)
                    except Exception:
                        if is_job_cancelled(key, run_id):
                            return
                        if item in session_queues.get(key, []):
                            session_queues[key].remove(item)
                        send_status(
                            message.chat.id,
                            thread_id,
                            f"خطا در دانلود {item['label']}. فایل مستقیم تلگرام باید زیر ۲۰ مگابایت باشد، در غیر این صورت لینک Google Drive بفرست.",
                            auto_delete_seconds=20,
                            markup_builder=build_format_menu_markup,
                        )
                        return

                    if is_job_cancelled(key, run_id):
                        return

                    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=item["ext"])
                    tmp.write(downloaded)
                    tmp.close()
                    local_paths.append(tmp.name)
                    item["sha256"] = compute_file_sha256(tmp.name)
                    downloaded_file_paths.append(tmp.name)

            if is_job_cancelled(key, run_id):
                return

            file_hashes = tuple(item["sha256"] for item in items)
            cache_key = (file_hashes, task_label, tuple(get_model_chain()), PROMPT_VERSION)
            cached_output = cache_get(cache_key)

            if cached_output is not None:
                final_output = cached_output
            else:
                for file_path in downloaded_file_paths:
                    if is_job_cancelled(key, run_id):
                        return
                    uploaded = upload_file_with_retry(file_path)
                    uploaded_files.append(uploaded)

                if is_job_cancelled(key, run_id):
                    return

                send_status(
                    message.chat.id,
                    thread_id,
                    f"در حال پردازش {len(items)} مورد با هوش مصنوعی برای {task_label} ({format_label})...",
                    markup_builder=build_format_menu_markup,
                )

                if use_continuation:
                    raw_output, is_complete = generate_complete_note(
                        uploaded_files,
                        prompt,
                        message.chat.id,
                        thread_id,
                        key,
                        run_id,
                    )
                else:
                    response = generate_content_with_retry([*uploaded_files, prompt])
                    raw_output = response.text or "No output generated."
                    is_complete = bool(response.text)

                if is_job_cancelled(key, run_id):
                    return

                final_output = clean_math_and_markdown(raw_output or "No output generated.")
                if is_complete and final_output:
                    cache_set(cache_key, final_output)

        if is_job_cancelled(key, run_id):
            return

        cleanup_status_messages(key)

        if output_format == "text":
            send_permanent_to_topic(
                message.chat.id,
                thread_id,
                final_output,
                markup_builder=build_format_menu_markup,
            )
        else:
            pdf_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
            pdf_tmp.close()
            local_paths.append(pdf_tmp.name)

            generate_rtl_pdf(final_output, pdf_tmp.name)

            if is_job_cancelled(key, run_id):
                return

            first_line = next(
                (
                    ln.lstrip("📌").strip()
                    for ln in final_output.splitlines()
                    if ln.strip()
                ),
                task_label,
            )
            send_document_with_menu(
                message.chat.id,
                thread_id,
                pdf_tmp.name,
                pdf_filename,
                f"📎 {first_line[:180]}",
                markup_builder=build_format_menu_markup,
            )

    except InterruptedError:
        return
    except Exception as exc:
        if not is_job_cancelled(key, run_id):
            send_status(
                message.chat.id,
                thread_id,
                f"خطا در پردازش: {exc}",
                auto_delete_seconds=25,
                markup_builder=build_format_menu_markup,
            )

    finally:
        if topic_run_id.get(key) == run_id:
            processing_topics.discard(key)
        for path in local_paths:
            if os.path.exists(path):
                os.remove(path)
        for d in temp_dirs:
            shutil.rmtree(d, ignore_errors=True)
        for uf in uploaded_files:
            try:
                client.files.delete(name=uf.name)
            except Exception:
                pass


def open_clear_menu(message):
    key = get_topic_key(message)
    cancel_active_job(key)
    active_task.pop(key, None)

    send_status(
        message.chat.id,
        message.message_thread_id,
        "عملیات پاک‌کردن را انتخاب کن 👇",
        markup_builder=build_clear_menu_markup,
    )


def open_format_menu(message, task_key):
    key = get_topic_key(message)
    task = TASKS[task_key]
    active_task[key] = task_key

    items = session_queues.get(key, [])
    if items:
        prompt_text = (
            f"نوع خروجی «{task['task_label']}» رو از منوی پایین انتخاب کن 👇\n"
            f"({len(items)} فایل/لینک آماده در صف هست؛ اگر فایل جدید داری دکمه «{BTN_NEW_NOTE}» رو بزن)"
        )
    else:
        prompt_text = (
            f"وارد بخش «{task['task_label']}» شدی.\n"
            "فایل (ویس، ویدیو، PDF) یا لینک را بفرست و بعد از منوی پایین «تبدیل به متن» یا «تبدیل به PDF» را بزن 👇"
        )

    send_status(
        message.chat.id,
        message.message_thread_id,
        prompt_text,
        markup_builder=build_format_menu_markup,
    )


def handle_format_selection(message, output_format):
    key = get_topic_key(message)
    task_key = active_task.get(key, "build")
    if task_key not in TASKS:
        task_key = "build"
    active_task[key] = task_key
    task = TASKS[task_key]
    items = session_queues.get(key, [])

    if items:
        process_queued_session(
            message,
            prompt=task["prompt"],
            task_label=task["task_label"],
            pdf_filename=task["pdf_filename"],
            use_continuation=task["use_continuation"],
            output_format=output_format,
        )
    else:
        format_text = "متن پیام" if output_format == "text" else "فایل PDF"
        send_status(
            message.chat.id,
            message.message_thread_id,
            f"هنوز فایل یا لینکی نفرستادی. اول فایل (ویس، ویدیو، PDF) یا لینک را بفرست و بعد دوباره دکمه تبدیل به {format_text} را بزن 📥",
            markup_builder=build_format_menu_markup,
        )


def handle_new_note(message):
    key = get_topic_key(message)
    cancel_active_job(key)
    session_queues.pop(key, None)

    task_key = active_task.get(key, "build")
    if task_key not in TASKS:
        task_key = "build"
    active_task[key] = task_key

    send_status(
        message.chat.id,
        message.message_thread_id,
        "صف خالی شد. لینک کلاس فاریان، لینک Google Drive یا فایل جدید (ویس/ویدیو/PDF) رو بفرست و بعد «تبدیل به متن» یا «تبدیل به PDF» رو بزن 📥",
        markup_builder=build_format_menu_markup,
    )


def reset_to_main_menu(message, text):
    key = get_topic_key(message)
    active_task.pop(key, None)
    send_status(
        message.chat.id,
        message.message_thread_id,
        text,
        auto_delete_seconds=None,
        markup_builder=build_main_menu_markup,
        record_history=True,
    )


@bot.message_handler(commands=["menu"])
def handle_menu(message):
    key = get_topic_key(message)
    cancel_active_job(key)
    active_task.pop(key, None)
    delete_message_safe(message.chat.id, message.message_id)
    send_status(
        message.chat.id,
        message.message_thread_id,
        "منوی دکمه‌های ربات در پایین صفحه فعال شد 👇",
        markup_builder=build_main_menu_markup,
    )


@bot.message_handler(commands=["start", "help"])
def handle_help(message):
    key = get_topic_key(message)
    record_user_message_id(key, message)
    help_text = (
        "آماده ساخت جزوه، خلاصه شب امتحان و آزمون تمرینی هستم.\n\n"
        "۱. از منوی پایین دکمه دلخواهت (جزوه، خلاصه یا آزمون) را بزن.\n"
        "۲. فایل ویس، ویدیو، PDF، عکس، لینک Google Drive یا لینک کلاس فاریان (faryan.cloud/play/...) را بفرست.\n"
        "۳. بعد از ارسال فایل، هر زمان آماده بودی «📝 تبدیل به متن» یا «📄 تبدیل به PDF» را بزن تا پردازش شروع شود."
    )
    send_status(
        message.chat.id,
        message.message_thread_id,
        help_text,
        auto_delete_seconds=20,
        record_history=False,
    )


@bot.message_handler(commands=["clear"])
def handle_clear_cmd(message):
    key = get_topic_key(message)
    record_user_message_id(key, message)
    cancel_active_job(key)
    session_queues.pop(key, None)
    reset_to_main_menu(message, "✅ صف فایل‌های این تاپیک پاک شد.")


@bot.message_handler(commands=["build"])
def handle_build(message):
    record_user_message_id(get_topic_key(message), message)
    open_format_menu(message, "build")


@bot.message_handler(commands=["summary"])
def handle_summary(message):
    record_user_message_id(get_topic_key(message), message)
    open_format_menu(message, "summary")


@bot.message_handler(commands=["quiz"])
def handle_quiz(message):
    record_user_message_id(get_topic_key(message), message)
    open_format_menu(message, "quiz")


@bot.message_handler(
    func=lambda m: bool(m.text) and m.text.strip() in ALL_MENU_BUTTONS,
    content_types=["text"],
)
def handle_menu_button(message):
    text = message.text.strip()
    key = get_topic_key(message)
    delete_message_safe(message.chat.id, message.message_id)

    if text == BTN_BUILD:
        open_format_menu(message, "build")
    elif text == BTN_SUMMARY:
        open_format_menu(message, "summary")
    elif text == BTN_QUIZ:
        open_format_menu(message, "quiz")
    elif text == BTN_CLEAR:
        open_clear_menu(message)
    elif text == BTN_CLEAR_QUEUE:
        cancel_active_job(key)
        session_queues.pop(key, None)
        reset_to_main_menu(
            message,
            "✅ صف پردازش پاک شد و به منوی اصلی برگشتی 👇",
        )
    elif text == BTN_CLEAR_ALL:
        cancel_active_job(key)
        cleanup_status_messages(key)
        bot_ids = bot_message_history.pop(key, set())
        for mid in bot_ids:
            delete_message_safe(message.chat.id, mid)
        session_queues.pop(key, None)
        reset_to_main_menu(
            message,
            "✅ صف ریست شد، پیام‌های ربات پاک شدند و به منوی اصلی برگشتی 👇",
        )
    elif text == BTN_CLEAR_MSGS:
        cancel_active_job(key)
        cleanup_status_messages(key)
        bot_ids = bot_message_history.pop(key, set())
        user_ids = user_message_history.pop(key, set())
        for mid in bot_ids:
            delete_message_safe(message.chat.id, mid)
        user_delete_failed = False
        for mid in user_ids:
            if not delete_message_safe(message.chat.id, mid):
                user_delete_failed = True
        session_queues.pop(key, None)
        status_note = "✅ تمام پیام‌های این تاپیک پاک شدند و به منوی اصلی برگشتی 👇"
        if user_delete_failed:
            status_note += "\n⚠️ برخی پیام‌های خودت پاک نشدند؛ مطمئن شو ربات در گروه ادمین با دسترسی «حذف پیام‌ها» باشد."
        reset_to_main_menu(message, status_note)
    elif text == BTN_FORMAT_TEXT:
        handle_format_selection(message, "text")
    elif text == BTN_FORMAT_PDF:
        handle_format_selection(message, "pdf")
    elif text == BTN_NEW_NOTE:
        handle_new_note(message)
    elif text == BTN_BACK:
        cancel_active_job(key)
        reset_to_main_menu(message, "به منوی اصلی برگشتی 👇")
    elif text == BTN_HELP:
        handle_help(message)


@bot.message_handler(content_types=["voice", "audio", "document", "photo", "video"])
def handle_file(message):
    file_id = None
    ext = ".bin"
    label = "File"

    if message.voice:
        file_id = message.voice.file_id
        ext = ".ogg"
        label = "Voice"
    elif message.audio:
        file_id = message.audio.file_id
        name = message.audio.file_name or "audio.mp3"
        ext = os.path.splitext(name)[1] or ".mp3"
        label = f"Audio ({name})"
    elif message.video:
        file_id = message.video.file_id
        name = message.video.file_name or "video.mp4"
        ext = os.path.splitext(name)[1] or ".mp4"
        label = f"Video ({name})"
    elif message.document:
        file_id = message.document.file_id
        name = message.document.file_name or "document.pdf"
        ext = os.path.splitext(name)[1] or ".pdf"
        label = f"Document ({name})"
    elif message.photo:
        file_id = message.photo[-1].file_id
        ext = ".jpg"
        label = "Photo"

    if not file_id:
        return

    key = get_topic_key(message)
    record_user_message_id(key, message)

    session_queues.setdefault(key, []).append(
        {"type": "telegram", "file_id": file_id, "ext": ext, "label": label}
    )

    count = len(session_queues[key])
    if key in active_task:
        status_text = (
            f"فایل دریافت شد: {label} (تعداد در صف: {count}) ✅\n"
            f"حالا هر وقت آماده بودی از منوی پایین «{BTN_FORMAT_TEXT}» یا «{BTN_FORMAT_PDF}» رو بزن."
        )
    else:
        status_text = (
            f"به صف اضافه شد: {label} (تعداد در صف: {count}).\n"
            "فایل بعدی را بفرست یا از منوی پایین دکمه ساخت جزوه، خلاصه یا آزمون را بزن."
        )

    send_status(
        message.chat.id,
        message.message_thread_id,
        status_text,
        markup_builder=get_active_markup_builder(key),
    )


@bot.message_handler(
    func=lambda m: bool(m.text) and not m.text.startswith("/"),
    content_types=["text"],
)
def handle_text(message):
    key = get_topic_key(message)
    record_user_message_id(key, message)

    raw_urls = URL_PATTERN.findall(message.text)
    if not raw_urls:
        return

    items_to_add = []
    for raw_url in raw_urls:
        parsed_item = classify_and_normalize_url(raw_url)
        if parsed_item:
            items_to_add.append(parsed_item)

    if not items_to_add:
        return

    session_queues.setdefault(key, []).extend(items_to_add)

    count = len(session_queues[key])
    first_label = items_to_add[0]["label"]
    if key in active_task:
        status_text = (
            f"لینک دریافت شد ({first_label} - تعداد در صف: {count}) ✅\n"
            f"حالا هر وقت آماده بودی از منوی پایین «{BTN_FORMAT_TEXT}» یا «{BTN_FORMAT_PDF}» رو بزن."
        )
    else:
        status_text = (
            f"به صف اضافه شد: {len(items_to_add)} لینک (تعداد در صف: {count}).\n"
            "فایل بعدی را بفرست یا از منوی پایین دکمه ساخت جزوه، خلاصه یا آزمون را بزن."
        )

    send_status(
        message.chat.id,
        message.message_thread_id,
        status_text,
        markup_builder=get_active_markup_builder(key),
    )


if __name__ == "__main__":
    threading.Thread(target=run_health_server, daemon=True).start()
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=25)
        except Exception:
            time.sleep(5)
