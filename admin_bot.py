import os
import time
import threading
import telebot
from telebot import types
import config_manager as cfg

BUTTON_TITLES_FA = {
    "build": "ساخت جزوه کامل",
    "summary": "خلاصه شب امتحان",
    "quiz": "ساخت آزمون تمرینی",
    "clear": "پاک کردن (منو)",
    "help": "راهنما",
    "format_text": "تبدیل به متن",
    "format_pdf": "تبدیل به PDF",
    "new_note": "ساخت جزوه جدید",
    "clear_queue": "پاک کردن صف",
    "clear_all": "پاک کردن همه (پیام‌های ربات)",
    "clear_msgs": "پاک کردن تمام پیام‌ها",
    "back": "بازگشت به منوی اصلی",
}

MESSAGE_TITLES_FA = {
    "menu_activated": "پیام فعال شدن منو (/menu)",
    "help_text": "متن دکمه راهنما",
    "clear_menu_prompt": "پیام باز شدن منوی پاک‌کردن",
    "back_to_main": "پیام بازگشت به منوی اصلی",
    "clear_queue_done": "پیام پس از پاک کردن صف",
    "clear_all_done": "پیام پس از پاک کردن پیام‌های ربات",
    "clear_msgs_done": "پیام پس از پاک کردن تمام پیام‌ها",
    "new_note_done": "پیام پس از زدن ساخت جزوه جدید",
    "format_empty": "پیام انتخاب فرمت (صف خالی)",
    "format_queued": "پیام انتخاب فرمت (صف پر)",
}

PROMPT_TITLES_FA = {
    "build": "پرامپت جزوه کامل",
    "summary": "پرامپت خلاصه شب امتحان",
    "quiz": "پرامپت آزمون تمرینی",
}

admin_states = {}


def is_authorized(user_id):
    raw = os.environ.get("ADMIN_USER_ID", "").strip()
    if not raw:
        return False
    allowed = {x.strip() for x in raw.split(",") if x.strip()}
    return str(user_id) in allowed


def build_home_markup():
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("🔘 مدیریت دکمه‌های اصلی (اسم / مخفی)", callback_data="m:btns"),
        types.InlineKeyboardButton("➕ دکمه‌های سفارشی (اضافه / حذف)", callback_data="m:cust"),
        types.InlineKeyboardButton("💬 ویرایش متن پیام‌های ربات", callback_data="m:msgs"),
        types.InlineKeyboardButton("🤖 ویرایش پرامپت‌های هوش مصنوعی", callback_data="m:prompts"),
        types.InlineKeyboardButton("🔄 همگام‌سازی مجدد از Gist", callback_data="m:sync"),
        types.InlineKeyboardButton("♻️ بازگردانی تنظیمات پیش‌فرض", callback_data="m:reset_ask"),
    )
    return kb


def build_cancel_markup(back_cb="m:home"):
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("❌ انصراف و بازگشت", callback_data=back_cb))
    return kb


def safe_edit(admin_bot, chat_id, msg_id, text, reply_markup=None):
    try:
        admin_bot.edit_message_text(
            text,
            chat_id=chat_id,
            message_id=msg_id,
            reply_markup=reply_markup,
        )
    except Exception:
        admin_bot.send_message(chat_id, text, reply_markup=reply_markup)


def show_buttons_list(admin_bot, chat_id, msg_id=None):
    snap = cfg.get_config_snapshot()
    kb = types.InlineKeyboardMarkup(row_width=1)
    for key, title in BUTTON_TITLES_FA.items():
        bdata = snap["buttons"].get(key, {})
        vis = "👁" if bdata.get("visible", True) else "🙈"
        label = bdata.get("label", title)
        kb.add(types.InlineKeyboardButton(f"{vis} {label}", callback_data=f"b:sel:{key}"))
    kb.add(types.InlineKeyboardButton("🔙 منوی اصلی پنل", callback_data="m:home"))
    text = "🔘 یک دکمه را برای تغییر اسم یا مخفی/نمایان کردن انتخاب کن:"
    if msg_id:
        safe_edit(admin_bot, chat_id, msg_id, text, kb)
    else:
        admin_bot.send_message(chat_id, text, reply_markup=kb)


def show_button_detail(admin_bot, chat_id, msg_id, btn_key):
    bdata = cfg.get_btn(btn_key)
    vis_text = "نمایان ✅" if bdata.get("visible", True) else "مخفی 🙈"
    toggle_label = "🙈 مخفی کردن دکمه" if bdata.get("visible", True) else "👁 نمایش دادن دکمه"
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(types.InlineKeyboardButton("✏️ تغییر اسم دکمه", callback_data=f"b:ren:{btn_key}"))
    if btn_key != "back":
        kb.add(types.InlineKeyboardButton(toggle_label, callback_data=f"b:tog:{btn_key}"))
    kb.add(types.InlineKeyboardButton("🔙 لیست دکمه‌ها", callback_data="m:btns"))
    text = (
        f"⚙️ تنظیمات دکمه: {BUTTON_TITLES_FA.get(btn_key, btn_key)}\n\n"
        f"• اسم فعلی: {bdata['label']}\n"
        f"• وضعیت نمایش: {vis_text}"
    )
    safe_edit(admin_bot, chat_id, msg_id, text, kb)


def show_custom_buttons_list(admin_bot, chat_id, msg_id=None):
    customs = cfg.get_custom_buttons()
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("➕ افزودن دکمه متنی جدید", callback_data="c:add_text"),
        types.InlineKeyboardButton("✨ افزودن دکمه هوش مصنوعی جدید", callback_data="c:add_ai"),
    )
    for cb in customs:
        vis = "👁" if cb.get("visible", True) else "🙈"
        kind = "🤖" if cb.get("type") == "ai" else "💬"
        kb.add(
            types.InlineKeyboardButton(
                f"{vis} {kind} {cb['label']}", callback_data=f"c:sel:{cb['id']}"
            )
        )
    kb.add(types.InlineKeyboardButton("🔙 منوی اصلی پنل", callback_data="m:home"))
    text = (
        f"➕ مدیریت دکمه‌های سفارشی (تعداد فعلی: {len(customs)})\n\n"
        "• دکمه متنی: با کلیک رویش یک متن ثابت ارسال می‌کند.\n"
        "• دکمه هوش مصنوعی: با پرامپت دلخواهت روی فایل‌های صف اجرا می‌شود."
    )
    if msg_id:
        safe_edit(admin_bot, chat_id, msg_id, text, kb)
    else:
        admin_bot.send_message(chat_id, text, reply_markup=kb)


def show_custom_button_detail(admin_bot, chat_id, msg_id, custom_id):
    cb = cfg.get_custom_button_by_id(custom_id)
    if not cb:
        show_custom_buttons_list(admin_bot, chat_id, msg_id)
        return
    vis_text = "نمایان ✅" if cb.get("visible", True) else "مخفی 🙈"
    kind_text = "هوش مصنوعی (AI)" if cb.get("type") == "ai" else "پاسخ متنی ثابت"
    toggle_label = "🙈 مخفی کردن" if cb.get("visible", True) else "👁 نمایش دادن"
    preview = cb["content"][:250] + ("..." if len(cb["content"]) > 250 else "")
    kb = types.InlineKeyboardMarkup(row_width=1)
    kb.add(
        types.InlineKeyboardButton("✏️ تغییر اسم دکمه", callback_data=f"c:ren:{custom_id}"),
        types.InlineKeyboardButton("📝 ویرایش متن / پرامپت", callback_data=f"c:edit:{custom_id}"),
        types.InlineKeyboardButton(toggle_label, callback_data=f"c:tog:{custom_id}"),
        types.InlineKeyboardButton("🗑 حذف کامل دکمه", callback_data=f"c:del:{custom_id}"),
        types.InlineKeyboardButton("🔙 لیست دکمه‌های سفارشی", callback_data="m:cust"),
    )
    text = (
        f"⚙️ دکمه سفارشی: {cb['label']}\n"
        f"• نوع: {kind_text}\n"
        f"• وضعیت: {vis_text}\n\n"
        f"محتوا:\n{preview}"
    )
    safe_edit(admin_bot, chat_id, msg_id, text, kb)


def show_messages_list(admin_bot, chat_id, msg_id=None):
    kb = types.InlineKeyboardMarkup(row_width=1)
    for key, title in MESSAGE_TITLES_FA.items():
        kb.add(types.InlineKeyboardButton(f"💬 {title}", callback_data=f"t:sel:{key}"))
    kb.add(types.InlineKeyboardButton("🔙 منوی اصلی پنل", callback_data="m:home"))
    text = "💬 کدام متن ربات را می‌خواهی ویرایش کنی؟"
    if msg_id:
        safe_edit(admin_bot, chat_id, msg_id, text, kb)
    else:
        admin_bot.send_message(chat_id, text, reply_markup=kb)


def show_prompts_list(admin_bot, chat_id, msg_id=None):
    kb = types.InlineKeyboardMarkup(row_width=1)
    for key, title in PROMPT_TITLES_FA.items():
        kb.add(types.InlineKeyboardButton(f"🤖 {title}", callback_data=f"p:sel:{key}"))
    kb.add(types.InlineKeyboardButton("🔙 منوی اصلی پنل", callback_data="m:home"))
    text = "🤖 کدام پرامپت هوش مصنوعی را می‌خواهی ویرایش کنی؟"
    if msg_id:
        safe_edit(admin_bot, chat_id, msg_id, text, kb)
    else:
        admin_bot.send_message(chat_id, text, reply_markup=kb)


def create_admin_bot():
    token = os.environ.get("ADMIN_BOT_TOKEN", "").strip()
    if not token:
        print("[AdminBot] ADMIN_BOT_TOKEN not set. Admin bot disabled.")
        return None

    admin_bot = telebot.TeleBot(token)

    @admin_bot.message_handler(commands=["start", "panel", "cancel"])
    def handle_panel(message):
        if not is_authorized(message.from_user.id):
            return
        admin_states.pop(message.from_user.id, None)
        admin_bot.send_message(
            message.chat.id,
            "🎛 پنل مدیریت اختصاصی ربات جزوه‌ساز\n\n"
            "هر تغییری اینجا بدهی همان لحظه در ربات اصلی اعمال و در GitHub Gist ذخیره می‌شود.\n"
            "💡 برای دیدن دکمه‌های جدید در چت ربات اصلی، دستور /menu را بزن.",
            reply_markup=build_home_markup(),
        )

    @admin_bot.callback_query_handler(func=lambda call: True)
    def handle_callbacks(call):
        if not is_authorized(call.from_user.id):
            return
        admin_bot.answer_callback_query(call.id)
        data = call.data or ""
        chat_id = call.message.chat.id
        msg_id = call.message.message_id
        uid = call.from_user.id

        if data == "m:home":
            admin_states.pop(uid, None)
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                "🎛 پنل مدیریت اختصاصی ربات جزوه‌ساز\nیک بخش را انتخاب کن:",
                build_home_markup(),
            )
        elif data == "m:btns":
            admin_states.pop(uid, None)
            show_buttons_list(admin_bot, chat_id, msg_id)
        elif data.startswith("b:sel:"):
            btn_key = data.split(":", 2)[2]
            show_button_detail(admin_bot, chat_id, msg_id, btn_key)
        elif data.startswith("b:ren:"):
            btn_key = data.split(":", 2)[2]
            admin_states[uid] = {"action": "rename_btn", "key": btn_key}
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                f"✏️ اسم جدید برای دکمه «{cfg.get_btn_label(btn_key)}» را بفرست (می‌توانی ایموجی هم بگذاری):",
                build_cancel_markup(f"b:sel:{btn_key}"),
            )
        elif data.startswith("b:tog:"):
            btn_key = data.split(":", 2)[2]
            cfg.toggle_button_visibility(btn_key)
            show_button_detail(admin_bot, chat_id, msg_id, btn_key)

        elif data == "m:cust":
            admin_states.pop(uid, None)
            show_custom_buttons_list(admin_bot, chat_id, msg_id)
        elif data in ("c:add_text", "c:add_ai"):
            btn_type = "ai" if data == "c:add_ai" else "text"
            admin_states[uid] = {"action": "add_custom_label", "type": btn_type}
            kind = "هوش مصنوعی" if btn_type == "ai" else "متنی"
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                f"➕ مرحله ۱ از ۲ ({kind}):\nاسم دکمه جدید را بفرست (مثلاً: «🌐 ترجمه کامل»):",
                build_cancel_markup("m:cust"),
            )
        elif data.startswith("c:sel:"):
            cid = data.split(":", 2)[2]
            show_custom_button_detail(admin_bot, chat_id, msg_id, cid)
        elif data.startswith("c:ren:"):
            cid = data.split(":", 2)[2]
            admin_states[uid] = {"action": "rename_custom", "id": cid}
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                "✏️ اسم جدید این دکمه سفارشی را بفرست:",
                build_cancel_markup(f"c:sel:{cid}"),
            )
        elif data.startswith("c:edit:"):
            cid = data.split(":", 2)[2]
            admin_states[uid] = {"action": "edit_custom_content", "id": cid}
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                "📝 متن پاسخ یا پرامپت جدید این دکمه را بفرست:",
                build_cancel_markup(f"c:sel:{cid}"),
            )
        elif data.startswith("c:tog:"):
            cid = data.split(":", 2)[2]
            cfg.toggle_custom_button(cid)
            show_custom_button_detail(admin_bot, chat_id, msg_id, cid)
        elif data.startswith("c:del:"):
            cid = data.split(":", 2)[2]
            cfg.delete_custom_button(cid)
            show_custom_buttons_list(admin_bot, chat_id, msg_id)

        elif data == "m:msgs":
            admin_states.pop(uid, None)
            show_messages_list(admin_bot, chat_id, msg_id)
        elif data.startswith("t:sel:"):
            mkey = data.split(":", 2)[2]
            current = cfg.get_msg(mkey)
            kb = types.InlineKeyboardMarkup(row_width=1)
            kb.add(
                types.InlineKeyboardButton("✏️ ویرایش این متن", callback_data=f"t:edit:{mkey}"),
                types.InlineKeyboardButton("🔙 لیست پیام‌ها", callback_data="m:msgs"),
            )
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                f"💬 {MESSAGE_TITLES_FA.get(mkey, mkey)}\n\nمتن فعلی:\n{current}",
                kb,
            )
        elif data.startswith("t:edit:"):
            mkey = data.split(":", 2)[2]
            admin_states[uid] = {"action": "edit_msg", "key": mkey}
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                f"✏️ متن جدید برای «{MESSAGE_TITLES_FA.get(mkey, mkey)}» را بفرست:",
                build_cancel_markup(f"t:sel:{mkey}"),
            )

        elif data == "m:prompts":
            admin_states.pop(uid, None)
            show_prompts_list(admin_bot, chat_id, msg_id)
        elif data.startswith("p:sel:"):
            pkey = data.split(":", 2)[2]
            current = cfg.get_prompt(pkey)
            preview = current[:1200] + ("\n..." if len(current) > 1200 else "")
            kb = types.InlineKeyboardMarkup(row_width=1)
            kb.add(
                types.InlineKeyboardButton("✏️ ویرایش این پرامپت", callback_data=f"p:edit:{pkey}"),
                types.InlineKeyboardButton("🔙 لیست پرامپت‌ها", callback_data="m:prompts"),
            )
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                f"🤖 {PROMPT_TITLES_FA.get(pkey, pkey)}\n\nمتن فعلی:\n{preview}",
                kb,
            )
        elif data.startswith("p:edit:"):
            pkey = data.split(":", 2)[2]
            admin_states[uid] = {"action": "edit_prompt", "key": pkey}
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                f"🤖 پرامپت جدید برای «{PROMPT_TITLES_FA.get(pkey, pkey)}» را بفرست (قوانین ریاضی و برچسب [تخته] خودکار در انتها اضافه می‌شوند):",
                build_cancel_markup(f"p:sel:{pkey}"),
            )

        elif data == "m:sync":
            ok, msg = cfg.load_config()
            icon = "✅" if ok else "⚠️"
            safe_edit(admin_bot, chat_id, msg_id, f"{icon} {msg}", build_home_markup())

        elif data == "m:reset_ask":
            kb = types.InlineKeyboardMarkup(row_width=2)
            kb.add(
                types.InlineKeyboardButton("✅ بله، ریست شود", callback_data="m:reset_yes"),
                types.InlineKeyboardButton("❌ خیر", callback_data="m:home"),
            )
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                "⚠️ تمام اسم دکمه‌ها، دکمه‌های سفارشی، متن‌ها و پرامپت‌ها به حالت اولیه برمی‌گردد. مطمئنی؟",
                kb,
            )
        elif data == "m:reset_yes":
            ok, msg = cfg.reset_to_defaults()
            icon = "✅" if ok else "⚠️"
            safe_edit(
                admin_bot,
                chat_id,
                msg_id,
                f"{icon} تنظیمات به حالت پیش‌فرض برگشت.\n{msg}",
                build_home_markup(),
            )

    @admin_bot.message_handler(content_types=["text"])
    def handle_admin_text(message):
        uid = message.from_user.id
        if not is_authorized(uid):
            return
        state = admin_states.get(uid)
        if not state:
            admin_bot.send_message(
                message.chat.id,
                "از دکمه‌های پنل مدیریت زیر استفاده کن 👇",
                reply_markup=build_home_markup(),
            )
            return

        text = (message.text or "").strip()
        if not text:
            return

        action = state["action"]

        if action == "rename_btn":
            admin_states.pop(uid, None)
            ok, msg = cfg.update_button_label(state["key"], text)
            icon = "✅" if ok else "⚠️"
            admin_bot.send_message(
                message.chat.id,
                f"{icon} اسم دکمه به «{text}» تغییر کرد.\n{msg}\n\n💡 در ربات اصلی /menu را بزن تا کیبورد آپدیت شود.",
                reply_markup=build_home_markup(),
            )

        elif action == "edit_msg":
            admin_states.pop(uid, None)
            ok, msg = cfg.update_message(state["key"], text)
            icon = "✅" if ok else "⚠️"
            admin_bot.send_message(
                message.chat.id,
                f"{icon} متن پیام آپدیت شد.\n{msg}",
                reply_markup=build_home_markup(),
            )

        elif action == "edit_prompt":
            admin_states.pop(uid, None)
            ok, msg = cfg.update_prompt(state["key"], text)
            icon = "✅" if ok else "⚠️"
            admin_bot.send_message(
                message.chat.id,
                f"{icon} پرامپت هوش مصنوعی آپدیت شد.\n{msg}",
                reply_markup=build_home_markup(),
            )

        elif action == "add_custom_label":
            btn_type = state["type"]
            admin_states[uid] = {
                "action": "add_custom_content",
                "type": btn_type,
                "label": text,
            }
            if btn_type == "ai":
                prompt_ask = "✨ مرحله ۲ از ۲:\nپرامپت هوش مصنوعی که می‌خواهی روی فایل‌های صف اجرا شود را بنویس (فارسی یا انگلیسی):"
            else:
                prompt_ask = "💬 مرحله ۲ از ۲:\nمتنی که می‌خواهی با زدن این دکمه ارسال شود را بفرست:"
            admin_bot.send_message(
                message.chat.id,
                prompt_ask,
                reply_markup=build_cancel_markup("m:cust"),
            )

        elif action == "add_custom_content":
            admin_states.pop(uid, None)
            ok, msg = cfg.add_custom_button(state["label"], state["type"], text)
            icon = "✅" if ok else "⚠️"
            admin_bot.send_message(
                message.chat.id,
                f"{icon} دکمه سفارشی «{state['label']}» اضافه شد.\n{msg}\n\n💡 در ربات اصلی /menu را بزن تا دکمه جدید ظاهر شود.",
                reply_markup=build_home_markup(),
            )

        elif action == "rename_custom":
            admin_states.pop(uid, None)
            ok, msg = cfg.update_custom_button(state["id"], "label", text)
            icon = "✅" if ok else "⚠️"
            admin_bot.send_message(
                message.chat.id,
                f"{icon} اسم دکمه سفارشی به «{text}» تغییر کرد.\n{msg}",
                reply_markup=build_home_markup(),
            )

        elif action == "edit_custom_content":
            admin_states.pop(uid, None)
            ok, msg = cfg.update_custom_button(state["id"], "content", text)
            icon = "✅" if ok else "⚠️"
            admin_bot.send_message(
                message.chat.id,
                f"{icon} محتوای دکمه سفارشی آپدیت شد.\n{msg}",
                reply_markup=build_home_markup(),
            )

    return admin_bot


def start_admin_bot_in_background():
    admin_bot = create_admin_bot()
    if not admin_bot:
        return None

    def _poll():
        print("[AdminBot] Started polling...")
        while True:
            try:
                admin_bot.infinity_polling(timeout=30, long_polling_timeout=25)
            except Exception as exc:
                print(f"[AdminBot] Polling error: {exc}")
                time.sleep(5)

    t = threading.Thread(target=_poll, daemon=True)
    t.start()
    return t
               
