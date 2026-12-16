import os
import json
import copy
import time
import threading
import requests

GIST_FILENAME = "bot_config.json"

DEFAULT_STUDY_NOTE_BODY = (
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
)

DEFAULT_EXAM_SUMMARY_BODY = (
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
)

DEFAULT_PRACTICE_QUIZ_BODY = (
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
)

DEFAULT_CONFIG = {
    "buttons": {
        "build": {"label": "📝 ساخت جزوه کامل", "visible": True, "style": "success"},
        "summary": {"label": "⚡ خلاصه شب امتحان", "visible": True, "style": "primary"},
        "quiz": {"label": "🎯 ساخت آزمون تمرینی", "visible": True, "style": ""},
        "clear": {"label": "🗑 پاک کردن", "visible": True, "style": ""},
        "help": {"label": "❓ راهنما", "visible": True, "style": ""},
        "format_text": {"label": "📝 تبدیل به متن", "visible": True, "style": "primary"},
        "format_pdf": {"label": "📄 تبدیل به PDF", "visible": True, "style": "success"},
        "new_note": {"label": "🆕 ساخت جزوه جدید", "visible": True, "style": ""},
        "clear_queue": {"label": "🗑 پاک کردن صف", "visible": True, "style": ""},
        "clear_all": {"label": "🧹 پاک کردن همه", "visible": True, "style": "primary"},
        "clear_msgs": {"label": "💥 پاک کردن تمام پیام‌ها", "visible": True, "style": "danger"},
        "back": {"label": "🔙 بازگشت به منوی اصلی", "visible": True, "style": ""},
    },
    "messages": {
        "menu_activated": "منوی دکمه‌های ربات در پایین صفحه فعال شد 👇",
        "help_text": (
            "آماده ساخت جزوه، خلاصه شب امتحان و آزمون تمرینی هستم.\n\n"
            "۱. از منوی پایین دکمه دلخواهت (جزوه، خلاصه یا آزمون) را بزن.\n"
            "۲. فایل ویس، ویدیو، PDF، عکس، لینک Google Drive یا لینک کلاس فاریان (faryan.cloud/play/...) را بفرست.\n"
            "۳. بعد از ارسال فایل، هر زمان آماده بودی «تبدیل به متن» یا «تبدیل به PDF» را بزن تا پردازش شروع شود."
        ),
        "clear_menu_prompt": "عملیات پاک‌کردن را انتخاب کن 👇",
        "back_to_main": "به منوی اصلی برگشتی 👇",
        "clear_queue_done": "✅ صف پردازش پاک شد و به منوی اصلی برگشتی 👇",
        "clear_all_done": "✅ صف ریست شد، پیام‌های ربات پاک شدند و به منوی اصلی برگشتی 👇",
        "clear_msgs_done": "✅ تمام پیام‌های این تاپیک پاک شدند و به منوی اصلی برگشتی 👇",
        "new_note_done": "صف خالی شد. لینک کلاس فاریان، لینک Google Drive یا فایل جدید (ویس/ویدیو/PDF) رو بفرست و بعد «تبدیل به متن» یا «تبدیل به PDF» رو بزن 📥",
        "format_empty": "وارد بخش «{task_label}» شدی.\nفایل (ویس، ویدیو، PDF) یا لینک را بفرست و بعد از منوی پایین «تبدیل به متن» یا «تبدیل به PDF» را بزن 👇",
        "format_queued": "نوع خروجی «{task_label}» رو از منوی پایین انتخاب کن 👇\n({count} فایل/لینک آماده در صف هست؛ اگر فایل جدید داری دکمه «{new_note_btn}» رو بزن)",
    },
    "prompts": {
        "build": DEFAULT_STUDY_NOTE_BODY,
        "summary": DEFAULT_EXAM_SUMMARY_BODY,
        "quiz": DEFAULT_PRACTICE_QUIZ_BODY,
    },
    "custom_buttons": [],
}

_lock = threading.RLock()
_config = copy.deepcopy(DEFAULT_CONFIG)


def _get_gist_credentials():
    gist_id = os.environ.get("GIST_ID", "").strip()
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    return gist_id, token


def _deep_merge(base, override):
    result = copy.deepcopy(base)
    if not isinstance(override, dict):
        return result
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


def load_config():
    global _config
    gist_id, token = _get_gist_credentials()
    if not gist_id or not token:
        print("[Config] GIST_ID or GITHUB_TOKEN not set. Using defaults in memory.")
        return False, "متغیرهای GIST_ID یا GITHUB_TOKEN تنظیم نشده‌اند."

    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
    }
    try:
        resp = requests.get(
            f"https://api.github.com/gists/{gist_id}",
            headers=headers,
            timeout=15,
        )
        resp.raise_for_status()
        data = resp.json()
        files = data.get("files", {})
        file_obj = files.get(GIST_FILENAME) or (next(iter(files.values())) if files else None)
        raw_content = (file_obj or {}).get("content", "").strip()

        parsed = json.loads(raw_content) if raw_content else {}
        if not isinstance(parsed, dict):
            parsed = {}

        with _lock:
            _config = _deep_merge(DEFAULT_CONFIG, parsed)

        if not parsed:
            save_config()

        print("[Config] Loaded successfully from GitHub Gist.")
        return True, "تنظیمات با موفقیت از GitHub Gist بارگذاری شد."
    except Exception as exc:
        print(f"[Config] Failed to load from Gist: {exc}")
        return False, f"خطا در خواندن Gist: {exc}"


def save_config():
    gist_id, token = _get_gist_credentials()
    if not gist_id or not token:
        return False, "تغییر در حافظه اعمال شد، اما GIST_ID یا GITHUB_TOKEN تنظیم نشده است."

    with _lock:
        payload_str = json.dumps(_config, ensure_ascii=False, indent=2)

    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
    }
    body = {
        "files": {
            GIST_FILENAME: {
                "content": payload_str,
            }
        }
    }
    try:
        resp = requests.patch(
            f"https://api.github.com/gists/{gist_id}",
            headers=headers,
            json=body,
            timeout=15,
        )
        resp.raise_for_status()
        print("[Config] Saved to GitHub Gist.")
        return True, "ذخیره شد و روی GitHub Gist همگام‌سازی گردید."
    except Exception as exc:
        print(f"[Config] Failed to save to Gist: {exc}")
        return False, f"در حافظه اعمال شد ولی ذخیره در Gist خطا داد: {exc}"


def get_config_snapshot():
    with _lock:
        return copy.deepcopy(_config)


def get_btn(btn_key):
    with _lock:
        entry = _config["buttons"].get(btn_key) or DEFAULT_CONFIG["buttons"].get(btn_key)
        return copy.deepcopy(entry)


def get_btn_label(btn_key):
    return get_btn(btn_key)["label"]


def is_btn_visible(btn_key):
    if btn_key == "back":
        return True
    return bool(get_btn(btn_key).get("visible", True))


def get_btn_style(btn_key):
    return get_btn(btn_key).get("style", "")


def get_msg(msg_key, **kwargs):
    with _lock:
        template = _config["messages"].get(msg_key) or DEFAULT_CONFIG["messages"].get(msg_key, "")
    if not kwargs:
        return template
    try:
        return template.format(**kwargs)
    except Exception:
        return template


def get_prompt(task_key):
    with _lock:
        return _config["prompts"].get(task_key) or DEFAULT_CONFIG["prompts"].get(task_key, "")


def get_custom_buttons():
    with _lock:
        return copy.deepcopy(_config.get("custom_buttons", []))


def get_custom_button_by_id(custom_id):
    with _lock:
        for cb in _config.get("custom_buttons", []):
            if cb.get("id") == custom_id:
                return copy.deepcopy(cb)
    return None


def match_button(text):
    clean = (text or "").strip()
    if not clean:
        return None
    with _lock:
        for key, data in _config["buttons"].items():
            if data.get("label", "").strip() == clean:
                return ("builtin", key)
        for cb in _config.get("custom_buttons", []):
            if cb.get("label", "").strip() == clean:
                return ("custom", copy.deepcopy(cb))
    return None


def update_button_label(btn_key, new_label):
    with _lock:
        if btn_key not in _config["buttons"]:
            return False, "دکمه پیدا نشد."
        _config["buttons"][btn_key]["label"] = new_label.strip()
    return save_config()


def toggle_button_visibility(btn_key):
    if btn_key == "back":
        return False, "دکمه بازگشت برای جلوگیری از قفل شدن منو قابل مخفی کردن نیست."
    with _lock:
        if btn_key not in _config["buttons"]:
            return False, "دکمه پیدا نشد."
        cur = bool(_config["buttons"][btn_key].get("visible", True))
        _config["buttons"][btn_key]["visible"] = not cur
    return save_config()


def update_message(msg_key, new_text):
    with _lock:
        if msg_key not in _config["messages"]:
            return False, "متن پیام پیدا نشد."
        _config["messages"][msg_key] = new_text
    return save_config()


def update_prompt(task_key, new_prompt):
    with _lock:
        if task_key not in _config["prompts"]:
            return False, "پرامپت پیدا نشد."
        _config["prompts"][task_key] = new_prompt
    return save_config()


def add_custom_button(label, btn_type, content):
    custom_id = f"custom_{int(time.time())}"
    item = {
        "id": custom_id,
        "label": label.strip(),
        "type": btn_type,
        "content": content.strip(),
        "visible": True,
        "style": "primary" if btn_type == "ai" else "",
    }
    with _lock:
        _config.setdefault("custom_buttons", []).append(item)
    return save_config()


def update_custom_button(custom_id, field, value):
    with _lock:
        for cb in _config.get("custom_buttons", []):
            if cb.get("id") == custom_id:
                cb[field] = value
                break
        else:
            return False, "دکمه سفارشی پیدا نشد."
    return save_config()


def toggle_custom_button(custom_id):
    with _lock:
        for cb in _config.get("custom_buttons", []):
            if cb.get("id") == custom_id:
                cb["visible"] = not bool(cb.get("visible", True))
                break
        else:
            return False, "دکمه سفارشی پیدا نشد."
    return save_config()


def delete_custom_button(custom_id):
    with _lock:
        before = len(_config.get("custom_buttons", []))
        _config["custom_buttons"] = [
            cb for cb in _config.get("custom_buttons", []) if cb.get("id") != custom_id
        ]
        if len(_config["custom_buttons"]) == before:
            return False, "دکمه سفارشی پیدا نشد."
    return save_config()


def reset_to_defaults():
    global _config
    with _lock:
        _config = copy.deepcopy(DEFAULT_CONFIG)
    return save_config()
  
