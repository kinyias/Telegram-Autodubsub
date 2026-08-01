#!/usr/bin/env python3
import os
import sys
import asyncio
import logging
import re
import time
from functools import wraps
from typing import Optional

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from copy import deepcopy

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

try:
    from config_manager import (
        load_all_configs,
        load_stt_engine,
        save_stt_engine,
        load_tts_engine,
        save_tts_engine,
        load_render_config,
        save_render_config,
        load_speed_config,
        load_stt_config,
        load_voice_config,
        save_voice_config,
        load_voices_by_engine,
        load_translator_config,
        load_env_file,
        get_output_dir,
    )
    from video_downloader import (
        is_video_share_url,
        extract_url_from_text,
        extract_video_info,
        build_format_choices,
        download_chosen_format,
        format_filesize,
    )
    from worker import run_unified_dubsub_worker
    from storage import is_authorized
    from approve import get_or_create_pairing_code, build_unauthorized_message, approve_command, revoke_command
except ImportError:
    from .config_manager import (
        load_all_configs,
        load_stt_engine,
        save_stt_engine,
        load_tts_engine,
        save_tts_engine,
        load_render_config,
        save_render_config,
        load_speed_config,
        load_stt_config,
        load_voice_config,
        save_voice_config,
        load_voices_by_engine,
        load_translator_config,
        load_env_file,
        get_output_dir,
    )
    from .video_downloader import (
        is_video_share_url,
        extract_url_from_text,
        extract_video_info,
        build_format_choices,
        download_chosen_format,
        format_filesize,
    )
    from .worker import run_unified_dubsub_worker
    from .storage import is_authorized
    from .approve import get_or_create_pairing_code, build_unauthorized_message, approve_command, revoke_command

load_env_file()






# Set up logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger("AutoDubSubBot")


# ---------------------------------------------------------------------------
# Authorization middleware
# ---------------------------------------------------------------------------

def auth_required(handler):
    """
    Decorator that gates a handler behind the whitelist check.

    - If the user is authorized (admin or whitelisted) → handler runs normally.
    - Otherwise → the user receives their pairing code and the handler is
      silently skipped.
    """
    @wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        user = update.effective_user
        if user is None:
            return  # Ignore anonymous updates

        if is_authorized(user.id):
            return await handler(update, context, *args, **kwargs)

        # Unauthorized — send pairing code
        code = get_or_create_pairing_code(user.id)
        reply_text = build_unauthorized_message(code)
        logger.info(
            f"[auth] Unauthorized access attempt by user {user.id} "
            f"(@{user.username or 'N/A'}). Code: {code}"
        )

        # Try to reply to a message; fall back to sending a new message
        try:
            if update.message:
                await update.message.reply_text(reply_text, parse_mode="Markdown")
            elif update.callback_query:
                await update.callback_query.answer()
                await update.callback_query.message.reply_text(reply_text, parse_mode="Markdown")
        except Exception as e:
            logger.warning(f"[auth] Could not send pairing code to {user.id}: {e}")

    return wrapper


async def safe_edit_message(msg, text: str, parse_mode: Optional[str] = None, reply_markup=None):
    if len(text) > 3800:
        text = text[:3800] + "\n... [nội dung quá dài đã được cắt bớt]"
    try:
        if reply_markup:
            return await msg.edit_text(text, parse_mode=parse_mode, reply_markup=reply_markup)
        return await msg.edit_text(text, parse_mode=parse_mode)
    except Exception as e:
        if "Message is not modified" in str(e):
            return
        try:
            if reply_markup:
                return await msg.edit_text(text, reply_markup=reply_markup)
            return await msg.edit_text(text)
        except Exception as inner_e:
            logger.warning(f"safe_edit_message failed: {inner_e}")


SUB_COLORS = [
    "Vàng (Yellow)",
    "Trắng (White)",
    "Xanh Lam (Cyan)",
    "Xanh Lá (Green)",
    "Xanh Dương (Blue)",
    "Đỏ (Red)",
    "Đen (Black)",
]

AUDIO_MODES = [
    ("duck", "Duck (Dìm nhạc gốc)"),
    ("mute", "Mute (Tắt nhạc gốc)"),
    ("mix", "Mix (Trộn nhạc gốc)"),
]

SUB_MODES = [
    ("hardsub", "Hardsub (Gắn cứng)"),
    ("softsub", "Softsub (Gắn mềm)"),
    ("none", "None (Không sub)"),
]


VOICES_PER_PAGE = 6


def build_config_keyboard() -> InlineKeyboardMarkup:
    stt_engine = load_stt_engine()
    tts_engine = load_tts_engine()
    render_cfg = load_render_config()
    voice_cfg = load_voice_config()

    stt_label = "⚡ STT: Faster Whisper" if stt_engine == "faster_whisper" else "🗣️ STT: CapCut STT"
    tts_label = "🔊 TTS: CapCut TTS" if tts_engine == "capcut" else "🗣️ TTS: vieNeuTTS"

    if tts_engine == "capcut":
        voice_name = voice_cfg.get("display_name") or voice_cfg.get("voice_type") or "Cô Gái Hoạt Ngôn"
    else:
        voice_name = voice_cfg.get("display_name") or voice_cfg.get("voice") or "Phạm Tuyên"
    voice_label = f"🎙️ Giọng: {voice_name}"

    blur_status = "✅ Bật" if render_cfg.get("do_blur_orig", True) else "❌ Tắt"
    blur_label = f"💧 Blur Sub: {blur_status}"

    curr_audio_mode = render_cfg.get("audio_mode", "duck")
    audio_mode_label = f"🎵 Audio: {curr_audio_mode.upper()}"

    curr_sub_mode = render_cfg.get("sub_mode", "hardsub")
    sub_mode_label = f"📝 Sub: {curr_sub_mode.upper()}"

    curr_color = render_cfg.get("sub_color", "Vàng (Yellow)")
    color_label = f"🎨 Màu Sub: {curr_color.split(' ')[0]}"

    keyboard = [
        [
            InlineKeyboardButton(stt_label, callback_data="toggle_stt"),
            InlineKeyboardButton(tts_label, callback_data="toggle_tts"),
        ],
        [
            InlineKeyboardButton(voice_label, callback_data="open_voice_menu"),
            InlineKeyboardButton(blur_label, callback_data="toggle_blur"),
        ],
        [
            InlineKeyboardButton(audio_mode_label, callback_data="cycle_audio_mode"),
            InlineKeyboardButton(sub_mode_label, callback_data="cycle_sub_mode"),
        ],
        [
            InlineKeyboardButton(color_label, callback_data="cycle_sub_color"),
        ],
        [
            InlineKeyboardButton("🔄 Reset Mặc Định", callback_data="reset_config"),
            InlineKeyboardButton("❌ Đóng Menu", callback_data="close_menu"),
        ]
    ]
    return InlineKeyboardMarkup(keyboard)


def build_voice_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    tts_engine = load_tts_engine()
    voices = load_voices_by_engine(tts_engine)
    voice_cfg = load_voice_config()

    if tts_engine == "capcut":
        curr_id = voice_cfg.get("voice_type") or voice_cfg.get("display_name")
    else:
        curr_id = voice_cfg.get("voice_id") or voice_cfg.get("voice") or voice_cfg.get("display_name")

    total_voices = len(voices)
    total_pages = max(1, (total_voices + VOICES_PER_PAGE - 1) // VOICES_PER_PAGE)
    page = max(0, min(page, total_pages - 1))

    start_idx = page * VOICES_PER_PAGE
    page_voices = voices[start_idx : start_idx + VOICES_PER_PAGE]

    keyboard = []
    row = []
    for idx_in_page, v in enumerate(page_voices):
        global_idx = start_idx + idx_in_page
        if tts_engine == "capcut":
            v_id = v.get("voice_type") or v.get("display_name")
            display_name = v.get("display_name") or v.get("voice_type")
        else:
            v_id = v.get("voice_id") or v.get("voice") or v.get("display_name")
            display_name = v.get("display_name") or v.get("voice") or v_id

        is_selected = (v_id == curr_id or display_name == curr_id)
        prefix = "✅ " if is_selected else ""
        btn_text = f"{prefix}{display_name}"

        row.append(InlineKeyboardButton(btn_text, callback_data=f"vsel_{global_idx}_{page}"))
        if len(row) == 2:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    nav_row = []
    if page > 0:
        nav_row.append(InlineKeyboardButton("⬅️ Trước", callback_data=f"vmenu_{page - 1}"))
    else:
        nav_row.append(InlineKeyboardButton(" 🚫 ", callback_data="noop"))

    nav_row.append(InlineKeyboardButton(f"📄 {page + 1}/{total_pages}", callback_data="noop"))

    if page < total_pages - 1:
        nav_row.append(InlineKeyboardButton("Sau ➡️", callback_data=f"vmenu_{page + 1}"))
    else:
        nav_row.append(InlineKeyboardButton(" 🚫 ", callback_data="noop"))

    keyboard.append(nav_row)
    keyboard.append([InlineKeyboardButton("🔙 Quay lại Menu Chính", callback_data="main_menu")])

    return InlineKeyboardMarkup(keyboard)


def get_voice_menu_text(page: int = 0) -> str:
    tts_engine = load_tts_engine()
    voice_cfg = load_voice_config()
    engine_label = "CapCut TTS" if tts_engine == "capcut" else "vieNeuTTS"

    if tts_engine == "capcut":
        curr_name = voice_cfg.get("display_name") or voice_cfg.get("voice_type") or "Mặc định"
    else:
        curr_name = voice_cfg.get("display_name") or voice_cfg.get("voice") or "Mặc định"

    return (
        f"🎙️ *DANH SÁCH GIỌNG ĐỌC ({engine_label})*\n"
        "------------------------------------\n"
        f"📌 *Giọng đang chọn*: `{curr_name}`\n\n"
        "💡 *Bấm chọn 1 giọng bên dưới để áp dụng:* "
    )


def get_status_text() -> str:
    all_cfgs = load_all_configs()
    stt_engine = all_cfgs.get("stt_engine", "faster_whisper")
    tts_engine = all_cfgs.get("tts_engine", "capcut")
    speed_cfg = all_cfgs.get("speed", {})
    stt_cfg = all_cfgs.get("stt", {})
    render_cfg = all_cfgs.get("render", {})
    voice_cfg = all_cfgs.get("voice", {})

    if tts_engine == "capcut":
        voice_display = voice_cfg.get("display_name") or voice_cfg.get("voice_type") or "Cô Gái Hoạt Ngôn"
    else:
        voice_display = voice_cfg.get("display_name") or voice_cfg.get("voice") or "Phạm Tuyên"

    text = (
        "🤖 *TELEGRAM AUTODUBSUB BOT*\n"
        "------------------------------------\n"
        f"🎙️ *STT Engine*: `{stt_engine}` (Ngôn ngữ: `{stt_cfg.get('stt_lang', 'zh')}`)\n"
        f"🔊 *TTS Engine*: `{tts_engine}` (Giọng: `{voice_display}`)\n"
        f"⚡ *Tốc độ Audio*: `{speed_cfg.get('audio_speed', 1.0)}x`\n"
        f"💧 *Blur Sub Gốc*: `{'Bật' if render_cfg.get('do_blur_orig', True) else 'Tắt'}`\n"
        f"🎵 *Audio Mode*: `{render_cfg.get('audio_mode', 'duck')}`\n"
        f"📝 *Sub Mode*: `{render_cfg.get('sub_mode', 'hardsub')}`\n"
        f"🎨 *Màu Sub*: `{render_cfg.get('sub_color', 'Vàng (Yellow)')}`\n"
        "------------------------------------\n"
        "💡 *Hướng dẫn sử dụng*:\n"
        "- Bấm các nút bên dưới để bật/tắt hoặc đổi cấu hình (tự động lưu vào JSON).\n"
        "- Gửi **Link chia sẻ Video (Douyin, TikTok, YouTube, ...)** vào chat để bắt đầu lồng tiếng & phụ đề tự động!\n"
    )
    return text


@auth_required
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        get_status_text(),
        parse_mode="Markdown",
        reply_markup=build_config_keyboard()
    )


@auth_required
async def config_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        get_status_text(),
        parse_mode="Markdown",
        reply_markup=build_config_keyboard()
    )


@auth_required
async def callback_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception as e:
        logger.warning(f"Could not answer callback query: {e}")

    data = query.data
    render_cfg = load_render_config()

    try:
        if data == "noop":
            return

        elif data == "main_menu":
            await query.edit_message_text(
                get_status_text(),
                parse_mode="Markdown",
                reply_markup=build_config_keyboard()
            )
            return

        elif data == "open_voice_menu" or data.startswith("vmenu_"):
            page = int(data.split("_")[1]) if "_" in data and data.split("_")[1].isdigit() else 0
            await query.edit_message_text(
                get_voice_menu_text(page),
                parse_mode="Markdown",
                reply_markup=build_voice_keyboard(page)
            )
            return

        elif data.startswith("vsel_"):
            parts = data.split("_")
            g_idx = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
            page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0

            tts_engine = load_tts_engine()
            voices = load_voices_by_engine(tts_engine)
            if 0 <= g_idx < len(voices):
                selected = voices[g_idx]
                voice_cfg = load_voice_config()

                if tts_engine == "capcut":
                    voice_cfg["voice_type"] = selected.get("voice_type", "")
                    voice_cfg["resource_id"] = selected.get("resource_id", "")
                    voice_cfg["display_name"] = selected.get("display_name", "")
                else:
                    v_id = selected.get("voice_id") or selected.get("voice") or selected.get("display_name", "Phạm Tuyên")
                    voice_cfg["voice"] = v_id
                    voice_cfg["voice_id"] = v_id
                    voice_cfg["display_name"] = selected.get("display_name") or v_id

                save_voice_config(voice_cfg)

            await query.edit_message_text(
                get_voice_menu_text(page),
                parse_mode="Markdown",
                reply_markup=build_voice_keyboard(page)
            )
            return

        elif data == "toggle_stt":
            curr = load_stt_engine()
            new_eng = "capcut" if curr == "faster_whisper" else "faster_whisper"
            save_stt_engine(new_eng)

        elif data == "toggle_tts":
            curr = load_tts_engine()
            new_eng = "vieneu" if curr == "capcut" else "capcut"
            save_tts_engine(new_eng)

            voices = load_voices_by_engine(new_eng)
            if voices:
                first_v = voices[0]
                voice_cfg = load_voice_config()
                if new_eng == "capcut":
                    voice_cfg["voice_type"] = first_v.get("voice_type", "")
                    voice_cfg["resource_id"] = first_v.get("resource_id", "")
                    voice_cfg["display_name"] = first_v.get("display_name", "")
                else:
                    v_id = first_v.get("voice_id") or first_v.get("voice") or first_v.get("display_name", "Phạm Tuyên")
                    voice_cfg["voice"] = v_id
                    voice_cfg["voice_id"] = v_id
                    voice_cfg["display_name"] = first_v.get("display_name") or v_id
                save_voice_config(voice_cfg)

        elif data == "toggle_blur":
            render_cfg["do_blur_orig"] = not render_cfg.get("do_blur_orig", True)
            save_render_config(render_cfg)

        elif data == "cycle_audio_mode":
            modes = [m[0] for m in AUDIO_MODES]
            curr = render_cfg.get("audio_mode", "duck")
            next_idx = (modes.index(curr) + 1) % len(modes) if curr in modes else 0
            render_cfg["audio_mode"] = modes[next_idx]
            save_render_config(render_cfg)

        elif data == "cycle_sub_mode":
            modes = [m[0] for m in SUB_MODES]
            curr = render_cfg.get("sub_mode", "hardsub")
            next_idx = (modes.index(curr) + 1) % len(modes) if curr in modes else 0
            render_cfg["sub_mode"] = modes[next_idx]
            save_render_config(render_cfg)

        elif data == "cycle_sub_color":
            curr = render_cfg.get("sub_color", "Vàng (Yellow)")
            next_idx = (SUB_COLORS.index(curr) + 1) % len(SUB_COLORS) if curr in SUB_COLORS else 0
            render_cfg["sub_color"] = SUB_COLORS[next_idx]
            save_render_config(render_cfg)

        elif data == "reset_config":
            save_stt_engine("faster_whisper")
            save_tts_engine("capcut")
            render_cfg["do_blur_orig"] = True
            render_cfg["audio_mode"] = "duck"
            render_cfg["sub_mode"] = "hardsub"
            render_cfg["sub_color"] = "Vàng (Yellow)"
            save_render_config(render_cfg)

            voice_cfg = load_voice_config()
            voice_cfg["voice_type"] = "BV074_streaming"
            voice_cfg["resource_id"] = "7102355709945188865"
            voice_cfg["display_name"] = "Cô Gái Hoạt Ngôn"
            voice_cfg["voice"] = "Phạm Tuyên"
            save_voice_config(voice_cfg)

        elif data == "close_menu":
            try:
                await query.edit_message_text("✅ Đã đóng menu cấu hình.")
            except Exception:
                pass
            return

        try:
            await query.edit_message_text(
                get_status_text(),
                parse_mode="Markdown",
                reply_markup=build_config_keyboard()
            )
        except Exception as edit_err:
            logger.warning(f"Failed to edit config menu message: {edit_err}")
    except Exception as err:
        logger.error(f"Error in callback_query_handler: {err}")


@auth_required
async def handle_video_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "⚠️ **Bot hiện không nhận file video truyền trực tiếp từ Telegram Chat** (do giới hạn dung lượng của Telegram API).\n\n"
        "💡 **Vui lòng gửi Link chia sẻ Video (Douyin, TikTok, YouTube, ...)** trực tiếp vào chat để Bot tự động tải video gốc về xử lý!",
        parse_mode="Markdown"
    )


def build_resolution_keyboard(req_id: str, choices: list[dict]) -> InlineKeyboardMarkup:
    keyboard = []
    for idx, f in enumerate(choices):
        label = f.get("label") or f.get("ext") or "video"
        ext = (f.get("ext") or "").upper()
        size_txt = format_filesize(f.get("filesize"))
        kind_icon = "🎧" if f.get("type") == "audio" else "🎬"
        btn_text = f"{kind_icon} {label}"
        if ext:
            btn_text += f" ({ext})"
        if size_txt:
            btn_text += f" - {size_txt}"
        keyboard.append([
            InlineKeyboardButton(btn_text, callback_data=f"vfmt_{req_id}_{idx}")
        ])
    keyboard.append([InlineKeyboardButton("❌ Hủy", callback_data=f"vcancel_{req_id}")])
    return InlineKeyboardMarkup(keyboard)


@auth_required
async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    text = msg.text.strip()

    if is_video_share_url(text):
        url = extract_url_from_text(text)
        status_msg = await msg.reply_text("🔎 Đang lấy danh sách độ phân giải khả dụng...")
        try:
            loop = asyncio.get_running_loop()
            info = await loop.run_in_executor(None, lambda: extract_video_info(url))

            if not info:
                await status_msg.edit_text("❌ Không lấy được thông tin video từ link đã cung cấp.")
                return

            title = (info.get("title") or "video").strip()
            formats = info.get("formats", [])
            choices = build_format_choices(formats)

            if not choices:
                await status_msg.edit_text("❌ Không tìm thấy lựa chọn tải phù hợp cho link này.")
                return

            req_id = str(status_msg.message_id)
            context.user_data[f"vidchoice_{req_id}"] = {
                "url": url,
                "title": title,
                "choices": choices,
            }

            await status_msg.edit_text(
                f"🎬 *{title}*\n\n👉 Chọn độ phân giải bạn muốn tải về:",
                parse_mode="Markdown",
                reply_markup=build_resolution_keyboard(req_id, choices),
            )

        except Exception as e:
            logger.error(f"Error extracting video info: {e}", exc_info=True)
            err_text = str(e)
            if len(err_text) > 2000:
                err_text = err_text[:2000] + "\n... (xem log chi tiết)"
            await safe_edit_message(status_msg, f"❌ Lỗi xử lý video: {err_text}")
    else:
        await msg.reply_text(
            "Vui lòng gửi **Link chia sẻ Video (Douyin, TikTok, YouTube, ...)** để bắt đầu lồng tiếng & làm phụ đề.\n"
            "Dùng lệnh /config để xem và điều chỉnh cài đặt bot.",
            parse_mode="Markdown"
        )


@auth_required
async def handle_video_format_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        await query.answer()
    except Exception as e:
        logger.warning(f"Could not answer callback query: {e}")

    data = query.data
    status_msg = query.message

    if data.startswith("vcancel_"):
        req_id = data.split("_", 1)[1]
        context.user_data.pop(f"vidchoice_{req_id}", None)
        await safe_edit_message(status_msg, "🚫 Đã hủy chọn độ phân giải.")
        return

    # data format: vfmt_{req_id}_{idx}
    try:
        _, req_id, idx_str = data.split("_", 2)
        idx = int(idx_str)
    except (ValueError, IndexError):
        await safe_edit_message(status_msg, "❌ Lựa chọn không hợp lệ.")
        return

    pending = context.user_data.get(f"vidchoice_{req_id}")
    if not pending:
        await safe_edit_message(status_msg, "⚠️ Phiên lựa chọn đã hết hạn. Vui lòng gửi lại link video.")
        return

    choices = pending["choices"]
    if idx < 0 or idx >= len(choices):
        await safe_edit_message(status_msg, "❌ Lựa chọn không hợp lệ.")
        return

    chosen = choices[idx]
    download_url = chosen.get("url")
    ext = chosen.get("ext", "mp4")
    label = chosen.get("label", "video")
    title = pending["title"]

    if not download_url:
        await safe_edit_message(status_msg, "❌ Không tìm thấy link tải cho lựa chọn này.")
        return

    await safe_edit_message(status_msg, f"⏳ Đang tải video ({label})...")

    try:
        out_dir = get_output_dir()
        loop = asyncio.get_running_loop()
        video_path = await loop.run_in_executor(
            None,
            lambda: download_chosen_format(
                download_url, ext, title, output_dir=out_dir, log_callback=logger.info
            ),
        )

        if not video_path or not os.path.exists(video_path):
            await safe_edit_message(status_msg, "❌ Không thể tải video theo độ phân giải đã chọn.")
            return

        context.user_data.pop(f"vidchoice_{req_id}", None)

        await safe_edit_message(status_msg, "✅ Tải video thành công! Bắt đầu tiến trình DubSub...")
        await process_video_pipeline(status_msg, video_path, context)

    except Exception as e:
        logger.error(f"Error downloading chosen format: {e}", exc_info=True)
        err_text = str(e)
        if len(err_text) > 2000:
            err_text = err_text[:2000] + "\n... (xem log chi tiết)"
        await safe_edit_message(status_msg, f"❌ Lỗi khi tải video: {err_text}")


async def process_video_pipeline(status_msg, video_path, context):
    all_cfgs = load_all_configs()
    stt_engine = all_cfgs.get("stt_engine", "faster_whisper")
    tts_engine = all_cfgs.get("tts_engine", "capcut")
    speed_cfg = all_cfgs.get("speed", {})
    stt_cfg = all_cfgs.get("stt", {})
    trans_cfg = all_cfgs.get("translator", {})
    voice_cfg = all_cfgs.get("voice", {})
    render_cfg = all_cfgs.get("render", {})
    loop = asyncio.get_running_loop()

    last_update_time = [0]

    def log_cb(msg_str):
        logger.info(msg_str)

    def status_cb(status_str):
        now = time.time()
        if now - last_update_time[0] > 1.5:
            last_update_time[0] = now
            asyncio.run_coroutine_threadsafe(
                safe_edit_message(status_msg, f"⚙️ **Tiến trình DubSub**:\n`{status_str}`", parse_mode="Markdown"),
                loop
            )

    def worker_job():
        opts = deepcopy(render_cfg)
        if "video_speed" not in opts and "video_speed" in speed_cfg:
            opts["video_speed"] = speed_cfg["video_speed"]

        return run_unified_dubsub_worker(
            video_file=video_path,
            stt_engine=stt_engine,
            tts_engine=tts_engine,
            audio_speed=speed_cfg.get("audio_speed", 1.0),
            stt_lang=stt_cfg.get("stt_lang", "zh"),
            do_translate=trans_cfg.get("do_translate", True),
            trans_config=trans_cfg,
            voice_info=voice_cfg,
            tts_speed=voice_cfg.get("tts_speed", 1.0),
            tts_batch=voice_cfg.get("tts_batch", 100),
            ffmpeg_opts=opts,
            upload_to_storage_flag=True,
            log_callback=log_cb,
            status_callback=status_cb,
        )

    try:
        output_file, upload_res = await loop.run_in_executor(None, worker_job)

        msg_text = (
            "🎉 **Hoàn tất lồng tiếng & làm phụ đề!**\n\n"
            f"🎙️ **STT**: `{stt_engine}` | 🔊 **TTS**: `{tts_engine}` (Tốc độ: `{speed_cfg.get('audio_speed', 1.0)}x`)\n"
            f"🎨 **Màu Sub**: `{render_cfg.get('sub_color')}` | 🎵 **Audio Mode**: `{render_cfg.get('audio_mode')}`\n"
        )

        if upload_res and upload_res.get("url"):
            file_id = upload_res.get("id") or upload_res["url"].rstrip("/").split("/")[-1]
            iframe_code = (
                f'<iframe\n'
                f'  src="https://storage.to/{file_id}"\n'
                f'  style="width:100%; aspect-ratio:16/9; border:0; border-radius:12px;"\n'
                f'  allow="autoplay; fullscreen"\n'
                f'  allowfullscreen>\n'
                f'</iframe>'
            )
            msg_text += (
                f"\n🌐 **Link xem & tải video**: {upload_res['url']}\n\n"
                f"📺 **Mã nhúng iframe**:\n```html\n{iframe_code}\n```"
            )
        elif output_file:
            msg_text += f"\n📁 **File video tại local**: `{output_file}`"

        await safe_edit_message(status_msg, msg_text, parse_mode="Markdown")

    except Exception as e:
        logger.error(f"Pipeline error: {e}", exc_info=True)
        err_text = str(e)
        if len(err_text) > 2000:
            err_text = err_text[:2000] + "\n... (xem log chi tiết)"
        await safe_edit_message(status_msg, f"❌ Tiến trình DubSub thất bại: {err_text}")


def main():
    load_env_file()
    token = os.getenv("TELEGRAM_BOT_TOKEN")

    if not token:
        print("[ERROR] Chưa cấu hình TELEGRAM_BOT_TOKEN trong file .env!")
        print("Vui lòng dán TELEGRAM_BOT_TOKEN vào file .env.")
        sys.exit(1)



    print("🚀 Bắt đầu khởi chạy AutoDubSub Telegram Bot...")
    app = (
        ApplicationBuilder()
        .token(token)
        .read_timeout(30)
        .write_timeout(30)
        .connect_timeout(30)
        .pool_timeout(30)
        .build()
    )

    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("menu", config_command))
    app.add_handler(CommandHandler("config", config_command))
    app.add_handler(CommandHandler("approve", approve_command))
    app.add_handler(CommandHandler("revoke", revoke_command))
    app.add_handler(CallbackQueryHandler(handle_video_format_choice, pattern=r"^(vfmt|vcancel)_"))
    app.add_handler(CallbackQueryHandler(callback_query_handler))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video_message))
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_text_message))

    print("✅ Telegram Bot đã sẵn sàng nhận tin nhắn!")
    app.run_polling()


if __name__ == "__main__":
    main()