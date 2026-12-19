import os
import re
import json
import logging
import time
from urllib.parse import urlparse
from datetime import datetime, timedelta, timezone

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    ChatPermissions,
    MessageEntity,
)
from telegram.constants import ChatType
from telegram.error import TelegramError
from aiohttp import web
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ChatMemberHandler,
    ContextTypes,
    filters,
)

# ==================================================
# CONFIGURATION
# ==================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")

ADMIN_IDS = {8303839039}

DATA_FILE = "group_settings.json"

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO
)

logger = logging.getLogger(__name__)


# ==================================================
# DATABASE
# ==================================================

def load_data():
    if not os.path.exists(DATA_FILE):
        return {"groups": {}, "registry": {}}

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)

        # Migrate the previous database format.
        if "groups" in raw:
            raw.setdefault("groups", {})
            raw.setdefault("registry", {})
            return raw

        groups = {}

        for key, value in raw.items():
            if isinstance(value, dict):
                groups[str(key)] = value

        return {
            "groups": groups,
            "registry": {}
        }

    except Exception:
        logger.exception("Database loading failed")
        return {"groups": {}, "registry": {}}


data = load_data()


def save_data():
    temp = DATA_FILE + ".tmp"

    with open(temp, "w", encoding="utf-8") as f:
        json.dump(
            data,
            f,
            ensure_ascii=False,
            indent=4
        )

    os.replace(temp, DATA_FILE)


def get_settings(chat_id):
    key = str(chat_id)

    defaults = {
        "linkguard": True,
        "scamguard": True,
        "welcome": True,
        "channel": None,
        "channel_id": None,
        "join_url": None,
        "pending": {},
        "post_verify_sent": {},
        "role_pending": {},
        "role_request_done": {},
        "banned": {},
        "muted": {}
    }

    if key not in data["groups"]:
        data["groups"][key] = {}

    settings = data["groups"][key]

    for name, default in defaults.items():
        if name not in settings:
            settings[name] = (
                default.copy()
                if isinstance(default, (dict, list))
                else default
            )

    # Migrate old list-based records.
    if isinstance(settings["banned"], list):
        settings["banned"] = {
            str(uid): {
                "name": "Unknown",
                "reason": "Previously banned"
            }
            for uid in settings["banned"]
        }

    if not isinstance(settings["banned"], dict):
        settings["banned"] = {}

    if not isinstance(settings["muted"], dict):
        settings["muted"] = {}

    if not isinstance(settings["pending"], dict):
        settings["pending"] = {}

    return settings


def register_group(chat):
    if not chat or chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    data["registry"][str(chat.id)] = {
        "title": chat.title or "Unknown Group"
    }

    get_settings(chat.id)
    save_data()


# ==================================================
# ADMIN SYSTEM
# ==================================================

async def is_group_admin(context, chat_id, user_id):
    if user_id in ADMIN_IDS:
        return True

    # Cache only positive admin results briefly. Caching a negative result can
    # wrongly reject someone just promoted to admin.
    cache = context.application.bot_data.setdefault("admin_cache", {})
    key = (int(chat_id), int(user_id))
    now = time.monotonic()
    cached = cache.get(key)
    if cached and cached > now:
        return True

    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        result = member.status in ("administrator", "creator")
        if result:
            cache[key] = now + 5
        else:
            cache.pop(key, None)
        return result
    except TelegramError as exc:
        cache.pop(key, None)
        logger.warning(
            "Admin verification failed for user=%s chat=%s: %s",
            user_id, chat_id, exc
        )
        return False


def get_target_chat(update, context):
    chat = update.effective_chat

    if not chat:
        return None

    if chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return chat.id

    return context.user_data.get("active_group")


async def target_admin(update, context, chat_id):
    if not chat_id or not update.effective_user:
        return False

    return await is_group_admin(
        context,
        chat_id,
        update.effective_user.id
    )


# ==================================================
# REPLY MENU
# ==================================================

def main_keyboard():
    return ReplyKeyboardMarkup(
        [
            ["🛠 Control Panel", "📊 Bot Status"],
            ["🚫 Banned Users", "🔇 Muted Users"],
            ["❓ Help", "👥 Group Members"]
        ],
        resize_keyboard=True,
        is_persistent=True
    )


# ==================================================
# GROUP SELECTION
# ==================================================

async def choose_group(update, context):
    user = update.effective_user
    keyboard = []

    for group_id, info in data["registry"].items():
        try:
            if await is_group_admin(context, int(group_id), user.id):
                keyboard.append([
                    InlineKeyboardButton(
                        info.get("title", "Group")[:50],
                        callback_data=f"pick:{group_id}"
                    )
                ])
        except Exception:
            logger.exception("Group listing failed")

    if not keyboard:
        await update.effective_message.reply_text(
            "❌ আপনার পরিচালিত কোনো পরিচিত গ্রুপ পাওয়া যায়নি।\n"
            "প্রথমে গ্রুপে বটকে Admin করুন এবং গ্রুপে একটি মেসেজ পাঠান।"
        )
        return

    await update.effective_message.reply_text(
        "👥 আপনার পরিচালিত গ্রুপ নির্বাচন করুন:",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


# ==================================================
# ADMIN PANEL
# ==================================================

def panel_keyboard(chat_id):
    s = get_settings(chat_id)

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📢 Set Verification Channel",
                callback_data="setchannel"
            )
        ],
        [
            InlineKeyboardButton(
                "🔗 Set Join Button Link",
                callback_data="setjoinlink"
            )
        ],
        [
            InlineKeyboardButton(
                "🔗 Link Guard: " +
                ("ON 🟢" if s["linkguard"] else "OFF 🔴"),
                callback_data="toggle_link"
            )
        ],
        [
            InlineKeyboardButton(
                "🛡 Scam Guard: " +
                ("ON 🟢" if s["scamguard"] else "OFF 🔴"),
                callback_data="toggle_scam"
            )
        ],
        [
            InlineKeyboardButton(
                "👋 Welcome: " +
                ("ON 🟢" if s["welcome"] else "OFF 🔴"),
                callback_data="toggle_welcome"
            )
        ],
        [
            InlineKeyboardButton(
                "📊 Status",
                callback_data="show_status"
            ),
            InlineKeyboardButton(
                "❓ Help",
                callback_data="show_help"
            )
        ],
        [
            InlineKeyboardButton(
                "🔄 Refresh",
                callback_data="refresh_panel"
            )
        ]
    ])


async def panel(update, context):
    chat = update.effective_chat

    if chat.type == ChatType.PRIVATE:
        await choose_group(update, context)
        return

    if not await is_group_admin(context, chat.id, update.effective_user.id):
        await update.effective_message.reply_text(
            "❌ শুধু এই গ্রুপের Admin কন্ট্রোল প্যানেল ব্যবহার করতে পারবেন।"
        )
        return

    register_group(chat)
    await update.effective_message.reply_text(
        "🔐 নিরাপত্তার জন্য কন্ট্রোল প্যানেল গ্রুপে দেখানো হয় না।\n"
        "বটের ব্যক্তিগত ইনবক্সে গিয়ে /start দিন, তারপর গ্রুপ নির্বাচন করে সেটিংস বদলান।"
    )


# ==================================================
# CHANNEL SETUP
# ==================================================

def normalize_channel(value):
    value = value.strip().rstrip("/")

    value = re.sub(
        r"^https?://(?:www\.)?t\.me/",
        "",
        value,
        flags=re.IGNORECASE
    )

    value = value.split("?")[0]
    value = value.lstrip("@")

    if not re.fullmatch(
        r"[A-Za-z0-9_]{5,32}",
        value
    ):
        return None

    return "@" + value


def is_channel_member(member):
    if member.status in (
        "member",
        "administrator",
        "creator"
    ):
        return True

    if member.status == "restricted":
        return bool(
            getattr(member, "is_member", False)
        )

    return False


async def save_channel(chat_id, value, context, reply):
    channel = normalize_channel(value)

    if not channel:
        await reply(
            "❌ ভুল Channel Username!\n\n"
            "উদাহরণ: @NETRO_X_ORG অথবা https://t.me/NETRO_X_ORG"
        )
        return

    try:
        channel_info = await context.bot.get_chat(
            channel
        )

        if channel_info.type != ChatType.CHANNEL:
            await reply(
                "❌ এটি Telegram Channel নয়।"
            )
            return

        bot_member = await context.bot.get_chat_member(
            channel_info.id,
            context.bot.id
        )

        if bot_member.status not in (
            "administrator",
            "creator"
        ):
            await reply(
                "❌ বটকে আগে চ্যানেলের Admin করুন।\n\n"
                "তারপর আবার Channel Set করুন।"
            )
            return

        s = get_settings(chat_id)

        s["channel"] = channel
        s["channel_id"] = channel_info.id

        save_data()

        await reply(
            "✅ CHANNEL SUCCESSFULLY SET!\n\n"
            f"📢 Channel: {channel}\n"
            f"🔗 https://t.me/{channel[1:]}\n\n"
            "🛡 Automatic Subscribe Verification ON"
        )

    except TelegramError:
        logger.exception("Channel setup failed")

        await reply(
            "❌ চ্যানেল যাচাই করা যায়নি।\n\n"
            "Username ঠিক আছে কিনা দেখুন এবং "
            "বটকে Channel Admin করুন।"
        )


def normalize_join_url(value):
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        return None
    if parsed.username or parsed.password:
        return None
    return value


async def save_join_link(chat_id, value, reply):
    link = normalize_join_url(value)
    if not link:
        await reply(
            "❌ সঠিক লিংক দিন।\n\n"
            "উদাহরণ: https://t.me/NETRO_X_ORG অথবা https://example.com"
        )
        return
    s = get_settings(chat_id)
    s["join_url"] = link
    save_data()
    await reply(
        "✅ Join Button Link সংরক্ষণ হয়েছে।\n"
        f"🔗 {link}\n\n"
        "নোট: স্বয়ংক্রিয় সদস্য যাচাইয়ের জন্য Verification Channel আলাদাভাবে সেট থাকতে হবে।"
    )


async def setchannel(update, context):
    chat_id = get_target_chat(update, context)

    if not chat_id or not await target_admin(
        update,
        context,
        chat_id
    ):
        await update.effective_message.reply_text(
            "❌ Admin Permission নেই।"
        )
        return

    if context.args:
        await save_channel(
            chat_id,
            " ".join(context.args),
            context,
            update.effective_message.reply_text
        )
    else:
        context.user_data["awaiting_channel"] = chat_id

        await update.effective_message.reply_text(
            "📢 Channel Username অথবা Link পাঠান।\n\n"
            "উদাহরণ:\n"
            "@NETRO_X_ORG\n"
            "https://t.me/NETRO_X_ORG"
        )


# ==================================================
# PERMISSIONS
# ==================================================

def restricted_permissions():
    return ChatPermissions(
        can_send_messages=False,
        can_send_audios=False,
        can_send_documents=False,
        can_send_photos=False,
        can_send_videos=False,
        can_send_video_notes=False,
        can_send_voice_notes=False,
        can_send_polls=False,
        can_send_other_messages=False,
        can_add_web_page_previews=False
    )


def default_permissions():
    return ChatPermissions(
        can_send_messages=True,
        can_send_audios=True,
        can_send_documents=True,
        can_send_photos=True,
        can_send_videos=True,
        can_send_video_notes=True,
        can_send_voice_notes=True,
        can_send_polls=True,
        can_send_other_messages=True,
        can_add_web_page_previews=True
    )


async def restore_permissions(context, chat_id, user_id):
    chat = await context.bot.get_chat(chat_id)

    permissions = (
        chat.permissions or default_permissions()
    )

    await context.bot.restrict_chat_member(
        chat_id=chat_id,
        user_id=user_id,
        permissions=permissions
    )


# ==================================================
# AUTOMATIC SUBSCRIBE VERIFICATION
# ==================================================

def subscribe_keyboard(join_url):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "📢 JOIN / SUBSCRIBE NOW",
                url=join_url
            )
        ]
    ])


async def unlock_member(
    context,
    chat_id,
    user_id,
    name,
    reason="Subscribe completed"
):
    s = get_settings(chat_id)

    if str(user_id) not in s["pending"]:
        return False

    try:
        await restore_permissions(
            context,
            chat_id,
            user_id
        )

        s["pending"].pop(str(user_id), None)
        save_data()

        # Send two separate, bold HTML messages once per verified member.
        sent_map = s.setdefault("post_verify_sent", {})
        if not sent_map.get(str(user_id)):
            safe_name = name or "Member"
            mention = f'<a href="tg://user?id={int(user_id)}">{safe_name}</a>'

            # Message 1: verification result only.
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    "<b>✅ VERIFICATION SUCCESSFUL!</b>\n\n"
                    f"🎉 <b>{mention}</b>\n\n"
                    "<b>আপনার চ্যানেল সাবস্ক্রিপশন সফলভাবে যাচাই করা হয়েছে। "
                    "এখন আপনি গ্রুপে মেসেজ করতে পারবেন।</b>"
                ),
                parse_mode="HTML",
                disable_web_page_preview=True
            )

            # Message 2: team/player instructions, sent separately without buttons.
            await context.bot.send_message(
                chat_id=chat_id,
                text=(
                    "<b>📢 আপনার কি ভালো টিম প্রয়োজন, নাকি টিমের জন্য প্লেয়ার প্রয়োজন?</b>\n\n"
                    "🟢 <b>আপনার টিম লাগলে:</b>\n\n"
                    "<b>গ্রুপে মেসেজ করুন: NEED TEAM</b>\n"
                    "<b>এবং আপনার ROLE মেসেজের মধ্যে লিখুন।</b>\n\n"
                    "🔵 <b>আপনার প্লেয়ার লাগলে:</b>\n\n"
                    "<b>গ্রুপে মেসেজ করুন: NEED PLAYER</b>\n"
                    "<b>এবং কোন ROLE-এর প্লেয়ার প্রয়োজন, সেটি মেসেজের মধ্যে লিখুন।</b>"
                ),
                parse_mode="HTML",
                disable_web_page_preview=True
            )

            sent_map[str(user_id)] = True
            save_data()

        logger.info(
            "User %s verified in group %s",
            user_id,
            chat_id
        )

        return True

    except TelegramError:
        logger.exception(
            "Member unlock failed: %s",
            user_id
        )
        return False


async def check_channel_membership(
    context,
    chat_id,
    user_id
):
    s = get_settings(chat_id)

    channel_id = s.get("channel_id")

    if not channel_id:
        return False

    try:
        member = await context.bot.get_chat_member(
            channel_id,
            user_id
        )

        return is_channel_member(member)

    except TelegramError:
        logger.exception(
            "Channel membership check failed"
        )
        return False


async def welcome_new_member(update, context):
    message = update.effective_message
    chat = update.effective_chat

    if not message or not chat:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    register_group(chat)

    s = get_settings(chat.id)

    if not s.get("channel"):
        if s["welcome"]:
            for member in message.new_chat_members:
                if not member.is_bot:
                    await message.reply_text(
                        f"🎉 স্বাগতম {member.first_name}!"
                    )
        return

    for member in message.new_chat_members:
        if member.is_bot:
            continue

        # Do not restrict group administrators.
        if await is_group_admin(
            context,
            chat.id,
            member.id
        ):
            continue

        try:
            await context.bot.restrict_chat_member(
                chat.id,
                member.id,
                permissions=restricted_permissions()
            )

            s["pending"][str(member.id)] = {
                "name": member.full_name,
                "joined_at": datetime.now(
                    timezone.utc
                ).isoformat()
            }

            save_data()

            # If already subscribed, unlock immediately.
            already_joined = await check_channel_membership(
                context,
                chat.id,
                member.id
            )

            if already_joined:
                await unlock_member(
                    context,
                    chat.id,
                    member.id,
                    member.full_name
                )
                continue

            # Use any configured HTTPS/HTTP join link for the button.
            # Membership verification still checks the separately configured channel.
            join_url = s.get("join_url") or f"https://t.me/{s['channel'][1:]}"

            # Welcome and subscribe message.
            await context.bot.send_message(
                chat_id=chat.id,
                text=(
                    f"🎉 স্বাগতম {member.mention_html()}!\n\n"
                    "গ্রুপে মেসেজ করার আগে আমাদের "
                    "অর্গানাইজেশন চ্যানেলে Subscribe করুন।\n\n"
                    "📢 নিচের বাটনে ক্লিক করে চ্যানেলে Join করুন।\n\n"
                    "আপনি Join করলেই বট স্বয়ংক্রিয়ভাবে "
                    "আপনার Membership যাচাই করবে।\n\n"
                    "✅ সফল হলে আপনার মেসেজ করার অনুমতি "
                    "স্বয়ংক্রিয়ভাবে চালু হয়ে যাবে।"
                ),
                parse_mode="HTML",
                reply_markup=subscribe_keyboard(join_url)
            )

        except TelegramError:
            logger.exception(
                "New member processing failed: %s",
                member.id
            )


async def channel_membership_update(update, context):
    event = update.chat_member

    if not event:
        return

    channel_id = event.chat.id
    user_id = event.new_chat_member.user.id

    # Only react when the user becomes a member.
    if not is_channel_member(event.new_chat_member):
        return

    logger.info(
        "Channel membership update: %s in %s",
        user_id,
        channel_id
    )

    # Find all groups requiring this channel.
    for group_id, s in list(data["groups"].items()):

        if s.get("channel_id") != channel_id:
            continue

        if str(user_id) not in s.get("pending", {}):
            continue

        try:
            actual_member = await context.bot.get_chat_member(
                channel_id,
                user_id
            )

            if not is_channel_member(actual_member):
                continue

            info = s["pending"][str(user_id)]

            await unlock_member(
                context,
                int(group_id),
                user_id,
                info.get("name", "Member")
            )

        except TelegramError:
            logger.exception(
                "Automatic verification failed"
            )


# ==================================================
# LINK DETECTION
# ==================================================

LINK_PATTERN = re.compile(
    r"(?i)(?:"
    r"https?://|www\.|t\.me/|telegram\.me/|"
    r"telegram\.dog/|wa\.me/|whatsapp\.com/|"
    r"facebook\.com/|fb\.com/|instagram\.com/|"
    r"youtube\.com/|youtu\.be/|tiktok\.com/|"
    r"messenger\.com/|bit\.ly/|tinyurl\.com/|"
    r"cutt\.ly/|"
    r"(?:[a-z0-9-]+\.)+"
    r"(?:com|net|org|info|xyz|me|io|app|co|bd|"
    r"online|site|live|shop)(?:\b|/)"
    r")"
)


def contains_link(message):
    text = message.text or message.caption or ""

    entities = (
        message.entities or
        message.caption_entities or []
    )

    for entity in entities:
        if entity.type in (
            MessageEntity.URL,
            MessageEntity.TEXT_LINK
        ):
            return True

    return bool(LINK_PATTERN.search(text))


# ==================================================
# SCAM / PROMOTION DETECTION
# ==================================================

BLOCKED_PATTERNS = [
    r"সস্তায়\s*স্লট",
    r"কম\s*দামে\s*স্লট",
    r"কম\s*টাকায়\s*স্লট",
    r"স্লট\s*বিক্রি",
    r"টুর্নামেন্টে\s*জয়েন",
    r"অর্গানাইজেশনে\s*জয়েন",
    r"আমাদের\s*অর্গানাইজেশনে",
    r"অন্য\s*অর্গানাইজেশন",
    r"ইনবক্সে\s*যোগাযোগ",
    r"ইনবক্স\s*করুন",
    r"বিস্তারিত\s*ইনবক্স",
    r"যোগাযোগ\s*করুন",
    r"গ্রুপে\s*জয়েন\s*করুন",
    r"চ্যানেলে\s*জয়েন\s*করুন",
    r"join\s+our\s+(?:group|organization|tournament)",
    r"cheap\s+slot",
    r"slot\s+sell",
    r"dm\s+me\s+for\s+slot",
    r"contact\s+me\s+for\s+slot"
]

BLOCKED_REGEX = [
    re.compile(p, re.IGNORECASE)
    for p in BLOCKED_PATTERNS
]

TEAM_RECRUITMENT = re.compile(
    r"(আমার\s*টিমে|আমাদের\s*টিমে|নিজের\s*টিমে|"
    r"team\s*need|player\s*need|player\s*required|"
    r"need\s+(?:a\s+)?player|rusher\s*need|"
    r"second\s*rusher|প্লেয়ার\s*লাগবে|রাশার\s*লাগবে)",
    re.IGNORECASE
)

SCRIM_PATTERN = re.compile(
    r"(scrim|স্ক্রিম|match\s*need|"
    r"ম্যাচ\s*খুঁজছি|ম্যাচ\s*লাগবে)",
    re.IGNORECASE
)


def is_scam_or_promotion(text):
    if not text:
        return False

    if TEAM_RECRUITMENT.search(text):
        return False

    if SCRIM_PATTERN.search(text):
        return False

    return any(
        p.search(text)
        for p in BLOCKED_REGEX
    )


# ==================================================
# MUTE / UNMUTE
# ==================================================

def user_action_keyboard(action, chat_id, user_id):
    label = (
        "🔊 UNMUTE USER"
        if action == "unmute"
        else "🔓 UNBAN USER"
    )

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                label,
                callback_data=f"{action}|{chat_id}|{user_id}"
            )
        ]
    ])


async def apply_mute(
    context,
    chat_id,
    user_id,
    name,
    reason,
    duration=None,
    actor_name="Automatic Moderation"
):
    until_date = None

    if duration:
        until_date = datetime.now(
            timezone.utc
        ) + timedelta(seconds=duration)

    await context.bot.restrict_chat_member(
        chat_id=chat_id,
        user_id=user_id,
        permissions=restricted_permissions(),
        until_date=until_date
    )

    s = get_settings(chat_id)

    s["muted"][str(user_id)] = {
        "name": name,
        "reason": reason,
        "until": (
            until_date.isoformat()
            if until_date else None
        ),
        "by": actor_name,
        "created_at": datetime.now(timezone.utc).isoformat()
    }

    save_data()

    duration_text = (
        f"{duration} seconds"
        if duration else "Permanent"
    )

    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            "🔇 USER MUTED\n\n"
            f"👤 Name: {name}\n"
            f"🆔 User ID: {user_id}\n"
            f"📝 Reason: {reason}\n"
            f"⏳ Duration: {duration_text}"
        ),
        reply_markup=user_action_keyboard(
            "unmute",
            chat_id,
            user_id
        )
    )


async def apply_unmute(
    context,
    chat_id,
    user_id,
    actor_name
):
    s = get_settings(chat_id)

    old = s["muted"].get(str(user_id), {})

    await restore_permissions(
        context,
        chat_id,
        user_id
    )

    s["muted"].pop(str(user_id), None)
    save_data()

    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            "🔊 USER UNMUTED SUCCESSFULLY!\n\n"
            f"👤 Name: {old.get('name', 'Unknown')}\n"
            f"🆔 User ID: {user_id}\n"
            f"📝 Previous Mute Reason: "
            f"{old.get('reason', 'Unknown')}\n"
            f"👮 Unmuted By: {actor_name}\n\n"
            "✅ এখন আবার মেসেজ করতে পারবেন।"
        )
    )


# ==================================================
# BAN / UNBAN
# ==================================================

async def apply_ban(
    context,
    chat_id,
    user_id,
    name,
    reason,
    actor_name="Admin"
):
    await context.bot.ban_chat_member(
        chat_id,
        user_id
    )

    s = get_settings(chat_id)

    s["banned"][str(user_id)] = {
        "name": name,
        "reason": reason,
        "by": actor_name,
        "created_at": datetime.now(timezone.utc).isoformat()
    }

    s["pending"].pop(str(user_id), None)
    save_data()

    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            "🚫 USER BANNED\n\n"
            f"👤 Name: {name}\n"
            f"🆔 User ID: {user_id}\n"
            f"📝 Reason: {reason}"
        ),
        reply_markup=user_action_keyboard(
            "unban",
            chat_id,
            user_id
        )
    )


async def apply_unban(
    context,
    chat_id,
    user_id,
    actor_name
):
    s = get_settings(chat_id)

    old = s["banned"].get(str(user_id), {})

    await context.bot.unban_chat_member(
        chat_id,
        user_id,
        only_if_banned=True
    )

    s["banned"].pop(str(user_id), None)
    save_data()

    await context.bot.send_message(
        chat_id=chat_id,
        text=(
            "🔓 USER UNBANNED SUCCESSFULLY!\n\n"
            f"👤 Name: {old.get('name', 'Unknown')}\n"
            f"🆔 User ID: {user_id}\n"
            f"📝 Previous Ban Reason: "
            f"{old.get('reason', 'Unknown')}\n"
            f"👮 Unbanned By: {actor_name}\n\n"
            "✅ ব্যবহারকারী এখন আবার গ্রুপে Join করতে পারবেন।"
        )
    )


# ==================================================
# MODERATION
# ==================================================

async def moderate_message(update, context):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user:
        return

    if user.is_bot:
        return

    if chat.type not in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        return

    if await is_group_admin(
        context,
        chat.id,
        user.id
    ):
        return

    s = get_settings(chat.id)

    text = message.text or message.caption or ""

    violation = None

    if s["linkguard"] and contains_link(message):
        violation = "Group Link Sharing"

    elif s["scamguard"] and is_scam_or_promotion(text):
        violation = "Spam / Promotion"

    if not violation:
        return

    try:
        await message.delete()

        await apply_mute(
            context,
            chat.id,
            user.id,
            user.full_name,
            violation
        )

        logger.info(
            "Auto muted user %s in %s",
            user.id,
            chat.id
        )

    except TelegramError:
        logger.exception("Moderation failed")


# ==================================================
# ADMIN CALLBACK BUTTONS
# ==================================================

async def panel_callback(update, context):
    query = update.callback_query
    user = update.effective_user
    action = query.data

    if action.startswith("pick:"):
        await query.answer()
        chat_id = int(action.split(":", 1)[1])

        if not await is_group_admin(
            context,
            chat_id,
            user.id
        ):
            await query.message.reply_text(
                "❌ এই গ্রুপের Admin Permission নেই।"
            )
            return

        context.user_data["active_group"] = chat_id

        info = data["registry"].get(
            str(chat_id),
            {}
        )

        await query.message.reply_text(
            "✅ GROUP SELECTED\n\n"
            f"👥 {info.get('title', 'Group')}",
            reply_markup=panel_keyboard(chat_id)
        )
        return

    # New member's team/player choice; the member can only start their own request.
    if action.startswith(("need_team|", "need_player|")):
        try:
            kind, raw_chat_id = action.split("|", 1)
            chat_id = int(raw_chat_id)
        except (ValueError, TypeError):
            await query.answer("Invalid request", show_alert=True)
            return

        s = get_settings(chat_id)
        user_key = str(user.id)
        if user_key not in s.get("post_verify_sent", {}):
            await query.answer("এই অপশনটি আপনার জন্য সক্রিয় নয়।", show_alert=True)
            return
        if user_key in s.setdefault("role_request_done", {}):
            await query.answer("আপনি ইতিমধ্যে আপনার Role জমা দিয়েছেন।", show_alert=True)
            return
        if user_key in s.setdefault("role_pending", {}):
            await query.answer("আপনার Role লিখে গ্রুপে পাঠান।", show_alert=True)
            return

        s["role_pending"][user_key] = kind
        save_data()
        await query.answer("নির্বাচন করা হয়েছে")
        await context.bot.send_message(
            chat_id=chat_id,
            text=(
                f"{user.mention_html()}, আপনার প্রয়োজনীয় Role লিখে গ্রুপে পাঠান।\n"
                "উদাহরণ: Rusher / Sniper / Support / IGL"
            ),
            parse_mode="HTML"
        )
        return

    # Ban and mute management buttons.
    if action.startswith(("unmute|", "unban|")):
        parts = action.split("|")

        if len(parts) != 3:
            return

        operation = parts[0]
        chat_id = int(parts[1])
        user_id = int(parts[2])

        if not await is_group_admin(
            context,
            chat_id,
            user.id
        ):
            await query.answer(
                "শুধু Group Admin এই বাটন ব্যবহার করতে পারবেন।",
                show_alert=True
            )
            return

        await query.answer("কাজটি করা হচ্ছে...")
        try:
            if operation == "unmute":
                await apply_unmute(
                    context,
                    chat_id,
                    user_id,
                    user.full_name
                )

            elif operation == "unban":
                await apply_unban(
                    context,
                    chat_id,
                    user_id,
                    user.full_name
                )

            await query.edit_message_reply_markup(
                reply_markup=None
            )

        except TelegramError:
            logger.exception(
                "Admin action failed"
            )

            await query.message.reply_text(
                "❌ কাজটি সম্পন্ন করা যায়নি।"
            )

        return

    chat_id = get_target_chat(update, context)

    if not chat_id:
        await query.message.reply_text(
            "প্রথমে একটি গ্রুপ নির্বাচন করুন।"
        )
        return

    if not await is_group_admin(
        context,
        chat_id,
        user.id
    ):
        await query.answer(
            "Admin Only!",
            show_alert=True
        )
        return

    await query.answer()
    s = get_settings(chat_id)

    if action == "setchannel":
        context.user_data["awaiting_channel"] = chat_id
        context.user_data.pop("awaiting_join_link", None)
        await query.message.reply_text(
            "📢 Verification Channel-এর public username/link পাঠান।\n"
            "যে চ্যানেলে বট Admin থাকবে, সেটিই দিন।"
        )
        return

    if action == "setjoinlink":
        context.user_data["awaiting_join_link"] = chat_id
        context.user_data.pop("awaiting_channel", None)
        await query.message.reply_text(
            "🔗 Join Button-এ যে কোনো HTTP/HTTPS লিংক বসাতে পাঠান।\n\n"
            "উদাহরণ: https://t.me/NETRO_X_ORG\n"
            "অন্য Telegram group/bot বা website link-ও দেওয়া যাবে।"
        )
        return

    if action == "toggle_link":
        s["linkguard"] = not s["linkguard"]

    elif action == "toggle_scam":
        s["scamguard"] = not s["scamguard"]

    elif action == "toggle_welcome":
        s["welcome"] = not s["welcome"]

    elif action == "show_status":
        await query.message.reply_text(
            "📊 BOT STATUS\n\n"
            f"Link Guard: {s['linkguard']}\n"
            f"Scam Guard: {s['scamguard']}\n"
            f"Welcome: {s['welcome']}\n"
            f"Channel: {s.get('channel') or 'Not Set'}\n"
            f"Pending Verification: {len(s['pending'])}\n"
            f"Muted: {len(s['muted'])}\n"
            f"Banned: {len(s['banned'])}"
        )
        return

    elif action == "show_help":
        await query.message.reply_text(
            "❓ GROUP PROTECTOR COMMANDS\n\n"
            "/panel\n"
            "/setchannel @username\n"
            "/status\n"
            "/mute USER_ID reason\n"
            "/unmute USER_ID\n"
            "/ban USER_ID reason\n"
            "/unban USER_ID\n"
            "/linkguard on/off\n"
            "/scamguard on/off\n"
            "/welcome on/off"
        )
        return

    elif action == "refresh_panel":
        await query.edit_message_reply_markup(
            reply_markup=panel_keyboard(chat_id)
        )
        return

    save_data()

    await query.edit_message_reply_markup(
        reply_markup=panel_keyboard(chat_id)
    )


# ==================================================
# USER LISTS
# ==================================================

async def banned_menu(update, context):
    chat_id = get_target_chat(update, context)
    if not chat_id:
        await choose_group(update, context)
        return
    if not await target_admin(update, context, chat_id):
        await update.effective_message.reply_text("❌ Admin Permission নেই।")
        return

    s = get_settings(chat_id)
    if not s["banned"]:
        await update.effective_message.reply_text("🚫 কোনো Tracked Banned User নেই।")
        return

    rows = []
    lines = ["🚫 BANNED USERS — সম্পূর্ণ তথ্য\n"]
    for uid, info in s["banned"].items():
        lines.append(
            f"👤 নাম: {info.get('name', 'Unknown')}\n"
            f"🆔 User ID: {uid}\n"
            f"📝 কারণ: {info.get('reason', 'Unknown')}\n"
            f"👮 Ban করেছেন: {info.get('by', 'Unknown')}\n"
            f"🕒 Ban সময়: {info.get('created_at', 'পুরোনো রেকর্ডে নেই')}\n"
            "━━━━━━━━━━━━━━━━━━"
        )
        rows.append([InlineKeyboardButton(
            f"🔓 Unban {info.get('name', uid)}"[:60],
            callback_data=f"unban|{chat_id}|{uid}"
        )])

    await update.effective_message.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(rows)
    )


async def muted_menu(update, context):
    chat_id = get_target_chat(update, context)
    if not chat_id:
        await choose_group(update, context)
        return
    if not await target_admin(update, context, chat_id):
        await update.effective_message.reply_text("❌ Admin Permission নেই।")
        return

    s = get_settings(chat_id)
    if not s["muted"]:
        await update.effective_message.reply_text("🔇 কোনো Tracked Muted User নেই।")
        return

    rows = []
    lines = ["🔇 MUTED USERS — সম্পূর্ণ তথ্য\n"]
    for uid, info in s["muted"].items():
        lines.append(
            f"👤 নাম: {info.get('name', 'Unknown')}\n"
            f"🆔 User ID: {uid}\n"
            f"📝 কারণ: {info.get('reason', 'Unknown')}\n"
            f"👮 Mute করেছেন: {info.get('by', 'Unknown')}\n"
            f"🕒 Mute সময়: {info.get('created_at', 'পুরোনো রেকর্ডে নেই')}\n"
            f"⏳ মেয়াদ শেষ: {info.get('until') or 'স্থায়ী'}\n"
            "━━━━━━━━━━━━━━━━━━"
        )
        rows.append([InlineKeyboardButton(
            f"🔊 Unmute {info.get('name', uid)}"[:60],
            callback_data=f"unmute|{chat_id}|{uid}"
        )])

    await update.effective_message.reply_text(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(rows)
    )


async def members_menu(update, context):
    chat_id = get_target_chat(update, context)

    if not chat_id:
        await choose_group(update, context)
        return

    if not await target_admin(update, context, chat_id):
        return

    try:
        count = await context.bot.get_chat_member_count(
            chat_id
        )

        title = data["registry"].get(
            str(chat_id), {}
        ).get("title", "Group")

        await update.effective_message.reply_text(
            "👥 GROUP MEMBERS\n\n"
            f"Group: {title}\n"
            f"Total Members: {count}"
        )

    except TelegramError:
        logger.exception("Group member count failed")

        await update.effective_message.reply_text(
            "❌ Member Count পাওয়া যায়নি।"
        )


# ==================================================
# STATUS AND COMMANDS
# ==================================================

async def status_menu(update, context):
    chat_id = get_target_chat(update, context)

    if not chat_id:
        await choose_group(update, context)
        return

    if not await target_admin(update, context, chat_id):
        return

    s = get_settings(chat_id)

    await update.effective_message.reply_text(
        "📊 GROUP PROTECTOR STATUS\n\n"
        f"🔗 Link Guard: {s['linkguard']}\n"
        f"🛡 Scam Guard: {s['scamguard']}\n"
        f"👋 Welcome: {s['welcome']}\n"
        f"📢 Channel: {s.get('channel') or 'Not Set'}\n"
        f"⏳ Pending: {len(s['pending'])}\n"
        f"🔇 Muted: {len(s['muted'])}\n"
        f"🚫 Banned: {len(s['banned'])}"
    )


async def toggle_command(update, context, key):
    chat_id = get_target_chat(update, context)

    if not chat_id or not await target_admin(
        update, context, chat_id
    ):
        return

    if len(context.args) != 1:
        await update.effective_message.reply_text(
            "ব্যবহার: /command on অথবা /command off"
        )
        return

    value = context.args[0].lower()

    if value not in ("on", "off"):
        await update.effective_message.reply_text(
            "শুধু on অথবা off লিখুন।"
        )
        return

    s = get_settings(chat_id)
    s[key] = value == "on"
    save_data()

    await update.effective_message.reply_text(
        f"✅ {key}: {value.upper()}"
    )


async def linkguard(update, context):
    await toggle_command(update, context, "linkguard")


async def scamguard(update, context):
    await toggle_command(update, context, "scamguard")


async def welcome_command(update, context):
    await toggle_command(update, context, "welcome")


async def parse_duration(value):
    match = re.fullmatch(
        r"(\d+)(s|m|h|d)",
        value.lower()
    )

    if not match:
        return None

    amount = int(match.group(1))
    unit = match.group(2)

    multipliers = {
        "s": 1,
        "m": 60,
        "h": 3600,
        "d": 86400
    }

    return amount * multipliers[unit]


async def mute_user(update, context):
    chat_id = get_target_chat(update, context)

    if not chat_id or not await target_admin(
        update, context, chat_id
    ):
        return

    if not context.args:
        await update.effective_message.reply_text(
            "/mute USER_ID [10m/2h/1d] [reason]"
        )
        return

    try:
        uid = int(context.args[0])

        duration = None
        reason_parts = context.args[1:]

        if reason_parts:
            parsed = await parse_duration(
                reason_parts[0]
            )

            if parsed:
                duration = parsed
                reason_parts = reason_parts[1:]

        reason = (
            " ".join(reason_parts)
            if reason_parts
            else "Admin Moderation"
        )

        member = await context.bot.get_chat_member(
            chat_id,
            uid
        )

        if member.status in ("administrator", "creator"):
            await update.effective_message.reply_text(
                "❌ Admin-কে Mute করা যাবে না।"
            )
            return

        await apply_mute(
            context,
            chat_id,
            uid,
            member.user.full_name,
            reason,
            duration,
            update.effective_user.full_name
        )

    except (ValueError, TelegramError):
        logger.exception("Mute command failed")

        await update.effective_message.reply_text(
            "❌ Mute করা যায়নি। User ID পরীক্ষা করুন।"
        )


async def unmute_user(update, context):
    chat_id = get_target_chat(update, context)

    if not chat_id or not await target_admin(
        update, context, chat_id
    ):
        return

    if not context.args:
        await update.effective_message.reply_text(
            "/unmute USER_ID"
        )
        return

    try:
        uid = int(context.args[0])

        await apply_unmute(
            context,
            chat_id,
            uid,
            update.effective_user.full_name
        )

    except (ValueError, TelegramError):
        logger.exception("Unmute command failed")

        await update.effective_message.reply_text(
            "❌ Unmute করা যায়নি।"
        )


async def ban_user(update, context):
    chat_id = get_target_chat(update, context)

    if not chat_id or not await target_admin(
        update, context, chat_id
    ):
        return

    if not context.args:
        await update.effective_message.reply_text(
            "/ban USER_ID [reason]"
        )
        return

    try:
        uid = int(context.args[0])

        reason = (
            " ".join(context.args[1:])
            if len(context.args) > 1
            else "Admin Moderation"
        )

        member = await context.bot.get_chat_member(
            chat_id,
            uid
        )

        if member.status in ("administrator", "creator"):
            await update.effective_message.reply_text(
                "❌ Admin-কে Ban করা যাবে না।"
            )
            return

        await apply_ban(
            context,
            chat_id,
            uid,
            member.user.full_name,
            reason,
            update.effective_user.full_name
        )

    except (ValueError, TelegramError):
        logger.exception("Ban command failed")

        await update.effective_message.reply_text(
            "❌ Ban করা যায়নি।"
        )


async def unban_user(update, context):
    chat_id = get_target_chat(update, context)

    if not chat_id or not await target_admin(
        update, context, chat_id
    ):
        return

    if not context.args:
        await update.effective_message.reply_text(
            "/unban USER_ID"
        )
        return

    try:
        uid = int(context.args[0])

        await apply_unban(
            context,
            chat_id,
            uid,
            update.effective_user.full_name
        )

    except (ValueError, TelegramError):
        logger.exception("Unban command failed")

        await update.effective_message.reply_text(
            "❌ Unban করা যায়নি।"
        )


# ==================================================
# REPLY KEYBOARD ROUTER
# ==================================================

async def text_router(update, context):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not chat or not user:
        return

    text = (message.text or "").strip()

    # Publish a one-time NEED TEAM / NEED PLAYER role request in the group.
    if chat.type in (ChatType.GROUP, ChatType.SUPERGROUP):
        s = get_settings(chat.id)
        role_pending = s.setdefault("role_pending", {})
        request_kind = role_pending.get(str(user.id))
        if request_kind:
            role = text[:120]
            role_pending.pop(str(user.id), None)
            s.setdefault("role_request_done", {})[str(user.id)] = True
            save_data()
            label = "NEED TEAM" if request_kind == "need_team" else "NEED PLAYER"
            await message.reply_text(
                f"📣 {label}\n\n"
                f"👤 Member: {user.full_name}\n"
                f"🆔 User ID: {user.id}\n"
                f"🎮 Role: {role}"
            )
            return

    # Custom join-button link setup
    waiting_join = context.user_data.get("awaiting_join_link")
    if waiting_join is not None:
        if not await is_group_admin(context, waiting_join, user.id):
            return
        context.user_data.pop("awaiting_join_link", None)
        await save_join_link(waiting_join, text, message.reply_text)
        return

    # Channel setup conversation
    waiting = context.user_data.get(
        "awaiting_channel"
    )

    if waiting is not None:
        if not await is_group_admin(
            context,
            waiting,
            user.id
        ):
            return

        context.user_data.pop(
            "awaiting_channel",
            None
        )

        await save_channel(
            waiting,
            text,
            context,
            message.reply_text
        )
        return

    if text in ("🛠 Control Panel", "🛠️ Control Panel"):
        await panel(update, context)

    elif text == "📊 Bot Status":
        await status_menu(update, context)

    elif text == "🚫 Banned Users":
        await banned_menu(update, context)

    elif text == "🔇 Muted Users":
        await muted_menu(update, context)

    elif text in ("❓ Help", "❔ Help"):
        await help_command(update, context)

    elif text == "👥 Group Members":
        await members_menu(update, context)


# ==================================================
# GROUP TRACKING
# ==================================================

async def track_group(update, context):
    chat = update.effective_chat

    if chat and chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        register_group(chat)


async def track_bot_membership(update, context):
    event = update.my_chat_member

    if not event:
        return

    chat = event.chat

    if chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP
    ):
        if event.new_chat_member.status in (
            "member",
            "administrator"
        ):
            register_group(chat)


# ==================================================
# HELP AND START
# ==================================================

async def start(update, context):
    message = update.effective_message
    chat = update.effective_chat
    if chat.type == ChatType.PRIVATE:
        user_is_registered_admin = False
        for group_id in data["registry"]:
            if await is_group_admin(context, int(group_id), update.effective_user.id):
                user_is_registered_admin = True
                break
        if user_is_registered_admin:
            await message.reply_text(
                "🛡 GROUP PROTECTOR BOT ACTIVE!\n\n"
                "আপনার পরিচালিত গ্রুপের কন্ট্রোল প্যানেল খুলতে নিচের মেনু ব্যবহার করুন।",
                reply_markup=main_keyboard()
            )
        else:
            await message.reply_text(
                "🛡 Group Protector সক্রিয় আছে।\n"
                "কন্ট্রোল প্যানেল শুধু নিবন্ধিত গ্রুপ অ্যাডমিনদের জন্য।"
            )
    else:
        # Remove any old reply keyboard left behind by earlier bot versions.
        # The admin keyboard is only ever sent in private chat.
        await message.reply_text(
            "🛡 Group Protector সক্রিয় আছে।\n"
            "গ্রুপ অ্যাডমিনরা ব্যক্তিগত ইনবক্সে /start দিয়ে কন্ট্রোল প্যানেল খুলুন।",
            reply_markup=ReplyKeyboardRemove()
        )


async def help_command(update, context):
    text = (
        "🤖 GROUP PROTECTOR HELP\n\n"
        "/start - Main Menu (Private Chat)\n"
        "/panel - Admin Panel\n"
        "/setchannel @username - Verification Channel\n"
        "/status - Bot Status\n"
        "/linkguard on/off\n"
        "/scamguard on/off\n"
        "/welcome on/off\n"
        "/mute USER_ID [duration] [reason]\n"
        "/unmute USER_ID\n"
        "/ban USER_ID [reason]\n"
        "/unban USER_ID\n"
        "/help"
    )
    if update.effective_chat.type == ChatType.PRIVATE:
        allowed = False
        for group_id in data["registry"]:
            if await is_group_admin(context, int(group_id), update.effective_user.id):
                allowed = True
                break
        await update.effective_message.reply_text(
            text, reply_markup=main_keyboard() if allowed else None
        )
    else:
        await update.effective_message.reply_text(
            text, reply_markup=ReplyKeyboardRemove()
        )


# ==================================================
# ERROR HANDLER
# ==================================================

async def error_handler(update, context):
    logger.error(
        "Update error: %s",
        context.error,
        exc_info=context.error
    )


# ==================================================
# BOT START
# ==================================================

def build_telegram_application():

    if not BOT_TOKEN:
        raise RuntimeError("Set BOT_TOKEN as an environment variable before starting the bot.")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .build()
    )

    # Track groups
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS,
            track_group
        ),
        group=-2
    )

    app.add_handler(
        ChatMemberHandler(
            track_bot_membership,
            ChatMemberHandler.MY_CHAT_MEMBER
        ),
        group=-2
    )

    # Commands
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("setchannel", setchannel))
    app.add_handler(CommandHandler("status", status_menu))
    app.add_handler(CommandHandler("linkguard", linkguard))
    app.add_handler(CommandHandler("scamguard", scamguard))
    app.add_handler(CommandHandler("welcome", welcome_command))
    app.add_handler(CommandHandler("mute", mute_user))
    app.add_handler(CommandHandler("unmute", unmute_user))
    app.add_handler(CommandHandler("ban", ban_user))
    app.add_handler(CommandHandler("unban", unban_user))
    app.add_handler(CommandHandler("help", help_command))

    # Panel and user action buttons
    app.add_handler(
        CallbackQueryHandler(
            panel_callback,
            pattern=(
                r"^(pick:-?\d+|setchannel|setjoinlink|toggle_link|"
                r"toggle_scam|toggle_welcome|show_status|"
                r"show_help|refresh_panel|unmute\|-?\d+\|\d+|"
                r"unban\|-?\d+\|\d+)$"
            )
        )
    )

    # Channel membership updates.
    # The bot must be an administrator in the channel.
    app.add_handler(
        ChatMemberHandler(
            channel_membership_update,
            ChatMemberHandler.CHAT_MEMBER
        ),
        group=0
    )

    # Channel setup and Reply Keyboard
    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            text_router
        ),
        group=0
    )

    # New members and subscription restriction
    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            welcome_new_member
        ),
        group=2
    )

    # Link and scam moderation
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS
            & (filters.TEXT | filters.CAPTION),
            moderate_message
        ),
        group=3
    )

    app.add_error_handler(error_handler)

    logger.info("GROUP PROTECTOR BOT HANDLERS READY")
    return app


async def health(request):
    return web.json_response({"status": "ok", "service": "Group Protector"})


async def telegram_webhook(request):
    server = request.app
    expected_secret = server["webhook_secret"]
    supplied_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not expected_secret or supplied_secret != expected_secret:
        raise web.HTTPUnauthorized(text="Invalid webhook secret")
    try:
        payload = await request.json()
        update = Update.de_json(payload, server["telegram_app"].bot)
        await server["telegram_app"].update_queue.put(update)
        return web.json_response({"ok": True})
    except Exception:
        logger.exception("Could not process incoming Telegram webhook")
        raise web.HTTPBadRequest(text="Invalid update")


async def on_startup(server):
    telegram_app = server["telegram_app"]
    await telegram_app.initialize()
    # Validate token once at startup and log the bot identity clearly.
    me = await telegram_app.bot.get_me()
    logger.info("Telegram authentication successful for @%s (%s)", me.username, me.id)
    await telegram_app.start()
    webhook_url = os.environ.get("WEBHOOK_URL", "").rstrip("/")
    if not webhook_url.startswith("https://"):
        raise RuntimeError("Set WEBHOOK_URL to your public HTTPS Render URL.")
    await telegram_app.bot.set_webhook(
        url=f"{webhook_url}/telegram",
        secret_token=server["webhook_secret"],
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=False,
    )
    logger.info("GROUP PROTECTOR WEBHOOK ACTIVE at %s/telegram", webhook_url)


async def on_cleanup(server):
    telegram_app = server["telegram_app"]
    await telegram_app.stop()
    await telegram_app.shutdown()


def main():
    secret = os.environ.get("WEBHOOK_SECRET", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", secret):
        raise RuntimeError("Set WEBHOOK_SECRET (32-256 letters/numbers/_/-).")
    telegram_app = build_telegram_application()
    server = web.Application(client_max_size=1024 * 1024)
    server["telegram_app"] = telegram_app
    server["webhook_secret"] = secret
    server.router.add_get("/", health)
    server.router.add_get("/health", health)
    server.router.add_post("/telegram", telegram_webhook)
    server.on_startup.append(on_startup)
    server.on_cleanup.append(on_cleanup)
    port = int(os.environ.get("PORT", "10000"))
    web.run_app(server, host="0.0.0.0", port=port, access_log=logger)


if __name__ == "__main__":
    main()
