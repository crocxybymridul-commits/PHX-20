import asyncio
import json
import html
import os
import re
import shutil
from pathlib import Path
import urllib.parse
import requests
from cryptography.fernet import Fernet
from io import BytesIO
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaVideo
from telegram.ext import ContextTypes, Defaults
from telegram.error import RetryAfter, Forbidden, BadRequest, TelegramError

try:
    import qrcode
except ImportError:
    qrcode = None

import config
import database as db

users_state = {}
admin_states = {}
payment_wizard_data = {}

async def _answer_callback_quietly(query):
    try:
        await query.answer()
    except Exception:
        pass

def content_protection_enabled() -> bool:
    """Read the live setting; this avoids requiring a restart after toggling."""
    return db.get_setting("restrict_content") == "1"

def get_welcome_video_ids(raw=None) -> list:
    """Return configured legacy welcome Telegram file IDs (maximum five)."""
    raw = (db.get_setting("welcome_video_ids") if raw is None else raw) or "[]"
    try:
        values = json.loads(raw)
        if not isinstance(values, list):
            return []
        return [str(value) for value in values if value][:5]
    except (TypeError, ValueError):
        return []


def get_welcome_video_files(raw=None) -> list:
    raw=(db.get_setting('welcome_video_files') if raw is None else raw) or '[]'
    try:
        values=json.loads(raw)
        return [str(v) for v in values if v and os.path.isfile(str(v))][:7] if isinstance(values,list) else []
    except Exception: return []

async def send_uploaded_video_album(bot, chat_id, paths, protect=False):
    paths=[p for p in paths if os.path.isfile(p)][:7]
    if not paths: return []
    handles=[]
    try:
        for path in paths: handles.append(open(path,'rb'))
        media=[InputMediaVideo(media=f) for f in handles]
        return await bot.send_media_group(chat_id=chat_id,media=media,protect_content=protect)
    finally:
        for f in handles:
            try: f.close()
            except Exception: pass

async def send_local_media(bot, chat_id, path, media_type, caption=None, reply_markup=None, protect=False, parse_mode=None):
    if path and os.path.isfile(path):
        with open(path,'rb') as media:
            if media_type=='photo': return await bot.send_photo(chat_id=chat_id,photo=media,caption=caption,reply_markup=reply_markup,protect_content=protect,parse_mode=parse_mode)
            if media_type=='video': return await bot.send_video(chat_id=chat_id,video=media,caption=caption,reply_markup=reply_markup,protect_content=protect,parse_mode=parse_mode)
    if media_type=='photo': return await bot.send_photo(chat_id=chat_id,photo=path,caption=caption,reply_markup=reply_markup,protect_content=protect,parse_mode=parse_mode)
    return await bot.send_video(chat_id=chat_id,video=path,caption=caption,reply_markup=reply_markup,protect_content=protect,parse_mode=parse_mode)



def build_qr_bytes(upi_uri: str, filename: str = "payment_qr.png"):
    """Create a QR image locally when qrcode is installed, otherwise use the
    QR Server HTTP API as a safe fallback. This keeps customer bots usable
    even when an optional QR/Pillow wheel could not be installed.
    """
    if qrcode is not None:
        qr = qrcode.make(upi_uri)
        out = BytesIO()
        qr.save(out, format="PNG")
        out.seek(0)
        out.name = filename
        return out

    import requests
    from urllib.parse import quote
    url = (
        "https://api.qrserver.com/v1/create-qr-code/"
        f"?size=500x500&margin=10&data={quote(upi_uri, safe='')}"
    )
    response = requests.get(url, timeout=15)
    response.raise_for_status()
    out = BytesIO(response.content)
    out.seek(0)
    out.name = filename
    return out

def refresh_admins():
    try:
        ids=[int(config.PERMANENT_ADMIN)] + [int(x) for x in getattr(config, "FATHER_ADMIN_IDS", [])]
        ids.extend(int(uid) for uid,_ in db.get_new_admins())
        config.ADMINS=list(dict.fromkeys(ids))
    except Exception:
        config.ADMINS=[config.PERMANENT_ADMIN]
    return config.ADMINS

def is_admin(user_id: int) -> bool:
    return int(user_id) in refresh_admins()

def is_permanent_admin(user_id: int) -> bool:
    # The Son Bot's configured owner is always PADMIN; Father Bot operators
    # also retain PADMIN access when provisioned through FATHER_ADMIN_IDS.
    return int(user_id) == int(config.PERMANENT_ADMIN) or int(user_id) in [
        int(x) for x in getattr(config, "FATHER_ADMIN_IDS", [])
    ]


async def enforce_admin_access(update: Update, context: ContextTypes.DEFAULT_TYPE, action="use this feature"):
    # All registered admins have equal operational power. Legacy admin-premium
    # records are ignored for permissions; PADMIN remains the reset-capable owner.
    return is_admin(update.effective_user.id)


# ========================================================
# 📢 FAST NON-BLOCKING BROADCAST SYSTEM
# ========================================================

# Telegram broadcast delivery. Each recipient receives one header + one copy.
# Keep concurrency moderate to reduce Telegram flood-control responses.
BROADCAST_CONCURRENCY = 8
BROADCAST_RETRY_LIMIT = 5

broadcast_running = False


async def send_to_user(context, uid: int, source_chat_id: int, message_id: int, delay: int):
    # Send the label once. The previous code referenced an undefined
    # header_message_id after a successful copy, which caused the whole
    # operation to be retried and the same content to be delivered repeatedly.
    try:
        header = await context.bot.send_message(
            chat_id=uid,
            text="🔊 BROADCAST",
            protect_content=content_protection_enabled()
        )
    except RetryAfter as e:
        # Telegram explicitly rejected this request due to rate limits.
        await asyncio.sleep(float(e.retry_after) + 1)
        try:
            header = await context.bot.send_message(
                chat_id=uid,
                text="🔊 BROADCAST",
                protect_content=content_protection_enabled()
            )
        except Forbidden:
            return "dead", uid
        except Exception:
            return "failed", uid
    except Forbidden:
        return "dead", uid
    except Exception:
        return "failed", uid

    retries = 0
    while True:
        try:
            sent = await context.bot.copy_message(
                chat_id=uid,
                from_chat_id=source_chat_id,
                message_id=message_id,
                protect_content=content_protection_enabled()
            )
            # Schedule cleanup only after Telegram confirms successful delivery.
            context.application.create_task(
                delete_message_after(context, uid, sent.message_id, delay)
            )
            context.application.create_task(
                delete_message_after(context, uid, header.message_id, delay)
            )
            return "success", uid
        except RetryAfter as e:
            # RetryAfter means Telegram rate-limited the request; retry this
            # copy only, without resending the already delivered header.
            retries += 1
            if retries >= BROADCAST_RETRY_LIMIT:
                return "failed", uid
            await asyncio.sleep(float(e.retry_after) + 1)
        except Forbidden:
            return "dead", uid
        except BadRequest as e:
            error_text = str(e).lower()
            if any(error in error_text for error in (
                "chat not found", "user not found", "bot was blocked",
                "user is deactivated", "forbidden"
            )):
                return "dead", uid
            return "failed", uid
        except TelegramError:
            # A transport/server error can occur after Telegram accepted the
            # message. Do not resend on an ambiguous result: that creates dupes.
            return "failed", uid
        except Exception:
            # Never blindly retry an unknown result after a send attempt.
            return "failed", uid


async def run_broadcast(context, admin_chat_id: int, users: list, source_chat_id: int, message_id: int, delay: int):
    users = list(dict.fromkeys(users))
    semaphore = asyncio.Semaphore(BROADCAST_CONCURRENCY)
    sent_count = 0
    dead_count = 0
    failed_count = 0
    dead_users = []

    async def worker(uid):
        nonlocal sent_count, dead_count, failed_count
        async with semaphore:
            status, user_id = await send_to_user(
                context=context, uid=uid, source_chat_id=source_chat_id,
                message_id=message_id, delay=delay
            )
            if status == "success":
                sent_count += 1
            elif status == "dead":
                dead_count += 1
                dead_users.append(user_id)
            else:
                failed_count += 1

    tasks = [asyncio.create_task(worker(uid)) for uid in users]
    await asyncio.gather(*tasks)

    for uid in dead_users:
        try: db.remove_user(uid)
        except Exception: pass

    try:
        await context.bot.send_message(
            chat_id=admin_chat_id,
            text=(
                "✅ <b>Broadcast Finished</b>\n\n"
                f"📨 Sent: <b>{sent_count}</b>\n"
                f"💀 Dead/Blocked Removed: <b>{dead_count}</b>\n"
                f"⚠️ Failed: <b>{failed_count}</b>\n"
                f"👥 Total Processed: <b>{len(users)}</b>"
            ),
            parse_mode="HTML"
        )
    except Exception:
        pass


async def start_background_broadcast(context, admin_chat_id: int, users: list, source_chat_id: int, message_id: int, delay: int):
    global broadcast_running

    if broadcast_running:
        await context.bot.send_message(
            chat_id=admin_chat_id,
            text="⚠️ A broadcast is already running."
        )
        return

    broadcast_running = True
    try:
        await context.bot.send_message(
            chat_id=admin_chat_id,
            text=(
                "🚀 <b>Broadcast Started</b>\n\n"
                f"👥 Live Users: <b>{len(users)}</b>\n"
                "⚡ Running in background..."
            ),
            parse_mode="HTML"
        )
        await run_broadcast(
            context=context, admin_chat_id=admin_chat_id, users=users,
            source_chat_id=source_chat_id, message_id=message_id, delay=delay
        )
    finally:
        broadcast_running = False


async def send_file_to_user(context, uid, file_bytes, file_path, delay):
    retries = 0
    while True:
        try:
            stream = BytesIO(file_bytes)
            stream.name = os.path.basename(file_path) or "broadcast"
            if file_path.lower().endswith(".mp4"):
                sent = await context.bot.send_video(chat_id=uid, video=stream)
            else:
                sent = await context.bot.send_document(chat_id=uid, document=stream)

            context.application.create_task(
                delete_message_after(context, uid, sent.message_id, delay)
            )
            return "success", uid
        except RetryAfter as e:
            retries += 1
            if retries >= BROADCAST_RETRY_LIMIT:
                return "failed", uid
            await asyncio.sleep(float(e.retry_after) + 1)
        except Forbidden:
            return "dead", uid
        except BadRequest as e:
            error_text = str(e).lower()
            permanent_errors = ("chat not found", "user not found", "bot was blocked", "user is deactivated", "forbidden")
            return ("dead", uid) if any(error in error_text for error in permanent_errors) else ("failed", uid)
        except TelegramError:
            # Avoid duplicate files when the API outcome is uncertain.
            return "failed", uid
        except Exception:
            return "failed", uid


async def run_file_broadcast(context, admin_chat_id, users, file_path, file_bytes, delay):
    users = list(dict.fromkeys(users))
    semaphore = asyncio.Semaphore(BROADCAST_CONCURRENCY)
    sent_count = 0
    dead_count = 0
    failed_count = 0
    dead_users = []

    async def worker(uid):
        nonlocal sent_count, dead_count, failed_count
        async with semaphore:
            status, user_id = await send_file_to_user(context=context, uid=uid, file_bytes=file_bytes, file_path=file_path, delay=delay)
            if status == "success":
                sent_count += 1
            elif status == "dead":
                dead_count += 1
                dead_users.append(user_id)
            else:
                failed_count += 1

    tasks = [asyncio.create_task(worker(uid)) for uid in users]
    await asyncio.gather(*tasks)

    for uid in dead_users:
        try: db.remove_user(uid)
        except Exception: pass

    try:
        await context.bot.send_message(
            chat_id=admin_chat_id,
            text=(
                "✅ <b>File Broadcast Finished</b>\n\n"
                f"📨 Sent: <b>{sent_count}</b>\n"
                f"💀 Dead/Blocked Removed: <b>{dead_count}</b>\n"
                f"⚠️ Failed: <b>{failed_count}</b>\n"
                f"👥 Total Processed: <b>{len(users)}</b>"
            ),
            parse_mode="HTML"
        )
    except Exception:
        pass


async def start_background_file_broadcast(context, admin_chat_id, users, file_path, file_bytes, delay):
    global broadcast_running
    if broadcast_running:
        await context.bot.send_message(
            chat_id=admin_chat_id,
            text="⚠️ A broadcast is already running."
        )
        return
    broadcast_running = True
    try:
        await context.bot.send_message(
            chat_id=admin_chat_id,
            text=f"🚀 <b>File Broadcast Started</b>\n\n👥 Users: <b>{len(users)}</b>",
            parse_mode="HTML"
        )
        await run_file_broadcast(context, admin_chat_id, users, file_path, file_bytes, delay)
    finally:
        broadcast_running = False


# ========================================================
# 🎨 DYNAMIC COLOR LOGIC
# ========================================================

def get_menu_style(btn_id: int) -> str:
    """Return Telegram's native button style. Custom admin color always wins.
    Default menu: Blue, Green, Blue, Green, ... with the final button Red.
    """
    color = (db.get_setting(f"menu_color_{btn_id}") or "").upper()
    if color == "R":
        return "danger"
    if color == "G":
        return "success"
    if color == "B":
        return "primary"

    buttons = db.get_menu_buttons()
    last_id = max(buttons.keys(), default=btn_id)
    if btn_id == last_id:
        return "danger"
    return "primary" if btn_id % 2 == 1 else "success"


def get_premium_style(btn_id: int) -> str:
    color = db.get_setting(f"btn_color_{btn_id}")
    if color:
        color = color.upper()
        if color == "R": return "danger"    
        if color == "G": return "success"   
        if color == "B": return "primary"   

    if btn_id % 2 != 0:
        return "success" 
    else:
        return "primary" 


# ========================================================
# 🎨 BOT BUTTONS & MENUS
# ========================================================

def main_menu():
    """Build a customer keyboard using every configured plan/menu row.

    Themes 2/3 show all premium plans first and every configured menu button
    below them in pairs. Theme 1 keeps its premium submenu entry only when the
    first row is the unchanged legacy PREMIUM label. Custom rows use their
    saved URL when present; default DEMO/CONTACT rows retain their fallback
    links.
    """
    demo_link = db.get_setting("demo_link")
    contact_link = db.get_setting("contact_link")
    m_btns = db.get_menu_buttons()
    theme = str(db.get_setting("selected_theme") or "1")
    keyboard = []

    if theme in ("2", "3"):
        for btn_id, text, price in db.get_premium_buttons():
            keyboard.append([InlineKeyboardButton(
                f"{text} - ₹{price}", callback_data=f"plan_{btn_id}",
                style=get_premium_style(btn_id),
            )])
        all_menu_rows = list(m_btns.items())
        for idx in range(0, len(all_menu_rows), 2):
            row = []
            for btn_id, (text, link) in all_menu_rows[idx:idx + 2]:
                btn_style = get_menu_style(btn_id)
                normalized = (text or "").strip().upper()
                if btn_id == 1 and not link:
                    row.append(InlineKeyboardButton(text, callback_data="premium", style=btn_style))
                elif btn_id == 2 and normalized == "DEMO" and not link:
                    row.append(InlineKeyboardButton(text, url=demo_link, style=btn_style) if demo_link else InlineKeyboardButton(text, callback_data=f"custom_btn_{btn_id}", style=btn_style))
                elif btn_id == 3 and normalized == "CONTACT" and not link:
                    row.append(InlineKeyboardButton(text, url=contact_link, style=btn_style) if contact_link else InlineKeyboardButton(text, callback_data=f"custom_btn_{btn_id}", style=btn_style))
                elif normalized == "CONTACT":
                    row.append(InlineKeyboardButton(text, callback_data=f"custom_btn_{btn_id}", style=btn_style))
                elif link:
                    row.append(InlineKeyboardButton(text, url=link, style=btn_style))
                else:
                    row.append(InlineKeyboardButton(text, callback_data=f"custom_btn_{btn_id}", style=btn_style))
            if row:
                keyboard.append(row)
        return InlineKeyboardMarkup(keyboard)

    # Theme 1: legacy Premium submenu for the unchanged first-row label only.
    for btn_id, (text, link) in m_btns.items():
        btn_style = get_menu_style(btn_id)
        normalized = (text or "").strip().upper()
        if btn_id == 1 and not link:
            keyboard.append([InlineKeyboardButton(text, callback_data="premium", style=btn_style)])
        elif btn_id == 2 and normalized == "DEMO" and not link:
            keyboard.append([InlineKeyboardButton(text, url=demo_link, style=btn_style)] if demo_link else [InlineKeyboardButton(text, callback_data=f"custom_btn_{btn_id}", style=btn_style)])
        elif btn_id == 3 and normalized == "CONTACT" and not link:
            keyboard.append([InlineKeyboardButton(text, url=contact_link, style=btn_style)] if contact_link else [InlineKeyboardButton(text, callback_data=f"custom_btn_{btn_id}", style=btn_style)])
        elif normalized == "CONTACT":
            keyboard.append([InlineKeyboardButton(text, callback_data=f"custom_btn_{btn_id}", style=btn_style)])
        elif link:
            keyboard.append([InlineKeyboardButton(text, url=link, style=btn_style)])
        else:
            keyboard.append([InlineKeyboardButton(text, callback_data=f"custom_btn_{btn_id}", style=btn_style)])
    return InlineKeyboardMarkup(keyboard)

def premium_menu():
    btns = db.get_premium_buttons()
    keyboard = []
    for btn in btns:
        btn_id = btn[0]
        btn_style = get_premium_style(btn_id)
        keyboard.append([InlineKeyboardButton(f"{btn[1]} - ₹{btn[2]}", callback_data=f"plan_{btn_id}", style=btn_style)])
    keyboard.append([InlineKeyboardButton("⬅️ BACK", callback_data="back_main", style="danger")])
    return InlineKeyboardMarkup(keyboard)

def payment_menu(btn_id):
    keyboard = [
        [InlineKeyboardButton("✅ VERIFY PAYMENT", callback_data=f"verify_{btn_id}", style="success")],
        [InlineKeyboardButton("⬅️ BACK", callback_data="premium", style="danger")]
    ]
    return InlineKeyboardMarkup(keyboard)

def admin_menu():
    """Grouped, readable admin controls. Common setup commands are available as buttons."""
    labels = [
        ("📊 DASHBOARD", "admin_dashboard"), ("ℹ️ BOT INFO", "admin_info"),
        ("💳 PAYMENT GATEWAY", "admin_payment_gateway"), ("📦 MANAGE PLANS", "admin_manage_button"),
        ("🏦 EDIT UPI", "admin_edit_upi"), ("📝 WELCOME MESSAGE", "admin_edit_welcome"),
        ("💎 PREMIUM MESSAGE", "admin_edit_premium"), ("🎬 WELCOME VIDEOS", "admin_welcome_videos"),
        ("📢 USER BROADCAST", "admin_broadcast"), ("🖼 APPROVAL MEDIA", "admin_set_approved"),
        ("📡 LOG CHANNEL", "admin_log_channel"), ("📝 LOG NOTE", "admin_log_note"),
        ("📣 APPROVAL NOTE", "admin_approval_note"), ("🔗 DEMO LINK", "admin_manage_demo"),
        ("☎️ CONTACT LINK", "admin_contact_link"), ("⚙️ MENU BUTTONS", "admin_edit_menu"),
        ("🎨 PREMIUM BUTTON COLOR", "admin_button_color_help"), ("🎨 MENU BUTTON COLOR", "admin_menu_color_help"),
        ("🗑 REMOVE MENU BUTTON", "admin_remove_menu_help"), ("🎨 CHANGE THEME", "admin_change_theme"),
        ("🛡 CONTENT PROTECTION", "admin_restrict_bot"), ("📚 COMMAND GUIDE", "admin_command_guide"),
        ("🗄 DATABASE", "admin_database"), ("➕ ADDDATA", "admin_adddata"),
        ("👑 NEW ADMIN", "admin_new_admin"), ("🗑 REMOVE ADMIN", "admin_remove_admin"), ("💾 SAVE LOGS", "admin_save_logs"), ("♻️ RESET BOT", "admin_reset"),
    ]
    keyboard = []
    for i in range(0, len(labels), 2):
        row = []
        for label, callback in labels[i:i + 2]:
            style = "success" if callback in ("admin_dashboard", "admin_payment_gateway") else "primary"
            row.append(InlineKeyboardButton(label, callback_data=callback, style=style))
        keyboard.append(row)
    return InlineKeyboardMarkup(keyboard)

def padmin_menu():
    # PADMIN receives every ADMIN feature plus the destructive RESET control.
    labels=[(label,callback) for row in admin_menu().inline_keyboard for label,callback in [(button.text,button.callback_data) for button in row] if button.callback_data != "admin_reset"]
    labels.append(("♻️ RESET BOT","padmin_reset"))
    keyboard=[]
    for i in range(0,len(labels),2):
        row=[]
        for text,cb in labels[i:i+2]:
            style="danger" if cb=="padmin_reset" else ("success" if cb in ("admin_dashboard","admin_payment_gateway") else "primary")
            row.append(InlineKeyboardButton(text,callback_data=cb,style=style))
        keyboard.append(row)
    return InlineKeyboardMarkup(keyboard)


async def delete_message_after(context: ContextTypes.DEFAULT_TYPE, chat_id: int, message_id: int, delay: int = 30):
    await asyncio.sleep(delay)
    try:
        await context.bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass


# Welcome placeholders + Telegram custom-emoji markup helpers.
def _welcome_values(user, bot):
    username = ('@' + user.username) if getattr(user, 'username', None) else (getattr(user, 'first_name', None) or 'User')
    botname = getattr(bot, 'first_name', None) or (getattr(bot, 'username', None) or 'Bot')
    if getattr(bot, 'username', None) and not getattr(bot, 'first_name', None):
        botname = '@' + bot.username
    return username, botname

def _render_welcome_template(value, user, bot):
    username, botname = _welcome_values(user, bot)
    value=str(value or '')
    if _welcome_parse_mode(value)=='HTML':
        username=html.escape(username); botname=html.escape(botname)
    return (value.replace('{username}', username)
            .replace('{botname}', botname)
            .replace('{user_id}', str(getattr(user, 'id', ''))))

def _entities_to_html(text, entities):
    text=str(text or '')
    def to_index(offset):
        units=0
        for i,ch in enumerate(text):
            if units>=offset: return i
            units+=2 if ord(ch)>0xFFFF else 1
        return len(text)
    events={}
    basic={'bold':'b','italic':'i','underline':'u','strikethrough':'s','spoiler':'tg-spoiler','code':'code','pre':'pre','blockquote':'blockquote'}
    for ent in entities or []:
        typ=getattr(ent,'type',''); start=to_index(getattr(ent,'offset',0)); end=to_index(getattr(ent,'offset',0)+getattr(ent,'length',0))
        if end<=start: continue
        span=end-start
        if typ in basic: opening=f'<{basic[typ]}>'; closing=f'</{basic[typ]}>'
        elif typ=='text_link' and getattr(ent,'url',None): opening=f'<a href="{html.escape(ent.url,quote=True)}">'; closing='</a>'
        elif typ=='custom_emoji' and getattr(ent,'custom_emoji_id',None): opening=f'<tg-emoji emoji-id="{html.escape(str(ent.custom_emoji_id),quote=True)}">'; closing='</tg-emoji>'
        else: continue
        events.setdefault(start,[]).append((1,-span,opening)); events.setdefault(end,[]).append((0,span,closing))
    out=[]; cursor=0
    for pos in sorted(events):
        out.append(html.escape(text[cursor:pos]))
        for kind,order,tag in sorted(events[pos],key=lambda item:(item[0],item[1])): out.append(tag)
        cursor=pos
    out.append(html.escape(text[cursor:]))
    return ''.join(out) if events else text

def _welcome_parse_mode(value):
    # Only activate HTML parsing when custom-emoji tags are present, preserving
    # existing plain-text welcome messages that contain symbols/angle brackets.
    return 'HTML' if re.search(r'<(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a\s|tg-emoji|tg-spoiler|blockquote)(?:\s|>)', str(value or ''), re.I) else None

# ========================================================
# 🚀 USER START & WELCOME LOGIC
# ========================================================

def son_setup_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton('🌐 WEBPAGE SETUP',callback_data='admin_setup_webpage',style='primary'),InlineKeyboardButton('🔘 BUTTON SETUP',callback_data='admin_setup_button',style='success')],
        [InlineKeyboardButton('🔑 RESET PASSWORD',callback_data='admin_setup_resetpass',style='danger'),InlineKeyboardButton('☎️ CONTACT',url=os.getenv('FATHER_CONTACT_URL','https://t.me/HEXAZONxHERE'),style='primary')],
        [InlineKeyboardButton('♻️ RESET BOT',callback_data='admin_reset',style='danger')]
    ])

def _builder_api_password():
    instance_id=os.getenv('PX9_INSTANCE_ID','').strip()
    base=(os.getenv('FATHER_BOT_WEB_URL','') or os.getenv('FATHER_WEB_URL','')).strip().rstrip('/')
    secret=os.getenv('FATHER_BUILDER_API_SECRET','').strip()
    if not base: return {'error':'Father Bot URL is missing. Set FATHER_BOT_WEB_URL in Railway Variables.'}
    if not instance_id: return {'error':'This Son Bot has no PX9_INSTANCE_ID. Recreate/restart it from Father PADMIN.'}
    if not secret: return {'error':'Builder API secret is missing. Check FATHER_BUILDER_API_SECRET in the Son Bot runtime variables.'}
    if not base.startswith(('https://','http://')): return {'error':'FATHER_BOT_WEB_URL must start with https://'}
    for attempt in range(2):
        try:
            response=requests.post(base+'/api/builder/password',json={'instance_id':instance_id},headers={'X-PX9-Builder-Key':secret},timeout=10)
            if response.ok:
                data=response.json()
                return data if isinstance(data,dict) else {'error':'Father Bot returned an invalid response.'}
            detail=''
            try: detail=(response.json().get('error') or '')[:180]
            except Exception: detail=(response.text or '')[:180]
            if response.status_code<500:
                return {'error':f'Father Bot API returned HTTP {response.status_code}. {detail}'.strip()}
        except Exception as exc:
            detail=f'{type(exc).__name__}: {exc}'[:160]
        if attempt==0: time.sleep(1)
    return {'error':f'Father Bot service did not respond after retry. {detail}'}

async def _send_builder_credentials(message, reset=False):
    result=await asyncio.to_thread(_builder_api_password)
    if not result or result.get('error'):
        reason=(result.get('error') if isinstance(result,dict) else 'Unknown connection error')
        await message.reply_text('⚠️ Web Builder connection failed.\n\n'+reason+'\n\nCheck Father PADMIN → Bots → Generate 5-min Password, Father Bot service health, and Railway Variables.')
        return
    title='🔑 PASSWORD RESET' if reset else '🌐 SON BOT WEBPAGE LOGIN'
    admin_name=result.get('admin_username') or 'Telegram admin username'
    await message.reply_text(f'{title}\n\nURL: {result["url"]}\nUsername: ADMIN, {result["admin_id"]} or @{admin_name}\nPassword: <code>{result["password"]}</code>\n\n⏳ Password valid for 5 minutes and single-use. / Password 5 minute mein expire hoga aur login ke baad dobara use nahi hoga.',parse_mode='HTML')

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id=update.effective_user.id; db.add_user(user_id); users_state[user_id]={'status':'idle','rejects':0}
    # One batched settings read avoids opening a fresh SQLite connection for every field.
    settings = db.get_settings([
        'setup_complete', 'welcome_text', 'welcome_command_mode', 'welcome_msg_id',
        'welcome_chat_id', 'welcome_command_type', 'welcome_command_file_id',
        'welcome_media_type', 'welcome_media_url', 'restrict_content',
        'welcome_auto_delete', 'welcome_video_files', 'welcome_video_ids', 'selected_theme'
    ])
    if update.message and is_admin(user_id) and settings.get('setup_complete')!='1':
        await update.message.reply_text("⚙️ <b>BOT SETUP REQUIRED</b>\n\nThis bot has not been configured. Choose Webpage or Button setup below.\n\nBot abhi configure nahi hua hai. Neeche Webpage ya Button setup choose karo.\n\n<code>/admin</code> — open setup options anytime. / Setup options dobara kholne ke liye /admin likho.",parse_mode='HTML',reply_markup=son_setup_keyboard())
        return
    if not update.message: return
    user=update.effective_user
    text=_render_welcome_template(settings.get('welcome_text') or '', user, context.bot)
    command_mode=(settings.get('welcome_command_mode') or '')
    command_msg_id=settings.get('welcome_msg_id'); command_chat_id=settings.get('welcome_chat_id')
    command_type=(settings.get('welcome_command_type') or 'text')
    command_welcome=(command_mode == 'reply' and command_msg_id and command_chat_id)
    media_type=(settings.get('welcome_media_type') or 'none').lower(); media_url=settings.get('welcome_media_url') or ''
    protect=settings.get('restrict_content') == '1'; delete_seconds=max(0,int(settings.get('welcome_auto_delete') or 0))
    sent=[]; legacy_video_messages=[]
    # Web Builder uploads: send up to seven videos as an album before the welcome message.
    uploaded_videos=get_welcome_video_files(settings.get('welcome_video_files') or '[]')
    if uploaded_videos:
        try: legacy_video_messages.extend(await send_uploaded_video_album(context.bot,user_id,uploaded_videos,protect))
        except Exception: pass
    # Theme-3 legacy welcome videos retain their original 20-second deletion behavior.
    if not uploaded_videos and str(settings.get('selected_theme') or '1')=='3' and media_type=='none':
        video_ids=get_welcome_video_ids(settings.get('welcome_video_ids') or '[]')
        if video_ids:
            try:
                if len(video_ids)==1: legacy_video_messages.append(await context.bot.send_video(user_id,video_ids[0],protect_content=protect))
                else: legacy_video_messages.extend(await context.bot.send_media_group(user_id,[InputMediaVideo(media=x) for x in video_ids],protect_content=protect))
            except Exception: pass
    if command_welcome:
        try:
            source_id=int(command_msg_id); source_chat=int(command_chat_id)
            command_file_id=settings.get('welcome_command_file_id') or ''
            caption=text[:1024] if text else None
            if command_file_id and command_type in ('photo','video','animation'):
                if command_type=='photo': sent.append(await context.bot.send_photo(user_id,command_file_id,caption=caption,reply_markup=main_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(text)))
                elif command_type=='video': sent.append(await context.bot.send_video(user_id,command_file_id,caption=caption,reply_markup=main_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(text)))
                else: sent.append(await context.bot.send_animation(user_id,command_file_id,caption=caption,reply_markup=main_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(text)))
            elif command_type in ('photo','video'):
                sent.append(await context.bot.copy_message(user_id,source_chat,source_id,caption=caption,parse_mode=_welcome_parse_mode(text),reply_markup=main_menu(),protect_content=protect))
            else:
                sent.append(await context.bot.send_message(user_id,text or 'Welcome to the Bot!',reply_markup=main_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(text)))
            if len(text)>1024: sent.append(await context.bot.send_message(user_id,text[1024:],protect_content=protect,parse_mode=_welcome_parse_mode(text)))
        except Exception:
            sent.append(await context.bot.send_message(user_id,text or 'Welcome to the Bot!',reply_markup=main_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(text)))
    elif media_url and media_type in ('photo','video'):
        try:
            caption=text[:1024] if text else None
            if media_type=='photo': msg=await send_local_media(context.bot,user_id,media_url,'photo',caption,main_menu(),protect,_welcome_parse_mode(text))
            else: msg=await send_local_media(context.bot,user_id,media_url,'video',caption,main_menu(),protect,_welcome_parse_mode(text))
            sent.append(msg)
            if len(text)>1024: sent.append(await context.bot.send_message(user_id,text[1024:],protect_content=protect))
        except Exception:
            sent.append(await context.bot.send_message(user_id,text or 'Welcome to the Bot!',reply_markup=main_menu(),protect_content=protect))
    elif text:
        sent.append(await context.bot.send_message(user_id,text,reply_markup=main_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(text)))
    else:
        w_msg_id=settings.get('welcome_msg_id'); w_chat_id=settings.get('welcome_chat_id')
        if w_msg_id and w_chat_id:
            try:
                sent.append(await context.bot.copy_message(user_id,int(w_chat_id),int(w_msg_id),reply_markup=main_menu(),protect_content=protect))
            except Exception: sent.append(await context.bot.send_message(user_id,'Welcome to the Bot!',reply_markup=main_menu(),protect_content=protect))
        else: sent.append(await context.bot.send_message(user_id,'Welcome to the Bot!',reply_markup=main_menu(),protect_content=protect))
    if delete_seconds:
        for message in sent+legacy_video_messages:
            try: context.application.create_task(delete_message_after(context,user_id,message.message_id,delete_seconds))
            except Exception: pass
    elif legacy_video_messages:
        for message in legacy_video_messages:
            try: context.application.create_task(delete_message_after(context,user_id,message.message_id,20))
            except Exception: pass


# ========================================================
# 📜 ALL COMMANDS GUIDE (/cmds)
# ========================================================

async def list_all_cmds(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not await enforce_admin_access(update, context):
        return

    cmds_guide = """
🛠 <b>COMPLETE ADMIN COMMANDS GUIDE (A-Z)</b>

🔹 <b>/admin</b>
👉  Admin Panel

🔹 <b>/premiumkey</b>
👉 New Admin Premium Activation: <code>/premiumkey YOUR-KEY</code>

🔹 <b>/addlink</b>
👉 <code>/addlink [LINK] [BUTTON_ID]</code>

🔹 <b>/admin</b> or <b>/dashboard</b>
👉 Open Admin Panel

🔹 <b>/resetbot</b> or <b>/reset</b>
👉 Full reset: clears all saved bot data and uploaded media (confirmation required)

🔹 <b>/newadmin ID</b> and <b>/remadmin ID</b>
👉 Add or remove an admin

🔹 <b>/broadcast</b> or <b>/sendall</b>
👉 Reply to msg: <code>/broadcast [60]</code> (60s auto-delete)
👉 Local file: <code>/broadcast video.mp4 [120]</code>
<i>*Without time brackets, defaults to 6 hours.</i>

🔹 <b>/button</b>
👉 <code>/button VIP PLAN [99] [1]</code>

🔹 <b>/buttoncolor</b> (🌟 NEW)
👉 Change Premium Button Color: <code>/buttoncolor [BUTTON_ID] [R/G/B]</code>
👉 Example: <code>/buttoncolor [2] [G]</code>

🔹 <b>/cmds</b>
👉 Show this guide

🔹 <b>/demo</b> & <b>/link</b>
👉 <code>/demo [your link] </code>
👉 <code>/link [your link ] </code>

🔹 <b>/menu</b>
👉 With Link: <code>/menu [MY CHANNEL][4][https:]</code>
👉 Without Link: <code>/menu [MY CHANNEL][4]</code>

🔹 <b>/addlogchnl</b>
👉 <code>/addlogchnl https.....</code>
👉 Bot must be admin on the channel.

🔹 <b>/lnote</b> and <b>/anote</b>
👉 <code>/lnote [note for log channel]</code>
👉 <code>/anote [note for approval broadcast]</code>

🔹 <b>/menucolor</b> (🌟 NEW)
👉 Change Main Menu Color: <code>/menucolor [BUTTON_ID] [R/G/B]</code>
👉 Example: <code>/menucolor [5] [R]</code>

🔹 <b>/remove</b>
👉 Remove menu button: <code>/remove 4</code>

🔹 <b>/save</b> & <b>/fset</b>
👉 Backup Bot Settings: <code>/save</code>
👉 Restore Settings: Reply to the backup file with <code>/fset</code>

🔹 <b>/setapprove</b>
👉 Reply to approval message/video: <code>/setapprove</code>

🔹 <b>/setupi</b>
👉 <code>/setupi your_upi@ybl | UPI Name</code>

🔹 <b>/setwelcome</b> & <b>/setpremium</b>
👉 Reply to message/photo: <code>/setwelcome</code>
👉 Reply to message/photo: <code>/setpremium</code>

🔹 <b>/sms</b>
👉 Reply to msg: <code>/sms 123456789 [60]</code> (60s auto-delete)
    """
    await update.message.reply_text(cmds_guide, parse_mode='HTML')


# ========================================================
# 🛠 INTERACTIVE ADMIN PANEL & COMMANDS
# ========================================================

async def padmin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_permanent_admin(update.effective_user.id): return
    refresh_admins()
    await update.message.reply_text("⚡️ <b>PADMIN CONTROL CENTER</b> ⚡️\nFull ADMIN features + reset",parse_mode="HTML",reply_markup=padmin_menu())

async def _send_backup_files(chat_id, context):
    snap=db.get_dashboard_snapshot(); admins=db.get_new_admins()
    logs=(f"BOT LOG SNAPSHOT\n================\nTotal Users: {snap['total_users']}\nLive Users: {snap['live_users']}\nTotal Payments: {snap['total_payments']}\nTotal Revenue: INR {snap['total_amount']}\nNew Admin Count: {snap['new_admin_count']}\n\nNo UPI, usernames, user IDs, screenshots or personal payment details are stored in this log file.\n")
    lf=BytesIO(logs.encode()); lf.name="bot_logs.txt"
    cfg=[]
    for key,cmd in (("upi_id","/setupi"),("demo_link","/demo"),("contact_link","/link")):
        val=db.get_setting(key)
        if val: cfg.append(f"{cmd} {val}")
    for bid,(text,link) in db.get_menu_buttons().items(): cfg.append(f"/menu [{text}][{bid}]"+(f"[{link}]" if link else ""))
    for bid,text,price in db.get_premium_buttons(): cfg.append(f"/button {text} [{price}] [{bid}]")
    for aid,_ in admins: cfg.append(f"/newadmin {aid}")
    cf=BytesIO(("\n".join(cfg)+"\n").encode()); cf.name="bot_config_backup.txt"
    await context.bot.send_document(chat_id=chat_id,document=lf,caption="📊 <b>BOT LOGS BACKUP</b>",parse_mode="HTML")
    await context.bot.send_document(chat_id=chat_id,document=cf,caption="⚙️ <b>BOT CONFIG BACKUP</b> — reply with /fset to restore",parse_mode="HTML")


def new_admin_premium_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💎 BUY PREMIUM LITE • ₹199", callback_data="admin_buy_PREMIUM_LITE", style="primary")],
        [InlineKeyboardButton("🚀 BUY PREMIUM XD • ₹299", callback_data="admin_buy_PREMIUM_XD", style="success")],
        [InlineKeyboardButton("👑 BUY PREMIUM PRO • ₹399", callback_data="admin_buy_PREMIUM_PRO", style="primary")],
        [InlineKeyboardButton("🛠️ BUY CUSTOM PLAN", callback_data="admin_buy_CUSTOM", style="primary")],
        [InlineKeyboardButton("⬅️ BACK", callback_data="admin_back", style="danger")],
    ])

def padmin_premium_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💎 PREMIUM LITE • ₹199", callback_data="padmin_key_PREMIUM_LITE", style="primary")],
        [InlineKeyboardButton("🚀 PREMIUM XD • ₹299", callback_data="padmin_key_PREMIUM_XD", style="success")],
        [InlineKeyboardButton("👑 PREMIUM PRO • ₹399", callback_data="padmin_key_PREMIUM_PRO", style="primary")],
        [InlineKeyboardButton("🛠️ CUSTOM PREMIUM", callback_data="padmin_custom_premium", style="primary")],
        [InlineKeyboardButton("📋 KEY STATUS", callback_data="padmin_key_status", style="success")],
    ])

def premium_plan_text():
    return (
        "╭━━━━━━━━━━━━━━━━━━━━━━╮\n│ 💎 <b>PREMIUM PLANS</b>\n╰━━━━━━━━━━━━━━━━━━━━━━╯\n\n"
        "🆓 <b>FREE</b>\n├ 👥 Users: 500\n├ 💰 Payment Limit: ₹150\n├ ⏳ Duration: 2 Days\n└ 💵 Price: FREE\n\n"
        "💎 <b>PREMIUM LITE</b>\n├ 👥 Users: 2,000\n├ 💰 Payment Limit: ₹800\n├ ⏳ Duration: 7 Days\n└ 💵 Price: ₹199\n\n"
        "🚀 <b>PREMIUM XD</b>\n├ 👥 Users: 4,000\n├ 💰 Payment Limit: ₹1,500\n├ ⏳ Duration: 14 Days\n└ 💵 Price: ₹299\n\n"
        "👑 <b>PREMIUM PRO</b>\n├ 👥 Users: 10,000\n├ 💰 Payment Limit: ₹5,000\n├ ⏳ Duration: 30 Days\n└ 💵 Price: ₹399\n\n"
        "🛠️ <b>CUSTOM PLAN</b>\n├ ✨ Custom limits available\n└ 📩 Contact: @HEXAZONxHERE\n\n"
        "╭━━━━━━━━━━━━━━━━━━━━━━╮\n│ 📌 <b>QUICK SUMMARY</b>\n╰━━━━━━━━━━━━━━━━━━━━━━╯\n"
        "🆓 Free → 500 Users • ₹150 • 2 Days\n💎 Lite → 2,000 Users • ₹800 • 7 Days\n🚀 XD → 4,000 Users • ₹1,500 • 14 Days\n👑 Pro → 10,000 Users • ₹5,000 • 30 Days\n\n💡 Select the plan according to your requirements."
    )


async def admin_info_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid=int(update.effective_user.id)
    if not is_admin(uid): return
    try:
        chat=await context.bot.get_chat(uid)
        name=f'@{chat.username}' if chat.username else (chat.first_name or 'Unknown')
    except Exception: name='Unknown'
    role='PADMIN' if is_permanent_admin(uid) else 'ADMIN'
    text=(f'👤 <b>ADMIN PROFILE</b>\n\nName: <b>{html.escape(name)}</b>\nTelegram ID: <code>{uid}</code>\nRole: <b>{role}</b>\n\nAll ADMIN accounts share the same operational permissions. PADMIN is the Father Bot owner role and includes reset access.')
    await update.effective_message.reply_text(text,parse_mode='HTML')


async def admin_buy_premium_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(premium_plan_text(), parse_mode="HTML", reply_markup=new_admin_premium_menu())




def _reset_confirmation_markup():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⚠️ YES, DELETE ALL BOT DATA", callback_data="reset_confirm_yes", style="danger")],
        [InlineKeyboardButton("CANCEL", callback_data="reset_confirm_cancel", style="primary")],
    ])


async def _send_reset_confirmation(message):
    await message.reply_text(
        "⚠️ <b>FULL BOT RESET</b>\n\n"
        "This permanently deletes all users, payment records, screenshots/file references, "
        "custom settings, plans, menu buttons, admin accounts, premium keys and local uploaded media.\n\n"
        "Only the bot runtime token and configured owner ID remain so the bot can restart as a clean bot.\n\n"
        "This cannot be undone. Continue?",
        parse_mode="HTML", reply_markup=_reset_confirmation_markup()
    )


def _perform_full_bot_reset():
    db.reset_all_data()
    media_dir = Path(db.DB_NAME).resolve().parent / "builder_media"
    shutil.rmtree(media_dir, ignore_errors=True)
    users_state.clear()
    admin_states.clear()
    payment_wizard_data.clear()
    refresh_admins()


async def reset_bot_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    await _send_reset_confirmation(update.effective_message)


async def reset_confirm_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _answer_callback_quietly(query)
    uid = query.from_user.id
    if not is_admin(uid):
        await query.message.reply_text("⛔ Admin access required.")
        return
    if query.data == "reset_confirm_cancel":
        await query.edit_message_text("Reset cancelled. No bot data was changed.")
        return
    if query.data != "reset_confirm_yes":
        return
    try:
        _perform_full_bot_reset()
    except Exception as exc:
        await query.message.reply_text(f"❌ Reset failed: {html.escape(str(exc)[:250])}", parse_mode="HTML")
        return
    await query.edit_message_text("♻️ <b>FULL BOT RESET COMPLETE</b>\n\nAll stored bot data and uploaded media were erased. Only clean default setup data remains. Runtime bot credentials and environment-configured PADMIN accounts were preserved so the bot can continue running.", parse_mode="HTML")
    if is_permanent_admin(uid):
        await query.message.reply_text("⚙️ Clean bot control panel", reply_markup=padmin_menu())
    else:
        await query.message.reply_text("✅ Reset complete. All database-added ADMIN accounts were cleared. Only environment-configured PADMIN accounts can manage this fresh bot now.")


async def padmin_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _answer_callback_quietly(query)
    uid = query.from_user.id
    if not is_permanent_admin(uid):
        return
    if query.data == 'padmin_reset':
        await _send_reset_confirmation(query.message)


def _payment_fernet():
    key = getattr(config, "PAYMENT_ENCRYPTION_KEY", "")
    if not key:
        raise RuntimeError("PAYMENT_ENCRYPTION_KEY is not configured in the bot runtime.")
    return Fernet(key.encode())

def _payment_gateway_status():
    blob = db.get_payment_gateway_blob()
    if not blob:
        return "Not configured"
    try:
        payload = json.loads(_payment_fernet().decrypt(blob.encode()).decode())
        return f"Configured ({payload.get('environment', 'TEST')})"
    except Exception:
        return "Stored credentials unavailable — check encryption key"

def _payment_gateway_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔐 SETUP PAYTM", callback_data="admin_paytm_setup")],
        [InlineKeyboardButton("📋 CHECK STATUS", callback_data="admin_payment_status"), InlineKeyboardButton("🗑 REMOVE KEYS", callback_data="admin_paytm_remove", style="danger")],
        [InlineKeyboardButton("⬅️ BACK", callback_data="admin_back", style="danger")]
    ])

async def admin_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _answer_callback_quietly(query)
    user_id = query.from_user.id
    data = query.data

    if not is_admin(user_id):
        return

    if data == "admin_reset":
        await _send_reset_confirmation(query.message)
        return
    if data=='admin_setup_webpage':
        await _send_builder_credentials(query.message,reset=False); return
    if data=='admin_setup_resetpass':
        await _send_builder_credentials(query.message,reset=True); return
    if data=='admin_setup_button':
        db.update_setting('setup_complete','1')
        await query.message.reply_text('🔘 Button setup selected. Telegram ADMIN panel is ready; use /admin to reopen it.',reply_markup=admin_setup_full_keyboard()); return
    if data == "admin_database":
        return await view_database(update,context)
    if data == "admin_adddata":
        await query.message.reply_text("Use /adddata 123456 789012 or reply to a .txt file with /adddata")
        return
    if data == "admin_new_admin":
        admin_states[user_id]="WAITING_FOR_NEW_ADMIN"
        await query.message.reply_text("Send new Admin Telegram ID (numeric). Added admins get the same ADMIN permissions.")
        return
    if data == "admin_remove_admin":
        admin_states[user_id]="WAITING_FOR_REMOVE_ADMIN"
        await query.message.reply_text("Send Admin ID to remove. Father PADMIN cannot be removed.")
        return
    if data == "admin_save_logs":
        return await _send_backup_files(query.message.chat_id,context)
    if data == "admin_payment_gateway":
        await query.message.reply_text(
            "💳 <b>PAYMENT GATEWAY SETTINGS</b>\n\n"
            f"Paytm credentials: <b>{html.escape(_payment_gateway_status())}</b>\n\n"
            "This wizard stores credentials encrypted. It does NOT activate automatic payment approval until the official Paytm API flow is configured and verified.",
            parse_mode="HTML", reply_markup=_payment_gateway_keyboard())
        return
    if data == "admin_payment_status":
        await query.message.reply_text(f"Paytm credential status: <b>{html.escape(_payment_gateway_status())}</b>\nAutomatic verification: <b>OFF</b> (provider API not yet connected).", parse_mode="HTML")
        return
    if data == "admin_paytm_setup":
        if not await enforce_admin_access(update, context, "configure payment gateway"):
            return
        if query.message.chat.type != "private":
            await query.message.reply_text("For safety, open the bot in a private chat and run /admin again.")
            return
        if not getattr(config, "PAYMENT_ENCRYPTION_KEY", ""):
            await query.message.reply_text("⛔ Secure credential storage is not configured. Ask the bot operator to set PAYMENT_ENCRYPTION_KEY in the runtime environment before entering merchant credentials.")
            return
        payment_wizard_data[user_id] = {}
        admin_states[user_id] = "WAITING_FOR_PAYTM_MID"
        await query.message.reply_text(
            "🔐 <b>PAYTM SETUP WIZARD</b>\n\n"
            "Only continue in this private chat. Do not share OTPs or passwords. Your next message will be deleted where Telegram permits, and the value will be encrypted before storage. Telegram chat history/backups may still retain copies, so a secure web form is safer.\n\n"
            "Step 1/4: Send your Paytm Merchant ID (MID).", parse_mode="HTML")
        return
    if data == "admin_paytm_remove":
        if not await enforce_admin_access(update, context, "remove payment credentials"):
            return
        db.clear_payment_gateway_blob()
        payment_wizard_data.pop(user_id, None)
        admin_states.pop(user_id, None)
        await query.message.reply_text("🗑 Paytm credentials removed from this bot database. If you suspect exposure, regenerate the Merchant Key in Paytm dashboard too.")
        return

    if data == 'admin_info':
        await admin_info_message(update, context)
        return
    if data in ("admin_log_note", "admin_approval_note"):
        if not await enforce_admin_access(update, context, "set payment announcement notes"):
            return
        admin_states[user_id] = "WAITING_FOR_LOG_NOTE" if data == "admin_log_note" else "WAITING_FOR_APPROVAL_NOTE"
        label = "log-channel" if data == "admin_log_note" else "approved-payment broadcast"
        await query.message.reply_text(f"📝 Send the note for the {label} message.\nType CANCEL to keep the current note.")
        return
    if data == "admin_button_color_help":
        admin_states[user_id] = "WAITING_FOR_PREMIUM_COLOR"
        await query.message.reply_text("🎨 Send premium button colour as: BUTTON_ID COLOR\nExample: 2 G")
        return
    if data == "admin_menu_color_help":
        admin_states[user_id] = "WAITING_FOR_MENU_COLOR"
        await query.message.reply_text("🎨 Send menu button colour as: BUTTON_ID COLOR\nExample: 2 G")
        return
    if data == "admin_remove_menu_help":
        admin_states[user_id] = "WAITING_FOR_REMOVE_MENU"
        await query.message.reply_text("🗑 Send the menu button ID to remove. Example: 4")
        return
    if data == "admin_command_guide":
        await query.message.reply_text(
            "📚 <b>ADMIN COMMAND SHORTCUTS</b>\n\n"
            "/setupi [UPI_ID] — set UPI\n/addlogchnl [CHANNEL] — connect log channel\n"
            "/lnote [TEXT] — set log-channel note\n/anote [TEXT] — set approval broadcast note\n"
            "/button [NAME] [PRICE] [ID] — add plan\n/menu [NAME][ID] — add menu button\n"
            "/buttoncolor [ID] [R/G/B] — premium button colour\n/menucolor [ID] [R/G/B] — menu button colour\n"
            "/demo [LINK] — demo link\n/link [LINK] — contact link\n/remove [ID] — remove menu button\n"
            "/setapprove — set approval media\n/setwelcome — set welcome message\n/setpremium — set premium message\n"
            "/broadcast — send a user broadcast\n/resetbot — permanently clear all bot data (confirmation required)\n/newadmin ID /remadmin ID — manage admins\n/cmds — full command guide", parse_mode="HTML")
        return

    if data == 'admin_change_theme':
        current = db.get_setting("selected_theme") or "1"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton(("✅ " if current == "1" else "") + "THEME 1", callback_data="admin_theme_1", style="primary"),
             InlineKeyboardButton(("✅ " if current == "2" else "") + "THEME 2", callback_data="admin_theme_2", style="success")],
            [InlineKeyboardButton(("✅ " if current == "3" else "") + "THEME 3 🎬", callback_data="admin_theme_3", style="success")],
            [InlineKeyboardButton("⬅️ BACK", callback_data="admin_back", style="danger")]
        ])
        await query.message.reply_text(f"🎨 <b>SELECT BOT THEME</b>\nCurrent theme: <b>{current}</b>", parse_mode="HTML", reply_markup=kb)
        return
    if data in ("admin_theme_1", "admin_theme_2", "admin_theme_3"):
        theme = data.rsplit("_", 1)[1]
        db.update_setting("selected_theme", theme)
        await query.message.reply_text(f"✅ Theme {theme} selected. Theme 3 uses the same direct premium-button layout as Theme 2 and adds the configured welcome videos. Button colours use the same /buttoncolor command.")
        return
    if data == "admin_welcome_videos":
        current_count = len(get_welcome_video_ids())
        admin_states[user_id] = "WAITING_FOR_WELCOME_VIDEOS"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ DONE", callback_data="admin_welcome_videos_done"),
             InlineKeyboardButton("🗑 CLEAR ALL", callback_data="admin_welcome_videos_clear", style="danger")]
        ])
        await query.message.reply_text(
            f"🎬 <b>WELCOME VIDEO MANAGER</b>\n\nSaved: <b>{current_count}/5</b> videos\n\n"
            "Send videos one by one. They will all be delivered together as one album in Theme 3, before the welcome message.\n"
            "Maximum: 5 videos. Press DONE when finished or CLEAR ALL to remove them.",
            parse_mode="HTML", reply_markup=kb
        )
        return
    if data == "admin_welcome_videos_done":
        admin_states.pop(user_id, None)
        await query.message.reply_text(f"✅ Welcome video setup finished. Saved: {len(get_welcome_video_ids())}/5.")
        return
    if data == "admin_welcome_videos_clear":
        db.update_setting("welcome_video_ids", "[]")
        admin_states[user_id] = "WAITING_FOR_WELCOME_VIDEOS"
        await query.message.reply_text("🗑 All welcome videos removed. You can now send up to five new videos.")
        return
    if data == 'admin_restrict_bot':
        enabled = (db.get_setting("restrict_content") == "1")
        new_enabled = not enabled
        db.update_setting("restrict_content", "1" if new_enabled else "0")
        # Apply the updated default immediately for send_* methods. copy_message
        # and media-group sends also receive protect_content explicitly.
        try:
            context.bot.defaults = Defaults(protect_content=new_enabled)
        except Exception:
            pass
        state = "ON" if new_enabled else "OFF"
        await query.message.reply_text(
            f"🛑 Protected Content is now <b>{state}</b>.\n"
            "Forwarding and Telegram's supported save/download actions are restricted on new bot-sent content while ON. "
            "This cannot block screenshots, screen recording, or external capture. Previously sent messages are not changed.", parse_mode="HTML")
        return

    if data == 'admin_buy_premium':
        await admin_buy_premium_message(update, context)
        return

    if data.startswith('admin_buy_'):
        if not await enforce_admin_access(update, context, 'buy a premium plan'):
            return
        plan=data.replace('admin_buy_','',1)
        if plan == 'CUSTOM':
            await query.message.reply_text('🛠️ <b>FOR CUSTOM PREMIUM CONTACT: @HEXAZONxHERE</b>', parse_mode='HTML')
            return
        if plan not in db.PREMIUM_PLANS or plan == 'FREE': return
        amount=int(db.PREMIUM_PLANS[plan]['price'])
        permanent_upi=db.get_setting('permanent_upi_id')
        if not permanent_upi:
            await query.message.reply_text('❌ Permanent Admin default UPI is not configured yet.')
            return
        upi_uri='upi://pay?'+urllib.parse.urlencode({'pa':permanent_upi,'pn':'Permanent Admin','am':f'{amount:.2f}','cu':'INR'})
        try:
            qr_bytes = build_qr_bytes(upi_uri, f'admin_premium_{plan.lower()}.png')
        except Exception as e:
            await query.message.reply_text(f'❌ Could not generate the payment QR right now: {e}')
            return
        plan_label=plan.replace('PREMIUM_','')
        users_state[user_id]={'status':'admin_premium_pending','plan':plan,'price':amount}
        await query.message.delete()
        await context.bot.send_photo(chat_id=user_id, photo=qr_bytes, caption=(
            f'💎 <b>BUY PREMIUM {plan_label}</b>\n\n💰 Amount: <b>₹{amount}</b>\n🏦 UPI: <code>{permanent_upi}</code>\n\n'
            'Scan the QR and then send your payment screenshot here.\nThe payment proof will go directly to the Permanent Admin.'), parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('⬅️ BACK',callback_data='admin_back',style='danger')]]))
        return

    if data == 'admin_back':
        await query.message.delete()
        await context.bot.send_message(user_id,'🛠️ <b>Admin Control Panel</b>',parse_mode='HTML',reply_markup=admin_menu())
        return

    if not await enforce_admin_access(update, context, "use the Admin Panel"):
        return

    if data == 'admin_edit_upi':
        admin_states[user_id] = 'WAITING_FOR_UPI'
        await query.message.reply_text('WRITE DOWN 👇 YOUR UPI\nexample: yourupi@fam\n\nThis UPI stays active only while your access is active.')
        
    elif data == 'admin_broadcast':
        admin_states[user_id] = 'WAITING_FOR_BROADCAST'
        await query.message.reply_text("SEND BROADCAST MASSAGE (TEXT , VIDEO, IMAGES) 👇")
        
    elif data == 'admin_edit_welcome':
        admin_states[user_id] = 'WAITING_FOR_WELCOME'
        await query.message.reply_text("SEND WELCOME MASSAGE 👇\n(You can send text, or a photo with caption. It will be saved exactly as you send it!)")

    elif data == 'admin_edit_premium':
        admin_states[user_id] = 'WAITING_FOR_PREMIUM'
        await query.message.reply_text("SEND PREMIUM MASSAGE 👇\n(You can send text, or a photo like 1000275769.jpg with a caption!)")
        
    elif data == 'admin_manage_button':
        admin_states[user_id] = 'WAITING_FOR_MANAGE_BUTTON'
        await query.message.reply_text("CUSTOMIZE YOUR BOT BUTTON\n\nSEND WHICH BUTTON YOU WANT TO SAVE\nExample: VIP VIP Plan 1 [99] [1]")
        
    elif data == 'admin_edit_menu':
        admin_states[user_id] = 'WAITING_FOR_EDIT_MENU'
        await query.message.reply_text("CUSTOMIZE YOUR BOT BUTTON\n\nSEND WHICH BUTTON YOU WANT TO SAVE\nWith Link Example: `[MY CHANNEL][4][https://t.me/example]`\nWithout Link Example: `[MY CHANNEL][4]`", parse_mode="Markdown")
        
    elif data == 'admin_manage_demo':
        admin_states[user_id] = 'WAITING_FOR_DEMO'
        await query.message.reply_text("WRITE DOWN 👇 LINK\nexample: https.........")
        
    elif data == 'admin_contact_link':
        admin_states[user_id] = 'WAITING_FOR_CONTACT'
        await query.message.reply_text("WRITE DOWN 👇 LINK\nexample: https://t.me/yourusername")
        
    elif data == 'admin_set_approved':
        admin_states[user_id] = 'WAITING_FOR_SET_APPROVED'
        await query.message.reply_text("Send the file/video to set for approved users.")
        
    elif data == 'admin_log_channel':
        admin_states[user_id] = 'WAITING_FOR_LOG_CHANNEL'
        await query.message.reply_text(
            "Send log channel now.\n"
            "Example: https://t.me/mychannel or @mychannel or -1001234567890\n"
            "Private invite links (+...) are not valid send targets."
        )
        
    elif data == 'admin_dashboard':
        total_users = db.get_total_users_count()
        total_payments = db.get_stat("payments")
        total_amount = db.get_stat("total_amount")
        upi = db.get_setting("upi_id")
        
        owner_id = config.PERMANENT_ADMIN
        try:
            owner_chat = await context.bot.get_chat(owner_id) if owner_id else None
            new_admin_name = f"@{owner_chat.username}" if owner_chat and owner_chat.username else (owner_chat.first_name if owner_chat else "Not Set")
        except Exception:
            new_admin_name = "Not Set"
        dash_text = f"""╭━━━━━━━━━━━━━━━━━━━━━━╮

⚡️ <b>𝗔𝗗𝗠𝗜𝗡 𝗖𝗘𝗡𝗧𝗘𝗥</b> ⚡️

╰━━━━━━━━━━━━━━━━━━━━━━╯

🤖 <b>BOT INFORMATION</b>

│ 🟢 Status     : <b>ONLINE</b>

│ 🆔 Bot        : <code>@{context.bot.username}</code>

│ 👑 Owner      : <b>{new_admin_name}</b>

╭─ 📊 <b>STATISTICS</b>

│ 👥 Users      : <b>{total_users}</b>

│ 💳 Payments   : <b>{total_payments}</b>

│ 💰 Revenue    : <b>₹{total_amount}</b>

╰──────────────────────

🏦 <b>PAYMENT GATEWAY</b>

│ 🔗 UPI        : <code>{upi}</code>

│ 🟢 System     : <b>ACTIVE</b>

━━━━━━━━━━━━━━━━━━━━━━

🛡️ <b>SECURE ADMIN PANEL</b>

⚙️ Full System Management

━━━━━━━━━━━━━━━━━━━━━━

⚡ <i>Powered &amp; Developed by @HEXAZONxHERE </i>"""
        await query.message.reply_text(dash_text, parse_mode='HTML')

async def _send_support_to_father(update, context):
    msg=update.effective_message; user=update.effective_user
    if not (config.FATHER_BOT_WEB_URL and config.FATHER_BUILDER_API_SECRET and config.PX9_INSTANCE_ID):
        await msg.reply_text("Support inbox is not connected yet. Please contact the bot owner."); return
    media_type=''; file_id=''
    if msg.photo: media_type='photo'; file_id=msg.photo[-1].file_id
    elif msg.video: media_type='video'; file_id=msg.video.file_id
    elif msg.document: media_type='document'; file_id=msg.document.file_id
    elif msg.audio: media_type='audio'; file_id=msg.audio.file_id
    elif msg.animation: media_type='animation'; file_id=msg.animation.file_id
    elif msg.voice: media_type='voice'; file_id=msg.voice.file_id
    payload={'instance_id':config.PX9_INSTANCE_ID,'user_id':user.id,'username':user.username or '', 'first_name':user.first_name or '', 'last_name':user.last_name or '', 'text':msg.text or msg.caption or '', 'file_id':file_id,'media_type':media_type,'message_id':msg.message_id}
    try:
        response=await asyncio.to_thread(requests.post,config.FATHER_BOT_WEB_URL+'/api/chat/incoming',json=payload,headers={'X-PX9-Builder-Key':config.FATHER_BUILDER_API_SECRET},timeout=15)
        if not response.ok: raise RuntimeError(response.text[:120])
        users_state.pop(user.id,None); await msg.reply_text("✅ Message sent to support. You can continue this conversation here.")
    except Exception:
        await msg.reply_text("⚠️ Could not connect to support right now. Please try again later.")

async def admin_input_receiver(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if users_state.get(user_id, {}).get('step') == 'father_support':
        await _send_support_to_father(update, context); return
    if not is_admin(user_id) or user_id not in admin_states:
        return
    if not await enforce_admin_access(update, context):
        return

    state = admin_states[user_id]
    msg_text = update.message.text or update.message.caption or ""

    if state in ("WAITING_FOR_PREMIUM_COLOR", "WAITING_FOR_MENU_COLOR"):
        match = re.fullmatch(r"\s*\[?\s*(\d+)\s*\]?\s+\[?\s*([RGBrgb])\s*\]?\s*", msg_text)
        if not match:
            await update.message.reply_text("Format: BUTTON_ID COLOR. Example: 2 G")
            return
        btn_id, color = int(match.group(1)), match.group(2).upper()
        is_premium = state == "WAITING_FOR_PREMIUM_COLOR"
        if is_premium and not db.get_button_by_id(btn_id):
            await update.message.reply_text("Premium button not found. Add it first, then retry.")
            return
        if not is_premium and btn_id not in db.get_menu_buttons():
            await update.message.reply_text("Menu button not found. Add it first, then retry.")
            return
        db.update_setting(("btn_color_" if is_premium else "menu_color_") + str(btn_id), color)
        admin_states.pop(user_id, None)
        await update.message.reply_text(f"✅ {'Premium' if is_premium else 'Menu'} button {btn_id} colour updated to {color}.")
        return
    if state == "WAITING_FOR_REMOVE_MENU":
        try:
            btn_id = int(msg_text.strip().strip("[]"))
        except ValueError:
            await update.message.reply_text("Send a numeric menu button ID, e.g. 4.")
            return
        if btn_id not in db.get_menu_buttons():
            await update.message.reply_text("That menu button does not exist.")
            return
        db.delete_menu_button(btn_id)
        admin_states.pop(user_id, None)
        await update.message.reply_text(f"🗑 Menu button {btn_id} removed.")
        return

    if state in ("WAITING_FOR_LOG_NOTE", "WAITING_FOR_APPROVAL_NOTE"):
        value = (msg_text or "").strip()
        if value.lower() == "cancel":
            admin_states.pop(user_id, None)
            await update.message.reply_text("Cancelled. Existing note was not changed.")
            return
        if not value:
            await update.message.reply_text("Please send a non-empty note, or type CANCEL.")
            return
        key = "log_payment_note" if state == "WAITING_FOR_LOG_NOTE" else "approval_broadcast_note"
        db.update_setting(key, value[:500])
        admin_states.pop(user_id, None)
        await update.message.reply_text("✅ Note saved. It will appear in the next approved-payment message.")
        return

    # Payment secrets are accepted only in private chat, never echoed, and the
    # incoming message is deleted immediately on a best-effort basis.
    paytm_steps = {
        "WAITING_FOR_PAYTM_MID": ("mid", "Merchant Key"),
        "WAITING_FOR_PAYTM_KEY": ("merchant_key", "Website Name"),
        "WAITING_FOR_PAYTM_WEBSITE": ("website_name", "Environment (send TEST or PRODUCTION)"),
    }
    if state in paytm_steps:
        if update.effective_chat.type != "private":
            await update.message.reply_text("⛔ Send credentials only in a private chat with this bot.")
            return
        raw_secret = (msg_text or "").strip()
        try:
            await update.message.delete()
        except Exception:
            pass
        if not raw_secret:
            await context.bot.send_message(user_id, "❌ Empty value. Please send the requested value again.")
            return
        field, next_label = paytm_steps[state]
        if field == "mid" and (len(raw_secret) < 4 or len(raw_secret) > 80):
            await context.bot.send_message(user_id, "❌ MID length looks invalid. Please retry.")
            return
        if field == "merchant_key" and len(raw_secret) < 8:
            await context.bot.send_message(user_id, "❌ Merchant Key looks too short. Please retry.")
            return
        payment_wizard_data.setdefault(user_id, {})[field] = raw_secret
        next_state = {"mid":"WAITING_FOR_PAYTM_KEY", "merchant_key":"WAITING_FOR_PAYTM_WEBSITE", "website_name":"WAITING_FOR_PAYTM_ENV"}[field]
        admin_states[user_id] = next_state
        await context.bot.send_message(user_id, f"✅ Received.\nStep {2 if field=='mid' else 3}/4: Send your Paytm {next_label}.")
        return
    if state == "WAITING_FOR_PAYTM_ENV":
        if update.effective_chat.type != "private":
            await update.message.reply_text("⛔ Send credentials only in a private chat with this bot.")
            return
        env_value = (msg_text or "").strip().upper()
        try:
            await update.message.delete()
        except Exception:
            pass
        if env_value not in ("TEST", "PRODUCTION"):
            await context.bot.send_message(user_id, "❌ Send exactly TEST or PRODUCTION.")
            return
        data = payment_wizard_data.get(user_id, {})
        data["environment"] = env_value
        data.setdefault("website_name", "DEFAULT")
        try:
            encrypted = _payment_fernet().encrypt(json.dumps(data).encode()).decode()
            db.set_payment_gateway_blob(encrypted)
            db.update_setting("payment_gateway_provider", "paytm")
            db.update_setting("payment_gateway_environment", env_value)
            payment_wizard_data.pop(user_id, None)
            admin_states.pop(user_id, None)
            await context.bot.send_message(user_id, "✅ Paytm credentials encrypted and saved for this bot.\n\n⚠️ Automatic verification remains OFF until the correct official Paytm product/API endpoints and callback signature verification are configured. Never enable production based only on a successful redirect.")
        except Exception:
            payment_wizard_data.pop(user_id, None)
            admin_states.pop(user_id, None)
            await context.bot.send_message(user_id, "❌ Could not securely store credentials. Nothing was saved. Check PAYMENT_ENCRYPTION_KEY and retry.")
        return

    if state == 'WAITING_FOR_WELCOME_VIDEOS':
        if update.message.video:
            video_ids = get_welcome_video_ids()
            if len(video_ids) >= 5:
                await update.message.reply_text("⚠️ Maximum 5 welcome videos allowed. Press DONE or CLEAR ALL in the manager.")
                return
            video_ids.append(update.message.video.file_id)
            db.update_setting("welcome_video_ids", json.dumps(video_ids))
            await update.message.reply_text(f"✅ Video saved ({len(video_ids)}/5). Send another video or press DONE.")
            return
        if msg_text.strip().upper() == "DONE":
            admin_states.pop(user_id, None)
            await update.message.reply_text(f"✅ Welcome video setup finished. Saved: {len(get_welcome_video_ids())}/5.")
            return
        await update.message.reply_text("❌ Please send a video, or type DONE to finish. Maximum 5 videos.")
        return

    if state == 'WAITING_FOR_PERMANENT_UPI':
        if not is_permanent_admin(user_id): return
        upi=msg_text.strip()
        if not upi or ' ' in upi or '@' not in upi:
            await update.message.reply_text('❌ Invalid UPI. Example: <code>name@upi</code>',parse_mode='HTML'); return
        db.update_setting('permanent_upi_id',upi)
        db.update_setting('upi_id',upi)
        admin_states.pop(user_id,None)
        refresh_admins()
        await update.message.reply_text(f'✅ Permanent Default UPI saved: <code>{upi}</code>\n\nThis UPI will automatically be restored after any New Admin limit/expiry.',parse_mode='HTML')
        return

    if state == 'WAITING_FOR_NEW_ADMIN':
        raw=msg_text.strip()
        if not raw.isdigit():
            await update.message.reply_text("❌ Invalid Admin ID. Send numeric Telegram user ID only."); return
        ok,reason=db.add_new_admin(int(raw)); refresh_admins(); admin_states.pop(user_id,None)
        if ok: await update.message.reply_text(f"✅ ADMIN added: <code>{raw}</code>\nAll ADMIN accounts have equal permissions.",parse_mode='HTML')
        elif reason=='permanent': await update.message.reply_text("❌ Permanent Admin cannot be added as a new admin.")
        else: await update.message.reply_text("⚠️ This Admin ID is already added.")

    elif state == 'WAITING_FOR_REMOVE_ADMIN':
        raw=msg_text.strip()
        if not raw.isdigit():
            await update.message.reply_text("❌ Invalid Admin ID. Send numeric Telegram user ID only."); return
        ok,reason=db.remove_new_admin(int(raw)); refresh_admins(); admin_states.pop(user_id,None)
        if ok: await update.message.reply_text(f"✅ Admin <code>{raw}</code> removed.",parse_mode='HTML')
        elif reason=='permanent': await update.message.reply_text("❌ Permanent Admin cannot be removed.")
        else: await update.message.reply_text("❌ That Admin is not set.")

    elif state == 'WAITING_FOR_CUSTOM_PREMIUM':
        match = re.fullmatch(r'\s*\[\s*(\d+)\s*\]\s*\[\s*(\d+)\s*\]\s*\[\s*(\d+)\s*\]\s*', msg_text)
        if not match:
            await update.message.reply_text("❌ Format Error. Use: [USER][REVENUE][TIME]\nExample: [500][200][7]")
            return
        user_limit, revenue_limit, days = map(int, match.groups())
        if user_limit <= 0 or revenue_limit < 0 or days <= 0:
            await update.message.reply_text("❌ USER and TIME must be greater than 0; REVENUE cannot be negative.")
            return
        try:
            key=db.create_custom_premium_key(user_limit, revenue_limit, days, user_id)
            await update.message.reply_text(
                "🛠️ <b>CUSTOM PREMIUM KEY CREATED</b>\n\n"
                f"👥 User Limit: <b>{user_limit}</b>\n"
                f"💰 Revenue Limit: <b>₹{revenue_limit}</b>\n"
                f"⏳ Duration: <b>{days} days</b>\n\n"
                f"🔑 Key:\n<code>{key}</code>\n\n"
                "⚠️ One-time key. Send this key to the New Admin.\n"
                "FOR REDEEM USE > /premiumkey [KEY] .", parse_mode="HTML"
            )
        except Exception as e:
            await update.message.reply_text(f"❌ Custom key generation failed: {e}")
        admin_states.pop(user_id, None)

    elif state == 'WAITING_FOR_PERMANENT_LOG_CHANNEL':
        if msg_text.strip().upper() == 'RESET':
            db.reset_admin_log_channel(config.PERMANENT_ADMIN)
            await update.message.reply_text("♻️ Permanent log channel reset ho gaya.")
            admin_states.pop(user_id, None)
            return
        normalized = normalize_log_channel(msg_text.strip())
        if not normalized:
            await update.message.reply_text("❌ Invalid channel. Use @channel, https://t.me/channel, or -100... chat ID.")
            return
        db.set_admin_log_channel(config.PERMANENT_ADMIN, normalized)
        await update.message.reply_text(f"✅ Permanent log channel saved: <code>{normalized}</code>", parse_mode="HTML")
        admin_states.pop(user_id, None)

    elif state == 'WAITING_FOR_UPI':
        upi_parts = [part.strip() for part in msg_text.split("|", 1)]
        db.update_setting("upi_id", upi_parts[0])
        if len(upi_parts) > 1:
            db.update_setting("upi_name", upi_parts[1][:80])
        await update.message.reply_text("✅ UPI ID and payer name updated.")
        del admin_states[user_id]

    elif state == 'WAITING_FOR_BROADCAST':
        # Safely fall back if get_live_users isn't updated in db yet
        users = list(dict.fromkeys(db.get_live_users() if hasattr(db, "get_live_users") else db.get_all_users()))
        delay = 21600 # 6 hours default
        
        context.application.create_task(
            start_background_broadcast(
                context=context,
                admin_chat_id=user_id,
                users=users,
                source_chat_id=update.message.chat_id,
                message_id=update.message.message_id,
                delay=delay
            )
        )
        del admin_states[user_id]

    elif state == 'WAITING_FOR_WELCOME':
        msg = update.message
        source_text = msg.text or msg.caption or ''
        entities = msg.entities if msg.text else msg.caption_entities
        source_type, file_id = 'text', ''
        if msg.photo: source_type, file_id = 'photo', msg.photo[-1].file_id
        elif msg.video: source_type, file_id = 'video', msg.video.file_id
        elif msg.animation: source_type, file_id = 'animation', msg.animation.file_id
        db.update_setting('welcome_text', _entities_to_html(source_text, entities)[:3500])
        db.update_setting('welcome_msg_id', msg.message_id)
        db.update_setting('welcome_chat_id', msg.chat_id)
        db.update_setting('welcome_command_mode', 'reply')
        db.update_setting('welcome_command_type', source_type)
        db.update_setting('welcome_command_file_id', file_id)
        db.update_setting('welcome_media_type', 'none')
        db.update_setting('welcome_media_url', '')
        admin_states.pop(user_id, None)
        await msg.reply_text("✅ Welcome message/media saved. This now overrides the previous Web Builder setting.")

    elif state == 'WAITING_FOR_PREMIUM':
        msg = update.message
        source_text = msg.text or msg.caption or ''
        entities = msg.entities if msg.text else msg.caption_entities
        source_type, file_id = 'text', ''
        if msg.photo: source_type, file_id = 'photo', msg.photo[-1].file_id
        elif msg.video: source_type, file_id = 'video', msg.video.file_id
        elif msg.animation: source_type, file_id = 'animation', msg.animation.file_id
        db.update_setting('premium_text', _entities_to_html(source_text, entities)[:3500])
        db.update_setting('premium_command_file_id', file_id)
        db.update_setting('premium_command_type', source_type)
        db.update_setting('premium_msg_id', msg.message_id)
        db.update_setting('premium_chat_id', msg.chat_id)
        db.update_setting('premium_media_type', 'none')
        db.update_setting('premium_media_url', '')
        admin_states.pop(user_id, None)
        await msg.reply_text("✅ Premium message/media saved. This now overrides the previous Web Builder setting.")

    elif state == 'WAITING_FOR_MANAGE_BUTTON':
        match = re.search(r"(.*)\[(\d+)\]\s*\[(\d+)\]", msg_text)
        if match:
            text = match.group(1).strip()
            price = int(match.group(2))
            btn_id = int(match.group(3))
            db.set_button_data(btn_id, text, price)
            await update.message.reply_text(f"✅ Button {btn_id} updated: {text} | ₹{price}")
            del admin_states[user_id]
        else:
            await update.message.reply_text("❌ Format Error. Ex: VIP VIP Plan 1 [99] [1]")

    elif state == 'WAITING_FOR_EDIT_MENU':
        match = re.search(r"\[(.*?)\]\s*\[(\d+)\](?:\s*\[(.*?)\])?", msg_text)
        if match:
            text = match.group(1).strip()
            btn_id = int(match.group(2))
            link = match.group(3).strip() if match.group(3) else ""
            db.update_menu_button(btn_id, text, link)
            await update.message.reply_text(f"✅ Menu Button {btn_id} added successfully!")
            del admin_states[user_id]
        else:
            await update.message.reply_text("❌ Format Error. Ex:\n`[NAME][NUMBER][LINK]`", parse_mode="Markdown")

    elif state == 'WAITING_FOR_DEMO':
        db.update_setting("demo_link", msg_text.strip())
        await update.message.reply_text(f"✅ Demo link updated!")
        del admin_states[user_id]

    elif state == 'WAITING_FOR_CONTACT':
        db.update_setting("contact_link", msg_text.strip())
        await update.message.reply_text(f"✅ Contact link updated!")
        del admin_states[user_id]
        
    elif state == 'WAITING_FOR_LOG_CHANNEL':
        if msg_text.strip().upper() == 'RESET':
            db.reset_admin_log_channel(user_id)
            await update.message.reply_text("♻️ Your New Admin log channel has been reset.")
            admin_states.pop(user_id, None)
            return
        normalized = normalize_log_channel(msg_text.strip())
        if not normalized:
            await update.message.reply_text("❌ Invalid channel. Use https://t.me/channel, @channelusername, or numeric -100... chat ID.")
            return
        db.set_admin_log_channel(user_id, normalized)
        await update.message.reply_text(f"✅ Your log channel saved: {normalized}")
        admin_states.pop(user_id, None)

    elif state == 'WAITING_FOR_SET_APPROVED':
        db.update_setting("approve_msg_id", update.message.message_id)
        db.update_setting("approve_chat_id", update.message.chat_id)
        db.update_setting("approval_media_type", "none")
        db.update_setting("approval_media_url", "")
        db.update_setting("approval_text", "")
        await update.message.reply_text("✅ Approval Media/Message Set! (Auto-deletes in 30s)")
        admin_states.pop(user_id, None)


# ========================================================
# 🛡 CONFIGURATION BACKUP & RESTORE (/save & /fset)
# ========================================================

async def save_config(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
        
    config_lines = []
    upi = db.get_setting("upi_id")
    if upi: config_lines.append(f"/setupi {upi}")
    
    demo = db.get_setting("demo_link")
    if demo: config_lines.append(f"/demo {demo}")
    
    contact = db.get_setting("contact_link")
    if contact: config_lines.append(f"/link {contact}")
    
    for btn_id, (text, link) in db.get_menu_buttons().items():
        if link: config_lines.append(f"/menu [{text}][{btn_id}][{link}]")
        else: config_lines.append(f"/menu [{text}][{btn_id}]")
            
    for btn in db.get_premium_buttons():
        config_lines.append(f"/button {btn[1]} [{btn[2]}] [{btn[0]}]")
        
    file_content = "\n".join(config_lines)
    file = BytesIO(file_content.encode('utf-8'))
    file.name = "bot_settings_backup.txt"
    
    await context.bot.send_document(
        chat_id=update.effective_chat.id,
        document=file,
        caption="✅ **BOT CONFIGURATION BACKUP**\n\nRestart k baad settings restore karne ke liye is file ko reply me tag karke `/fset` use karein.",
        parse_mode="Markdown"
    )

async def fset_config(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
        
    if not update.message.reply_to_message or not update.message.reply_to_message.document:
        await update.message.reply_text("❌ Kripya backup `.txt` file ko reply karke `/fset` use karein.")
        return
        
    doc = update.message.reply_to_message.document
    if doc.mime_type == 'text/plain' or doc.file_name.endswith('.txt'):
        processing_msg = await update.message.reply_text("⏳ Restoring settings from file...")
        try:
            file = await context.bot.get_file(doc.file_id)
            file_bytes = await file.download_as_bytearray()
            content = file_bytes.decode('utf-8')
            
            for line in content.splitlines():
                line = line.strip()
                if not line: continue
                
                if line.startswith("/setupi"):
                    db.update_setting("upi_id", line.replace("/setupi", "").strip())
                elif line.startswith("/demo"):
                    db.update_setting("demo_link", line.replace("/demo", "").strip())
                elif line.startswith("/link"):
                    db.update_setting("contact_link", line.replace("/link", "").strip())
                elif line.startswith("/menu"):
                    match = re.search(r"\[(.*?)\]\s*\[(\d+)\](?:\s*\[(.*?)\])?", line)
                    if match:
                        text = match.group(1).strip()
                        btn_id = int(match.group(2))
                        link = match.group(3).strip() if match.group(3) else ""
                        db.update_menu_button(btn_id, text, link)
                elif line.startswith("/newadmin"):
                    raw_admin = line.replace("/newadmin", "", 1).strip()
                    if raw_admin.isdigit(): db.add_new_admin(int(raw_admin))
                elif line.startswith("/button"):
                    match = re.search(r"/button\s+(.*?)\[(\d+)\]\s*\[(\d+)\]", line)
                    if match:
                        text = match.group(1).strip()
                        price = int(match.group(2))
                        btn_id = int(match.group(3))
                        db.set_button_data(btn_id, text, price)
                        
            await processing_msg.edit_text("✅ All settings have been successfully restored!")
        except Exception as e:
            await processing_msg.edit_text(f"❌ Error restoring settings: {e}")


# ========================================================
# 🛡 RESTRICTED COMMANDS (COLOR SETTINGS & OTHERS)
# ========================================================

def normalize_log_channel(value: str):
    value = value.strip()
    if re.fullmatch(r"-100\d+", value):
        return value
    if value.startswith("@"): 
        return value
    m = re.fullmatch(r"https?://t\.me/([A-Za-z0-9_]{4,})/?", value)
    if m:
        return "@" + m.group(1)
    return None


async def set_menu_color_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not await enforce_admin_access(update, context):
        return
    raw = update.message.text.replace("/menucolor", "", 1).strip()
    match = re.fullmatch(r"\s*\[?\s*(\d+)\s*\]?\s*\[?\s*([RGBrgb])\s*\]?\s*", raw)
    if not match:
        await update.message.reply_text("❌ Format Error!\nUse: /menucolor [button number] [R/G/B]\nExample: /menucolor [5] [R]")
        return
    btn_id, color = int(match.group(1)), match.group(2).upper()
    if btn_id not in db.get_menu_buttons():
        await update.message.reply_text(f"❌ Menu button {btn_id} does not exist. Add it first with /menu [NAME][{btn_id}]")
        return
    db.update_setting(f"menu_color_{btn_id}", color)
    names = {"R": "🔴 RED", "G": "🟢 GREEN", "B": "🔵 BLUE"}
    await update.message.reply_text(f"✅ Main Menu Button {btn_id} color updated to {names[color]}.")


async def set_button_color_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not await enforce_admin_access(update, context):
        return
    raw = update.message.text.replace("/buttoncolor", "", 1).strip()
    match = re.fullmatch(r"\s*\[?\s*(\d+)\s*\]?\s*\[?\s*([RGBrgb])\s*\]?\s*", raw)
    if not match:
        await update.message.reply_text("❌ Format Error!\nUse: /buttoncolor [button number] [R/G/B]")
        return
    btn_id, color = int(match.group(1)), match.group(2).upper()
    if not db.get_button_by_id(btn_id):
        await update.message.reply_text(f"❌ Premium button {btn_id} does not exist. Create it first with /button NAME [PRICE] [{btn_id}]")
        return
    db.update_setting(f"btn_color_{btn_id}", color)
    names = {"R": "🔴 RED", "G": "🟢 GREEN", "B": "🔵 BLUE"}
    await update.message.reply_text(f"✅ Premium Button {btn_id} color updated to {names[color]} (Theme {db.get_setting('selected_theme') or '1'}).")


async def set_payment_note_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id) or not await enforce_admin_access(update, context):
        return
    parts = (update.message.text or "").split(maxsplit=1)
    is_log = parts[0].split("@")[0] == "/lnote"
    if len(parts) < 2 or not parts[1].strip():
        await update.message.reply_text("Usage: " + ("/lnote [text]" if is_log else "/anote [text]"))
        return
    db.update_setting("log_payment_note" if is_log else "approval_broadcast_note", parts[1].strip()[:500])
    await update.message.reply_text("✅ " + ("Log-channel note" if is_log else "Approval-broadcast note") + " updated.")


async def add_log_channel_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not await enforce_admin_access(update, context):
        return
    raw = " ".join(context.args).strip()
    if not raw:
        await update.message.reply_text("Use: /addlogchnl https://t.me/yourchannel")
        return
    normalized = normalize_log_channel(raw)
    if not normalized:
        await update.message.reply_text(
            "❌ Invalid channel. Use a public channel link like https://t.me/mychannel, @mychannel, or numeric -100... chat ID.\n"
            "Private invite links such as https://t.me/+... cannot be used as a send target."
        )
        return
    try:
        chat = await context.bot.get_chat(normalized)
        if chat.type != "channel":
            await update.message.reply_text("❌ The target must be a Telegram channel.")
            return
        db.set_admin_log_channel(update.effective_user.id, normalized)
        await update.message.reply_text(f"✅ Your log channel connected: {chat.title} ({normalized})")
    except Exception as e:
        await update.message.reply_text(
            "❌ I could not access that channel. Add the bot to the channel (preferably as admin) and try again.\n"
            f"Details: {e}"
        )


async def set_welcome(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    reply=update.message.reply_to_message if update.message else None
    if not reply:
        await update.message.reply_text("Reply to a text, photo, video, or animation message with /setwelcome. Formatting and placeholders {username}, {botname}, {user_id} are supported.")
        return
    source_text=reply.text or reply.caption or ''
    entities=reply.entities if reply.text else reply.caption_entities
    source_type='text'; file_id=''
    if reply.photo: source_type='photo'; file_id=reply.photo[-1].file_id
    elif reply.video: source_type='video'; file_id=reply.video.file_id
    elif reply.animation: source_type='animation'; file_id=reply.animation.file_id
    formatted=_entities_to_html(source_text,entities)
    db.update_setting('welcome_text', formatted[:3500])
    db.update_setting('welcome_msg_id', reply.message_id)
    db.update_setting('welcome_chat_id', reply.chat_id)
    db.update_setting('welcome_command_mode', 'reply')
    db.update_setting('welcome_command_type', source_type)
    db.update_setting('welcome_command_file_id', file_id)
    db.update_setting('welcome_media_type', 'none')
    db.update_setting('welcome_media_url', '')
    await update.message.reply_text("✅ Welcome saved! Media, formatting, placeholders, and custom emoji are supported. The latest Web Builder or /setwelcome setting takes priority.")

async def set_premium_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    reply=update.message.reply_to_message if update.message else None
    if not reply:
        await update.message.reply_text("Reply to a text, photo, video, or animation message with /setpremium.")
        return
    source_text=reply.text or reply.caption or ''
    entities=reply.entities if reply.text else reply.caption_entities
    source_type='text'; file_id=''
    if reply.photo: source_type='photo'; file_id=reply.photo[-1].file_id
    elif reply.video: source_type='video'; file_id=reply.video.file_id
    elif reply.animation: source_type='animation'; file_id=reply.animation.file_id
    db.update_setting('premium_text',_entities_to_html(source_text,entities)[:3500])
    db.update_setting('premium_command_file_id',file_id)
    db.update_setting('premium_command_type',source_type)
    db.update_setting('premium_media_type','none')
    db.update_setting('premium_media_url','')
    db.update_setting('premium_msg_id',reply.message_id)
    db.update_setting('premium_chat_id',reply.chat_id)
    await update.message.reply_text("✅ Premium message saved with media, formatting, and custom emoji support. Theme 1 Premium entry uses this content.")


async def new_admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /newadmin TELEGRAM_USER_ID")
        return
    target = int(context.args[0])
    ok, reason = db.add_new_admin(target)
    refresh_admins()
    if ok: await update.message.reply_text(f"✅ Admin {target} added. All admins have equal panel/command permissions.")
    elif reason == 'permanent': await update.message.reply_text("This ID is already the permanent owner.")
    else: await update.message.reply_text("That admin is already registered.")


async def remove_admin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("Usage: /remadmin TELEGRAM_USER_ID")
        return
    target = int(context.args[0])
    ok, reason = db.remove_new_admin(target)
    refresh_admins()
    if ok: await update.message.reply_text(f"🗑 Admin {target} removed.")
    elif reason == 'permanent': await update.message.reply_text("The permanent owner cannot be removed.")
    else: await update.message.reply_text("That admin is not registered.")

async def add_database(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if update.message.reply_to_message and update.message.reply_to_message.document:
        doc = update.message.reply_to_message.document
        if doc.mime_type == 'text/plain' or doc.file_name.endswith('.txt'):
            try:
                file = await context.bot.get_file(doc.file_id)
                content = (await file.download_as_bytearray()).decode('utf-8')
                added = db.add_users_bulk(re.findall(r'\b\d+\b', content))
                await update.message.reply_text(f"✅ Added {added} users!")
            except Exception as exc:
                await update.message.reply_text(f"❌ Could not import that text file: {html.escape(str(exc)[:180])}", parse_mode="HTML")
            return
    if not context.args:
        await update.message.reply_text("Usage: /adddata USER_ID [USER_ID ...] or reply to a .txt file with /adddata")
        return
    added = db.add_users_bulk(context.args)
    await update.message.reply_text(f"✅ Successfully added {added} users!")

def admin_setup_full_keyboard():
    base=admin_menu().inline_keyboard
    extra=son_setup_keyboard().inline_keyboard
    return InlineKeyboardMarkup(list(base)+list(extra))

async def dashboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid=int(update.effective_user.id)
    if not is_admin(uid): return
    intro=("⚙️ <b>BOT SETUP REQUIRED</b>\n\nThis bot has not been configured. Choose Webpage or Button setup below.\n\n<code>/admin</code> — open this menu anytime. / Is menu ko dobara kholne ke liye /admin likho.")
    if db.get_setting('setup_complete')!='1':
        await update.effective_message.reply_text(intro,parse_mode='HTML',reply_markup=son_setup_keyboard()); return
    await update.effective_message.reply_text("⚙️ <b>BOT SETUP REQUIRED / ADMIN MENU</b>\n\nThis bot is configured. Choose Webpage or Button setup below to update settings, or use admin controls. / Bot setup ho chuka hai; settings update ya admin controls choose karo.",parse_mode='HTML',reply_markup=admin_setup_full_keyboard())


async def set_approve_msg(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    if not update.message.reply_to_message:
        await update.message.reply_text("Reply to the approval text/photo/video and send /setapprove.")
        return
    db.update_setting("approve_msg_id", update.message.reply_to_message.message_id)
    db.update_setting("approve_chat_id", update.message.chat_id)
    db.update_setting("approval_media_type", "none")
    db.update_setting("approval_media_url", "")
    db.update_setting("approval_text", "")
    await update.message.reply_text("✅ Approval content updated!")

async def set_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    raw = (update.message.text or "").split(maxsplit=1)
    match = re.fullmatch(r"\s*(.+?)\s*\[(\d+)\]\s*\[(\d+)\]\s*", raw[1] if len(raw) > 1 else "")
    if not match:
        await update.message.reply_text("Usage: /button PLAN NAME [PRICE] [BUTTON_ID]\nExample: /button VIP PLAN [99] [1]")
        return
    name, price, btn_id = match.group(1).strip(), int(match.group(2)), int(match.group(3))
    if not name or price < 0 or btn_id < 1:
        await update.message.reply_text("Plan name and button ID must be valid; price cannot be negative.")
        return
    db.set_button_data(btn_id, name, price)
    await update.message.reply_text(f"✅ Button {btn_id} updated: {name} | ₹{price}")

async def edit_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    raw = (update.message.text or "").split(maxsplit=1)
    match = re.fullmatch(r"\s*\[(.*?)\]\s*\[(\d+)\](?:\s*\[(.*?)\])?\s*", raw[1] if len(raw) > 1 else "")
    if not match:
        await update.message.reply_text("Usage: /menu [BUTTON NAME][ID][OPTIONAL LINK]\nExample: /menu [MY CHANNEL][4][https://t.me/example]")
        return
    text = match.group(1).strip()
    btn_id = int(match.group(2))
    link = match.group(3).strip() if match.group(3) else ""
    if not text or btn_id < 1:
        await update.message.reply_text("Button name and a positive ID are required.")
        return
    db.update_menu_button(btn_id, text, link)
    await update.message.reply_text(f"✅ Menu Button {btn_id} [{text}] updated successfully!")


def _valid_link_for_admin(value: str) -> str:
    value = str(value or '').strip()
    if not value or not value.startswith(('https://', 'http://', 'tg://')):
        raise ValueError("Link must start with https://, http://, or tg://")
    return value[:600]

async def add_link_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    raw = (update.message.text or "").split(maxsplit=1)
    value = raw[1] if len(raw) > 1 else ""
    match = re.fullmatch(r"\s*\[(.*?)\]\s*\[(\d+)\]\s*", value)
    if match:
        link, btn_id = match.group(1).strip(), int(match.group(2))
    else:
        parts = value.split()
        if len(parts) == 2 and parts[1].isdigit(): link, btn_id = parts[0], int(parts[1])
        elif len(parts) == 2 and parts[0].isdigit(): btn_id, link = int(parts[0]), parts[1]
        else:
            await update.message.reply_text("Usage: /addlink [LINK] [BUTTON_ID]")
            return
    if btn_id not in db.get_menu_buttons():
        await update.message.reply_text(f"Menu button {btn_id} does not exist. Create it with /menu first.")
        return
    try:
        db.set_menu_button_link(btn_id, _valid_link_for_admin(link))
        await update.message.reply_text(f"✅ Link saved for menu button {btn_id}.")
    except ValueError as exc:
        await update.message.reply_text(str(exc))

async def remove_menu_button_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    if not context.args:
        await update.message.reply_text("Usage: /remove BUTTON_ID")
        return
    try:
        button_id = int(context.args[0])
        if button_id not in db.get_menu_buttons():
            await update.message.reply_text(f"Menu button {button_id} does not exist.")
            return
        db.delete_menu_button(button_id)
        await update.message.reply_text(f"✅ Button {button_id} removed successfully!")
    except ValueError:
        await update.message.reply_text("Usage: /remove BUTTON_ID")

async def setupi(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    if not context.args:
        await update.message.reply_text("Usage: /setupi your_upi@ybl | UPI Name")
        return
    raw_upi = " ".join(context.args).strip()
    upi_parts = [part.strip() for part in raw_upi.split("|", 1)]
    new_upi = upi_parts[0]
    db.update_setting("upi_id", new_upi)
    if len(upi_parts) > 1:
        db.update_setting("upi_name", upi_parts[1][:80])
    if is_permanent_admin(update.effective_user.id):
        db.update_setting("permanent_upi_id", new_upi)
    await update.message.reply_text(f"✅ UPI ID successfully updated!")

async def simple_links(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return
    cmd = update.message.text.split()[0].lower()
    link = " ".join(context.args)
    if cmd == "/demo": db.update_setting("demo_link", link)
    elif cmd == "/link": db.update_setting("contact_link", link)
    await update.message.reply_text("✅ Link updated!")


# ========================================================
# 📢 TIMED BROADCAST COMMANDS
# ========================================================

async def broadcast_or_sms(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id): return
    if not await enforce_admin_access(update, context): return

    cmd = update.message.text.split()[0].lower()
    delay = 21600 # Default 6 hours
    cleaned_args = []

    for arg in context.args:
        if re.match(r'^\[\d+\]$', arg):
            delay = int(arg.strip("[]"))
        else:
            cleaned_args.append(arg)

    if cmd == "/sms":
        if not update.message.reply_to_message or not cleaned_args:
            await update.message.reply_text("❌ Reply to a message and use:\n`/sms 123456789 [60]`", parse_mode="Markdown")
            return

        target_user = int(cleaned_args[0])
        try:
            sent = await context.bot.copy_message(
                chat_id=target_user,
                from_chat_id=update.message.chat_id,
                message_id=update.message.reply_to_message.message_id,
                protect_content=content_protection_enabled()
            )
            context.application.create_task(delete_message_after(context, target_user, sent.message_id, delay))
            await update.message.reply_text(f"✅ SMS sent successfully!\n🗑 Auto-delete: {delay}s")
        except Exception as e:
            await update.message.reply_text(f"❌ Failed to send:\n{e}")
        return

    if cmd not in ["/broadcast", "/sendall"]: return

    users = list(dict.fromkeys(db.get_live_users() if hasattr(db, "get_live_users") else db.get_all_users()))
    if not users:
        await update.message.reply_text("❌ No live users found.")
        return

    if cleaned_args and os.path.exists(cleaned_args[0]):
        file_path = cleaned_args[0]
        file_bytes = await asyncio.to_thread(lambda: open(file_path, "rb").read())
        
        context.application.create_task(
            start_background_file_broadcast(
                context=context, admin_chat_id=update.effective_chat.id,
                users=users, file_path=file_path, file_bytes=file_bytes, delay=delay
            )
        )
        await update.message.reply_text(
            "🚀 <b>File Broadcast Started!</b>\n\n"
            f"👥 Live Users: <b>{len(users)}</b>\n"
            "⚡ Bot will remain responsive.", parse_mode="HTML"
        )
        return

    if not update.message.reply_to_message:
        await update.message.reply_text("❌ Reply to a message and use:\n`/broadcast [60]`", parse_mode="Markdown")
        return

    msg_id = update.message.reply_to_message.message_id
    context.application.create_task(
        start_background_broadcast(
            context=context, admin_chat_id=update.effective_chat.id,
            users=users, source_chat_id=update.message.chat_id,
            message_id=msg_id, delay=delay
        )
    )

    await update.message.reply_text(
        "🚀 <b>Broadcast Started!</b>\n\n"
        f"👥 Live Users: <b>{len(users)}</b>\n"
        "⚡ Running in background.\n"
        "🤖 Bot remains responsive.", parse_mode="HTML"
    )

# ========================================================
# 🗃️ DATABASE / LIVE USERS FILE
# ========================================================

async def view_database(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        await update.effective_message.reply_text("⛔ ADMIN ONLY.")
        return

    # Fallback applied incase get_live_users() doesn't exist in your db file yet
    raw_users = list(dict.fromkeys(db.get_live_users() if hasattr(db, "get_live_users") else db.get_all_users()))
    users = [str(u) for u in raw_users]

    total_live = len(users)
    file_content = "\n".join(users)
    file = BytesIO(file_content.encode("utf-8"))
    file.name = "database_live_users.txt"
    caption = (
        f"📊 <b>LIVE USERS:</b> {total_live}\n\n"
        "💀 Dead/Blocked users are excluded.\n"
        "👨‍💻 DEV: @HEXAZONxHERE"
    )

    await context.bot.send_document(
        chat_id=update.effective_chat.id,
        document=file, caption=caption, parse_mode="HTML"
    )

# ========================================================
# 💳 PAYMENT & BUTTON HANDLING
# ========================================================

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await _answer_callback_quietly(query)
    data = query.data
    user_id = query.from_user.id

    if data == "premium":
        settings = db.get_settings([
            'premium_msg_id', 'premium_text', 'premium_command_file_id',
            'premium_command_type', 'premium_media_type', 'premium_media_url',
            'premium_chat_id', 'restrict_content'
        ])
        p_msg_id = settings.get("premium_msg_id")
        custom_text=settings.get('premium_text') or ''
        command_file_id=settings.get('premium_command_file_id') or ''
        command_type=(settings.get('premium_command_type') or 'text').lower()
        custom_type=(settings.get('premium_media_type') or 'none').lower()
        custom_url=settings.get('premium_media_url') or ''
        p_chat_id = settings.get("premium_chat_id")
        protect = settings.get('restrict_content') == '1'
        async def _delete_previous_premium_menu():
            try:
                await query.message.delete()
            except Exception:
                pass
        context.application.create_task(_delete_previous_premium_menu())

        if custom_text or command_file_id or (custom_url and custom_type in ('photo','video')):
            custom_text=custom_text.replace('{username}',html.escape(query.from_user.first_name or query.from_user.username or 'User') if _welcome_parse_mode(custom_text)=='HTML' else (query.from_user.first_name or query.from_user.username or 'User')).replace('{botname}',html.escape(context.bot.username or 'Bot') if _welcome_parse_mode(custom_text)=='HTML' else (context.bot.username or 'Bot'))
            try:
                if command_file_id and command_type=='photo': await context.bot.send_photo(user_id,command_file_id,caption=custom_text[:1024] or None,reply_markup=premium_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(custom_text))
                elif command_file_id and command_type=='video': await context.bot.send_video(user_id,command_file_id,caption=custom_text[:1024] or None,reply_markup=premium_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(custom_text))
                elif command_file_id and command_type=='animation': await context.bot.send_animation(user_id,command_file_id,caption=custom_text[:1024] or None,reply_markup=premium_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(custom_text))
                elif custom_url and custom_type=='photo': await send_local_media(context.bot,user_id,custom_url,'photo',custom_text[:1024] or None,premium_menu(),protect,_welcome_parse_mode(custom_text))
                elif custom_url and custom_type=='video': await send_local_media(context.bot,user_id,custom_url,'video',custom_text[:1024] or None,premium_menu(),protect,_welcome_parse_mode(custom_text))
                else: await context.bot.send_message(user_id,custom_text,reply_markup=premium_menu(),protect_content=protect,parse_mode=_welcome_parse_mode(custom_text))
                if len(custom_text)>1024 and (custom_url or command_file_id): await context.bot.send_message(user_id,custom_text[1024:],protect_content=protect)
                return
            except Exception: pass
        if p_msg_id and p_chat_id:
            try:
                await context.bot.copy_message(
                    chat_id=user_id, from_chat_id=int(p_chat_id),
                    message_id=int(p_msg_id), reply_markup=premium_menu(),
                    protect_content=protect
                )
            except Exception:
                await context.bot.send_message(chat_id=user_id, text="✨ Select a Premium Plan:", reply_markup=premium_menu(), protect_content=protect)
        else:
            await context.bot.send_message(chat_id=user_id, text="✨ Select a Premium Plan:", reply_markup=premium_menu(), protect_content=protect)

    elif data.startswith("custom_btn_"):
        try:
            button_id = int(data.rsplit("_", 1)[-1])
            configured = db.get_menu_buttons().get(button_id)
        except (TypeError, ValueError):
            configured = None
        if not configured:
            await query.message.reply_text("This menu button is no longer configured.")
        elif 'CONTACT' in str(configured[0]).upper():
            users_state[user_id]={'step':'father_support'}
            await query.message.reply_text("📩 Send your message to support. Text, photo, video, or document is supported.")
        elif configured[1]:
            await query.message.reply_text(f"Open: {configured[1]}")
        else:
            await query.message.reply_text("This menu button has no link configured yet. Ask the bot admin to set its link.")

    elif data.startswith("plan_"):
        btn_id = int(data.split("_")[1])
        checkout = db.get_plan_checkout_data(btn_id)
        if not checkout:
            await query.message.reply_text("This Premium plan is no longer available. Please reopen the menu.")
            return

        plan_name, plan_price, upi, upi_name = checkout
        amount = int(plan_price)
        if not upi or upi == "your_upi@ybl":
            await query.message.reply_text("❌ UPI ID is not configured. Ask admin to use /setupi first.")
            return
        # Amount is embedded directly in the UPI URI, so the payer does not need to type it manually.
        upi_name = (upi_name or "").strip() or f"BUTTONX{btn_id}"
        upi_uri = "upi://pay?" + urllib.parse.urlencode({
            "pa": upi,
            "pn": f"BUTTONX{btn_id}",
            "am": f"{amount:.2f}",
            "cu": "INR",
        })
        try:
            # QR/Pillow work (or the optional HTTP fallback) must not block Telegram's event loop.
            qr_bytes = await asyncio.to_thread(build_qr_bytes, upi_uri, f"payment_qr_{btn_id}.png")
        except Exception as e:
            await query.message.reply_text(f"❌ Could not generate the payment QR right now: {e}")
            return

        # Keep the existing visible order reference in the QR caption.
        # It is a display reference only; payment approval still uses the screenshot flow.
        order_no = f"PRODUCTNO{os.urandom(4).hex().upper()}"
        payment_text = (
            f"🛍️ PLAN : ✨ {html.escape(str(plan_name))}\n\n"
            f"💰 Price: ₹{amount}\n\n"
            f"❇️ UPI : <code>{html.escape(str(upi))}</code>\n\n"
            f"ORDER NO : <code>{order_no}</code>\n"
            "Scan this QR to pay. The amount is already included in the QR."
        )
        kb = payment_menu(btn_id)
        # Delete the previous menu in the background; do not make the user wait for
        # a second Telegram API round-trip before the QR is delivered.
        async def _delete_previous_menu():
            try:
                await query.message.delete()
            except Exception:
                pass
        context.application.create_task(_delete_previous_menu())
        # QR is intentionally unprotected so users can save or forward it.
        qr_message = await context.bot.send_photo(
            chat_id=user_id, photo=qr_bytes, caption=payment_text,
            parse_mode="HTML", reply_markup=kb, protect_content=False
        )
        context.application.create_task(delete_message_after(context, user_id, qr_message.message_id, 180))
        users_state[user_id] = {"status": "pending", "button_id": btn_id, "price": amount, "plan_name": plan_name}

    elif data == "back_main":
        try: await query.message.delete()
        except: pass
        await start(update, context)

    elif data.startswith("verify_"):
        await query.message.reply_text("📸 Please send your payment screenshot now.")

async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    state = users_state.get(user_id, {})
    if state.get('status') == 'admin_premium_pending':
        plan=state.get('plan')
        price=int(state.get('price',0))
        if plan not in ('PREMIUM_LITE','PREMIUM_XD','PREMIUM_PRO') or price <= 0:
            users_state.pop(user_id,None); await update.message.reply_text('❌ Payment session expired. Please select the plan again.'); return
        file_id=update.message.photo[-1].file_id
        # Reuse payment_records; button_id 1..3 maps directly to premium plan.
        bid={'PREMIUM_LITE':1,'PREMIUM_XD':2,'PREMIUM_PRO':3}[plan]
        payment_id=db.create_payment(user_id,bid,price,file_id,payment_type="admin_premium")
        caption=(
            '💎 <b>NEW ADMIN PREMIUM PAYMENT</b>\n'
            f'🆔 Payment ID: <code>#{payment_id}</code>\n'
            f'👤 Admin ID: <code>{user_id}</code>\n'
            f'📦 Plan: <b>{plan.replace("PREMIUM_","")}</b>\n'
            f'💰 Price: <b>₹{price}</b>\n\n'
            'Approve karne par isi plan ka one-time Premium Key automatically generate hoga.')
        kb=InlineKeyboardMarkup([[InlineKeyboardButton('✅ APPROVE',callback_data=f'app_{payment_id}',style='success'),InlineKeyboardButton('❌ REJECT',callback_data=f'rej_{payment_id}',style='danger')]])
        try:
            await context.bot.send_photo(chat_id=config.PERMANENT_ADMIN,photo=file_id,caption=caption,parse_mode='HTML',reply_markup=kb)
            users_state[user_id]['status']='sent_admin_premium'
            await update.message.reply_text('✅ Payment proof Permanent Admin ko bhej diya gaya. Approval ke baad plan-specific key automatically milegi.')
        except Exception:
            await update.message.reply_text('❌ Payment proof Permanent Admin tak nahi pahunch saka. Please try again later.')
        return
    if state.get("status") != "pending":
        return
    if state.get("rejects", 0) >= config.MAX_REJECT:
        await update.message.reply_text("🚫 You are blocked for spamming.")
        return

    button_id = int(state.get("button_id", 0))
    price = int(state.get("price", 0))
    plan_name = state.get("plan_name", "Premium Plan")
    if not button_id or price <= 0:
        await update.message.reply_text("❌ Payment session expired. Please select the plan again.")
        users_state[user_id] = {"status": "idle", "rejects": state.get("rejects", 0)}
        return

    file_id = update.message.photo[-1].file_id
    payment_id = db.create_payment(user_id, button_id, price, file_id)
    username = f"@{update.effective_user.username}" if update.effective_user.username else "Not set"
    caption = (
        "💳 <b>NEW PAYMENT SCREENSHOT</b>\n"
        f"🆔 Payment ID: <code>#{payment_id}</code>\n"
        f"👤 User ID: <code>{user_id}</code>\n"
        f"👤 Username: {username}\n"
        f"📦 Plan: <b>{plan_name}</b>\n"
        f"💰 Price: <b>₹{price}</b>"
    )
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ APPROVE", callback_data=f"app_{payment_id}", style="success"),
        InlineKeyboardButton("❌ REJECT", callback_data=f"rej_{payment_id}", style="danger")
    ]])

    sent_admins = set()
    for admin_id in config.ADMINS:
        try:
            await context.bot.send_photo(chat_id=admin_id, photo=file_id, caption=caption, parse_mode="HTML", reply_markup=kb)
            sent_admins.add(admin_id)
        except Exception:
            pass

    users_state[user_id]["status"] = "sent"
    if not sent_admins:
        await update.message.reply_text("❌ Could not forward the screenshot to an admin. Please try again later.")
        return
    await update.message.reply_text("✅ Screenshot sent to Admin for verification! Please wait.")



async def redeem_premium_key_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Redeem a one-time key. This is intentionally available before admin activation."""
    if is_permanent_admin(update.effective_user.id):
        await update.message.reply_text("ℹ️ Permanent Admin is unrestricted and does not need Premium.")
        return
    raw = " ".join(context.args).strip()
    if not raw:
        await update.message.reply_text(
            "🔑 <b>Premium Key Required</b>\n\nUse:\n<code>/premiumkey YOUR-KEY</code>",
            parse_mode="HTML"
        )
        return
    ok, reason, plan = db.redeem_premium_key(update.effective_user.id, raw)
    if ok:
        refresh_admins()
        # First New Admin is the OWNER and may have a private UPI. Restore it after reactivation.
        rows=db.get_new_admins()
        if rows and int(rows[0][0]) == int(update.effective_user.id):
            owner_upi=db.get_admin_upi(update.effective_user.id)
            if owner_upi:
                db.update_setting('upi_id',owner_upi)
        if plan == 'CUSTOM':
            # Custom limits are stored on the premium key itself. Do not fall
            # back to the standard plan table (which would incorrectly show
            # Unlimited/Lifetime for a custom key). The key remains stored
            # after redemption, so its exact limits can be read safely here.
            custom = db.get_custom_premium_details(raw)
            if not custom:
                await update.message.reply_text(
                    "⚠️ Premium activated, but custom plan details could not be loaded. Please contact the Owner.",
                    parse_mode="HTML"
                )
                return
            user_limit, revenue_limit, days = custom
            user_text = str(user_limit)
            revenue_text = f"₹{revenue_limit}"
            duration_text = f"{days} day" if int(days) == 1 else f"{days} days"
        else:
            p=db.PREMIUM_PLANS[plan]
            user_text = 'Unlimited' if p['user_limit'] is None else str(p['user_limit'])
            revenue_text = 'Unlimited' if p['revenue_limit'] is None else f"₹{p['revenue_limit']}"
            duration_text = 'Lifetime' if p['days'] is None else (f"{p['days']} day" if int(p['days']) == 1 else f"{p['days']} days")

        await update.message.reply_text(
            "🎉 <b>PREMIUM ACTIVATED</b>\n\n"
            f"📦 Plan: <b>{plan.replace('PREMIUM_','')}</b>\n"
            f"👥 User Limit: <b>{user_text}</b>\n"
            f"💰 Revenue Limit: <b>{revenue_text}</b>\n"
            f"⏳ Duration: <b>{duration_text}</b>\n\n"
            "🔰 Premium access successfully activate ho gaya.",
            parse_mode="HTML"
        )
    elif reason == "USED":
        await update.message.reply_text("❌ This premium key has already been used.")
    elif reason == "PERMANENT":
        await update.message.reply_text("ℹ️ Permanent Admin ko Premium ki zarurat nahi hai.")
    else:
        await update.message.reply_text("❌ Invalid premium key. Please check the key and try again.")

def _payment_plan_name(button_id, payment_type="user"):
    if payment_type == "admin_premium":
        return {1: "PREMIUM LITE", 2: "PREMIUM XD", 3: "PREMIUM PRO"}.get(int(button_id), "ADMIN PREMIUM")
    try:
        for bid, label, _price in db.get_premium_buttons():
            if int(bid) == int(button_id):
                return str(label)
    except Exception:
        pass
    return "Premium Plan"


async def _approved_payment_details(context, payment_id, user_id, button_id, amount, payment_type):
    buyer_name = "Unknown Buyer"
    try:
        buyer = await context.bot.get_chat(int(user_id))
        buyer_name = " ".join(x for x in [buyer.first_name, buyer.last_name] if x).strip() or "Unknown Buyer"
    except Exception:
        pass
    bot_name = "Bot"
    try:
        me = await context.bot.get_me()
        bot_name = me.first_name or (f"@{me.username}" if me.username else "Bot")
    except Exception:
        pass
    payment_row = db.get_payment(payment_id)
    date_value = "Unknown"
    if payment_row:
        date_value = payment_row[8] or payment_row[7] or "Unknown"
    masked_id = f"{str(int(user_id))[:5]}*****"
    plan_name = _payment_plan_name(button_id, payment_type)
    return {
        "buyer_name": buyer_name, "bot_name": bot_name, "masked_id": masked_id,
        "plan_name": plan_name, "details": f"{plan_name} + ₹{int(amount)} - YE PLAN BUY KIYA",
        "amount": int(amount), "date": str(date_value), "order": f"#{int(payment_id)}",
    }


def _approved_payment_text(title, details, note):
    note = (note or "Not set").strip()
    return (
        "╭━━━━━━━━━━━━━━━━━━━━━━╮\n"
        f"   🔰 <b>{title}</b>\n"
        "╰━━━━━━━━━━━━━━━━━━━━━━╯\n"
        f"🛍 <b>PLAN:</b> {html.escape(details['plan_name'])}\n"
        f"💲 <b>AMOUNT:</b> ₹{details['amount']}\n"
        f"📝 <b>Details:</b> {html.escape(details['details'])}\n"
        f"👤 <b>Buyer:</b> {html.escape(details['buyer_name'])}\n"
        f"🙍 <b>USER ID:</b> <code>{html.escape(details['masked_id'])}</code>\n"
        f"🆔 <b>Order:</b> <code>{html.escape(details['order'])}</code>\n"
        f"🗓️ <b>Date:</b> {html.escape(details['date'])}\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡ Delivered instantly by <b>{html.escape(details['bot_name'])}</b> Store!\n"
        f"<b>NOTE:</b> {html.escape(note)}"
    )


async def _send_approved_payment_log(context, payment_id, user_id, button_id, amount, screenshot_id, payment_type):
    """Send the formatted verified-payment log to every configured channel."""
    try:
        channels = db.get_all_admin_log_channels()
    except Exception:
        channels = []
    if not channels:
        fallback = db.get_admin_log_channel(config.PERMANENT_ADMIN)
        channels = [fallback] if fallback else []
    if not channels:
        return 0
    details = await _approved_payment_details(context, payment_id, user_id, button_id, amount, payment_type)
    caption = _approved_payment_text("PAYMENT VERIFIED ✅", details, db.get_setting("log_payment_note"))
    sent = 0
    for channel in dict.fromkeys(channels):
        try:
            if screenshot_id:
                await context.bot.send_photo(chat_id=channel, photo=screenshot_id, caption=caption,
                    parse_mode="HTML", protect_content=content_protection_enabled())
            else:
                await context.bot.send_message(chat_id=channel, text=caption, parse_mode="HTML",
                    protect_content=content_protection_enabled())
            sent += 1
        except Exception:
            continue
    return sent


async def _broadcast_approved_payment(context, payment_id, user_id, button_id, amount, screenshot_id, payment_type):
    """Parallel announcement to all live users, using the same /start keyboard."""
    try:
        recipients = db.get_live_users()
    except Exception:
        recipients = db.get_all_users()
    if not recipients:
        return 0, 0
    details = await _approved_payment_details(context, payment_id, user_id, button_id, amount, payment_type)
    caption = _approved_payment_text("NEW PLAN BUY ✅", details, db.get_setting("approval_broadcast_note"))
    custom_text=db.get_setting('approval_text') or ''
    if custom_text: caption=custom_text.replace('{username}',str(user_id)).replace('{botname}',context.bot.username or 'Bot')
    approval_type=(db.get_setting('approval_media_type') or 'none').lower(); approval_url=db.get_setting('approval_media_url') or ''
    keyboard = main_menu()
    async def deliver(uid):
        try:
            if approval_url and approval_type in ('photo','video'):
                if approval_type=='photo': await send_local_media(context.bot,int(uid),approval_url,'photo',caption[:1024],keyboard,content_protection_enabled(),'HTML')
                else: await send_local_media(context.bot,int(uid),approval_url,'video',caption[:1024],keyboard,content_protection_enabled(),'HTML')
            elif screenshot_id:
                await context.bot.send_photo(chat_id=int(uid), photo=screenshot_id, caption=caption,
                    parse_mode="HTML", reply_markup=keyboard, protect_content=content_protection_enabled())
            else:
                await context.bot.send_message(chat_id=int(uid), text=caption, parse_mode="HTML",
                    reply_markup=keyboard, protect_content=content_protection_enabled())
            return True
        except Forbidden:
            try:
                db.mark_user_dead(int(uid))
            except Exception:
                pass
            return False
        except RetryAfter as exc:
            await asyncio.sleep(float(getattr(exc, "retry_after", 1)) + 0.2)
            return False
        except Exception:
            return False

    sent = failed = 0
    # Concurrent batches remove per-user network wait while respecting Telegram's broadcast limits.
    for offset in range(0, len(recipients), 20):
        results = await asyncio.gather(*(deliver(uid) for uid in recipients[offset:offset + 20]), return_exceptions=True)
        for result in results:
            if result is True: sent += 1
            else: failed += 1
        if offset + 20 < len(recipients):
            await asyncio.sleep(0.7)
    return sent, failed


async def _run_approved_payment_announcements(context, payment_id, user_id, button_id, amount, screenshot_id, payment_type):
    """Background job: never delay the admin's approval acknowledgement."""
    log_task = asyncio.create_task(_send_approved_payment_log(
        context, payment_id, user_id, button_id, amount, screenshot_id, payment_type))
    broadcast_task = asyncio.create_task(_broadcast_approved_payment(
        context, payment_id, user_id, button_id, amount, screenshot_id, payment_type))
    results = await asyncio.gather(log_task, broadcast_task, return_exceptions=True)
    try:
        sent, failed = results[1] if not isinstance(results[1], Exception) else (0, 0)
        admin_id = context.application.bot_data.pop(f"approval_admin_{payment_id}", None)
        if admin_id:
            await context.bot.send_message(chat_id=admin_id,
                text=f"📢 Payment announcement finished. Delivered: {sent}; failed: {failed}.")
    except Exception:
        pass


async def admin_action(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if not await enforce_admin_access(update, context, "approve/reject payments"):
        return
    query = update.callback_query
    context.application.create_task(_answer_callback_quietly(query))
    data = query.data
    try:
        payment_id = int(data.split("_")[1])
    except (ValueError, IndexError):
        return

    payment_row = db.get_payment(payment_id)
    payment_type = payment_row[9] if payment_row and len(payment_row) > 9 else "user"

    if data.startswith("app_"):
        payment, changed = db.approve_payment(payment_id, update.effective_user.id)
        if not payment:
            await query.message.reply_text("❌ Payment record not found.")
            return
        if not changed:
            await query.message.reply_text(" payment Approved✅ .")
            return

        user_id, button_id, amount, _ = payment
        # New Admin premium purchase: approval creates the exact plan key and sends it to the buyer.
        plan_by_button={1:'PREMIUM_LITE',2:'PREMIUM_XD',3:'PREMIUM_PRO'}
        purchase_plan=plan_by_button.get(int(button_id)) if payment_type == 'admin_premium' else None
        if purchase_plan and int(amount) == int(db.PREMIUM_PLANS[purchase_plan]['price']):
            try:
                key=db.create_premium_key(purchase_plan, int(update.effective_user.id))
                pplan=db.PREMIUM_PLANS[purchase_plan]
                await context.bot.send_message(user_id,
                    '🔐 <b>PREMIUM KEY CREATED</b>\n\n'
                    f'📦 Plan: <b>{purchase_plan.replace("PREMIUM_","")}</b>\n'
                    f'💰 Price reference: <b>₹{pplan["price"]}</b>\n'
                    f'🔑 Key:\n<code>{key}</code>\n\n'
                    '⚠️ One-time key. Send this key to Admin.\n\n'
                    'FOR ACCESS PREMIUM REDEEM THIS KEY\n'
                    'FOR REDEEM: <code>/premiumkey YOUR-KEY</code>', parse_mode='HTML')
                users_state[user_id]={'status':'idle','rejects':0}
                await query.message.edit_reply_markup(reply_markup=None)
                await query.message.reply_text(f'✅ Premium {purchase_plan.replace("PREMIUM_","")} payment approved. Plan-specific key sent to Admin <code>{user_id}</code>.',parse_mode='HTML')
                # Do not send the generic approval message below for this purchase.
                app_msg_id = None
                app_chat_id = None
            except Exception as e:
                # Approval is already committed. Continue to logging and announcement
                # even if premium-key delivery needs a separate admin retry.
                await query.message.reply_text(
                    f'⚠️ Payment approved, but key generation failed: {str(e)[:250]}'
                )

        app_msg_id = db.get_setting("approve_msg_id") if payment_type != 'admin_premium' else None
        app_chat_id = db.get_setting("approve_chat_id") if payment_type != 'admin_premium' else None
        web_approve_type=(db.get_setting('approval_media_type') or 'none').lower()
        web_approve_url=db.get_setting('approval_media_url') or ''
        web_approve_text=db.get_setting('approval_text') or ''
        web_approve_text=web_approve_text.replace('{username}',str(user_id)).replace('{botname}',context.bot.username or 'Bot')
        approval_ok = False
        try:
            if payment_type == 'admin_premium':
                approval_ok = True
            elif web_approve_url and web_approve_type in ('photo','video'):
                if web_approve_type=='photo': sent_msg=await send_local_media(context.bot,user_id,web_approve_url,'photo',web_approve_text[:1024] or None,protect=content_protection_enabled())
                else: sent_msg=await send_local_media(context.bot,user_id,web_approve_url,'video',web_approve_text[:1024] or None,protect=content_protection_enabled())
                approval_ok=True
                context.application.create_task(delete_message_after(context,user_id,sent_msg.message_id,6*60*60))
                if len(web_approve_text)>1024: await context.bot.send_message(user_id,web_approve_text[1024:],protect_content=content_protection_enabled())
                await context.bot.send_message(user_id,f"💰 Price: ₹{amount}\n🆔 Payment ID: #{payment_id}")
            elif web_approve_text:
                sent_msg=await context.bot.send_message(user_id,web_approve_text,protect_content=content_protection_enabled())
                approval_ok=True
                context.application.create_task(delete_message_after(context,user_id,sent_msg.message_id,6*60*60))
                await context.bot.send_message(user_id,f"💰 Price: ₹{amount}\n🆔 Payment ID: #{payment_id}")
            elif app_msg_id and app_chat_id:
                sent_msg = await context.bot.copy_message(
                    chat_id=user_id, from_chat_id=int(app_chat_id), message_id=int(app_msg_id),
                    protect_content=content_protection_enabled()
                )
                approval_ok = True
                # Approved content now remains available for six hours, then is
                # removed automatically (Telegram permits deleting bot messages).
                context.application.create_task(
                    delete_message_after(context, user_id, sent_msg.message_id, 6 * 60 * 60)
                )
                await context.bot.send_message(user_id, f"💰 Price: ₹{amount}\n🆔 Payment ID: #{payment_id}")
            else:
                await context.bot.send_message(user_id, f"✅ Payment Verified! Access Granted.\n💰 Price: ₹{amount}\n🆔 Payment ID: #{payment_id}")
                approval_ok = True
        except Exception:
            pass

        # Update admin state immediately; logging and mass delivery run in background.
        screenshot_id = payment_row[4] if payment_row else ""
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        if payment_type != 'admin_premium':
            await query.message.reply_text(
                f"✅ PAYMENT APPROVED\n👤 Buyer ID: {user_id}\n💰 Amount: ₹{amount}\n"
                f"📊 Total Approved Amount: ₹{db.get_stat('total_amount')}\n"
                "📢 Channel log and user announcement are running in background."
            )
        context.application.bot_data[f"approval_admin_{payment_id}"] = int(update.effective_user.id)
        context.application.create_task(_run_approved_payment_announcements(
            context, payment_id, user_id, button_id, amount, screenshot_id, payment_type
        ))

    elif data.startswith("rej_"):
        payment, changed = db.reject_payment(payment_id)
        if not payment:
            await query.message.reply_text("❌ Payment record not found.")
            return
        if not changed:
            await query.message.reply_text(" payment approved ✅.")
            return
        user_id, button_id, amount, _ = payment
        if user_id not in users_state:
            users_state[user_id] = {"rejects": 0}
        users_state[user_id]["rejects"] = users_state[user_id].get("rejects", 0) + 1
        users_state[user_id]["status"] = "idle"
        try:
            if payment_type == 'admin_premium':
                users_state[user_id]={'status':'idle','rejects':users_state[user_id].get('rejects',0)}
                await context.bot.send_message(user_id, f"❌ <b>Premium Payment Rejected</b>\n\n📦 Plan payment: ₹{amount}\nPlease open /admin → BUY PREMIUM PLAN and submit a valid proof again.", parse_mode='HTML')
            else:
                await context.bot.send_message(user_id, f"🫣 FAKE PAYMENT SCREENSHOT 🚫 TRY AGAIN AND SEND SCREENSHOT\n💰 Plan Price: ₹{amount}")
        except Exception:
            pass
        try:
            await query.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        await query.message.reply_text(f"❌ {'Admin premium payment' if payment_type == 'admin_premium' else 'User'} {user_id} Rejected!\n💰 Amount: ₹{amount}")

