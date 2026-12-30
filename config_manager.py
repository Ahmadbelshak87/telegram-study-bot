import os
import json
import copy
import time
import threading
from datetime import datetime, timezone
import requests

GIST_FILENAME = "bot_config.json"
STATE_GIST_FILENAME = "bot_runtime_state.json"

START_TIME = time.time()

DEFAULT_MODELS = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
]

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
    "5. NO REPETITION: Never repeat a sentence, paragraph, or section. If you notice you already "
    "wrote something, continue forward. Take every passage of the transcript exactly once.\n"
    "6. NO DROPPED WORDS: Every spoken content word must appear in the note. If a word is "
    "genuinely unclear, write [\u0646\u0627\u0645\u0641\u0647\u0648\u0645] and continue; never skip a phrase.\n"
    "7. SPELLING: Write standard formal Persian with correct spacing (\u0646\u06cc\u0645\u200c\u0641\u0627\u0635\u0644\u0647). Use one "
    "consistent spelling for every name and technical term. Keep people, book, and software names "
    "in their standard form; do not invent facts or examples the instructor did not say.\n"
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
        "manage_queue": {"label": "📋 مدیریت صف", "visible": True, "style": ""},
        "ask_note": {"label": "💬 پرسش از جزوه", "visible": True, "style": ""},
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
        "ask_mode_prompt": "💬 حالت پرسش‌وپاسخ روی آخرین جزوه این تاپیک فعال شد.\nهر سؤالی درباره این جلسه داری بفرست (برای خروج «بازگشت به منوی اصلی» را بزن).",
    },
    "prompts": {
        "build": DEFAULT_STUDY_NOTE_BODY,
        "summary": DEFAULT_EXAM_SUMMARY_BODY,
        "quiz": DEFAULT_PRACTICE_QUIZ_BODY,
    },
    "models": list(DEFAULT_MODELS),
    "settings": {
        "video_mode": "full",
        "help_auto_delete": 0,
    },
    "access_control": {
        "enabled": False,
        "allowed_ids": [],
    },
    "custom_buttons": [],
}

_lock = threading.RLock()
_gist_io_lock = threading.Lock()
_config = copy.deepcopy(DEFAULT_CONFIG)

# Debounced runtime state sync
_state_timer = None
_pending_runtime_state = None

# Telemetry & Diagnostics
_stats_lock = threading.Lock()
_model_stats = {}
_recent_errors = []
MAX_RECENT_ERRORS = 12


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


def record_model_stat(model_name, success=True):
    with _stats_lock:
        entry = _model_stats.setdefault(model_name, {"ok": 0, "fail": 0})
        if success:
            entry["ok"] += 1
        else:
            entry["fail"] += 1


def record_error(context, exc):
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    msg = f"[{ts}] {context}: {str(exc)[:220]}"
    with _stats_lock:
        _recent_errors.append(msg)
        if len(_recent_errors) > MAX_RECENT_ERRORS:
            del _recent_errors[:-MAX_RECENT_ERRORS]


def clear_error_log():
    with _stats_lock:
        _recent_errors.clear()


def get_diagnostics_report(extra_info=None):
    uptime_sec = int(time.time() - START_TIME)
    hours, rem = divmod(uptime_sec, 3600)
    minutes, seconds = divmod(rem, 60)

    lines = [
        "📊 وضعیت زنده ربات و گزارش سیستم",
        f"⏱ مدت زمان روشن بودن: {hours} ساعت و {minutes} دقیقه و {seconds} ثانیه",
    ]

    if extra_info:
        for label, val in extra_info.items():
            lines.append(f"• {label}: {val}")

    with _lock:
        ac = _config.get("access_control", {})
        ac_state = "فعال 🔒" if ac.get("enabled") else "غیرفعال 🔓"
        ac_count = len(ac.get("allowed_ids", []))
        vmode = _config.get("settings", {}).get("video_mode", "full")
        vmode_fa = "کامل (صدا + تخته) 🎥" if vmode == "full" else "سریع (فقط صدا) 🎧"
        lines.append(f"• قفل دسترسی: {ac_state} ({ac_count} آیدی مجاز)")
        lines.append(f"• حالت پردازش ویدیو: {vmode_fa}")

    with _stats_lock:
        if _model_stats:
            lines.append("\n🧠 آمار مدل‌های هوش مصنوعی:")
            for m, st in _model_stats.items():
                lines.append(f"  - {m}: {st['ok']} موفق | {st['fail']} خطا")
        else:
            lines.append("\n🧠 آمار مدل‌ها: هنوز درخواستی پردازش نشده است.")

        if _recent_errors:
            lines.append(f"\n⚠️ آخرین خطاها ({len(_recent_errors)} مورد):")
            for err in _recent_errors[-6:]:
                lines.append(f"  • {err}")
        else:
            lines.append("\n✅ هیچ خطایی از زمان روشن شدن ربات ثبت نشده است.")

    return "\n".join(lines)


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
        with _gist_io_lock:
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
        record_error("load_config", exc)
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
        with _gist_io_lock:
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
        record_error("save_config", exc)
        print(f"[Config] Failed to save to Gist: {exc}")
        return False, f"در حافظه اعمال شد ولی ذخیره در Gist خطا داد: {exc}"


def load_runtime_state():
    gist_id, token = _get_gist_credentials()
    if not gist_id or not token:
        return {}

    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
    }
    try:
        with _gist_io_lock:
            resp = requests.get(
                f"https://api.github.com/gists/{gist_id}",
                headers=headers,
                timeout=15,
            )
        resp.raise_for_status()
        files = resp.json().get("files", {})
        file_obj = files.get(STATE_GIST_FILENAME)
        if not file_obj:
            return {}
        raw = (file_obj.get("content") or "").strip()
        parsed = json.loads(raw) if raw else {}
        return parsed if isinstance(parsed, dict) else {}
    except Exception as exc:
        record_error("load_runtime_state", exc)
        print(f"[State] Failed to load runtime state: {exc}")
        return {}


def _flush_runtime_state():
    global _pending_runtime_state, _state_timer
    with _lock:
        snapshot = _pending_runtime_state
        _pending_runtime_state = None
        _state_timer = None

    if snapshot is None:
        return

    gist_id, token = _get_gist_credentials()
    if not gist_id or not token:
        return

    headers = {
        "Authorization": f"token {token}",
        "Accept": "application/vnd.github+json",
    }
    body = {
        "files": {
            STATE_GIST_FILENAME: {
                "content": json.dumps(snapshot, ensure_ascii=False),
            }
        }
    }
    try:
        with _gist_io_lock:
            resp = requests.patch(
                f"https://api.github.com/gists/{gist_id}",
                headers=headers,
                json=body,
                timeout=15,
            )
        resp.raise_for_status()
    except Exception as exc:
        record_error("save_runtime_state", exc)
        print(f"[State] Failed to save runtime state: {exc}")


def schedule_save_runtime_state(state_snapshot, delay=3.0):
    global _pending_runtime_state, _state_timer
    gist_id, token = _get_gist_credentials()
    if not gist_id or not token:
        return
    with _lock:
        _pending_runtime_state = state_snapshot
        if _state_timer is not None:
            _state_timer.cancel()
        _state_timer = threading.Timer(delay, _flush_runtime_state)
        _state_timer.daemon = True
        _state_timer.start()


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


def get_models():
    with _lock:
        models = _config.get("models")
        if isinstance(models, list) and models:
            return list(models)
    return list(DEFAULT_MODELS)


def update_models(model_list):
    cleaned = [m.strip() for m in model_list if m and m.strip()]
    if not cleaned:
        return False, "لیست مدل‌ها نمی‌تواند خالی باشد."
    with _lock:
        _config["models"] = cleaned
    return save_config()


def reset_models_default():
    with _lock:
        _config["models"] = list(DEFAULT_MODELS)
    return save_config()


def get_setting(key, default=None):
    with _lock:
        return _config.get("settings", {}).get(key, default)


def update_setting(key, value):
    with _lock:
        _config.setdefault("settings", {})[key] = value
    return save_config()


def get_access_control():
    with _lock:
        ac = _config.get("access_control") or {"enabled": False, "allowed_ids": []}
        return copy.deepcopy(ac)


def is_admin_user(user_id):
    if user_id is None:
        return False
    raw = os.environ.get("ADMIN_USER_ID", "").strip()
    if not raw:
        return False
    allowed = {x.strip() for x in raw.split(",") if x.strip()}
    return str(user_id) in allowed


def is_chat_allowed(chat_id, user_id=None):
    with _lock:
        ac = _config.get("access_control") or {}
        if not ac.get("enabled", False):
            return True
        allowed = {str(x).strip() for x in ac.get("allowed_ids", []) if str(x).strip()}

    if is_admin_user(user_id):
        return True
    if chat_id is not None and str(chat_id) in allowed:
        return True
    if user_id is not None and str(user_id) in allowed:
        return True
    return False


def toggle_access_control():
    with _lock:
        ac = _config.setdefault("access_control", {"enabled": False, "allowed_ids": []})
        ac["enabled"] = not bool(ac.get("enabled", False))
    return save_config()


def add_allowed_id(raw_id):
    clean = str(raw_id).strip()
    if not clean or not (clean.isdigit() or (clean.startswith("-") and clean[1:].isdigit())):
        return False, "آیدی باید فقط شامل عدد باشد (برای گروه‌ها ممکن است با خط تیره - شروع شود)."
    with _lock:
        ac = _config.setdefault("access_control", {"enabled": False, "allowed_ids": []})
        ids = ac.setdefault("allowed_ids", [])
        if clean not in ids:
            ids.append(clean)
    return save_config()


def remove_allowed_id(raw_id):
    clean = str(raw_id).strip()
    with _lock:
        ac = _config.setdefault("access_control", {"enabled": False, "allowed_ids": []})
        ids = ac.get("allowed_ids", [])
        ac["allowed_ids"] = [x for x in ids if str(x).strip() != clean]
    return save_config()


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


def update_button_style(btn_key, style):
    if style not in ("", "success", "primary", "danger"):
        return False, "رنگ نامعتبر است."
    with _lock:
        if btn_key not in _config["buttons"]:
            return False, "دکمه پیدا نشد."
        _config["buttons"][btn_key]["style"] = style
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
