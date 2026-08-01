#!/usr/bin/env python3
"""
Config handler for AutoDubSub Bot.

Handles:
- Config UI keyboard & text builders (build_config_keyboard, build_voice_keyboard, etc.)
- /start and /config command handlers
- Inline callback query handler for the config panel
"""
import os
import sys
import logging

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import ContextTypes

# Ensure src directory is in path so sibling modules can be imported
_HANDLERS_DIR = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR = os.path.dirname(_HANDLERS_DIR)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

try:
    from config_manager import (
        load_all_configs,
        load_stt_engine,
        save_stt_engine,
        load_tts_engine,
        save_tts_engine,
        load_render_config,
        save_render_config,
        load_voice_config,
        save_voice_config,
        load_voices_by_engine,
    )
    from middleware import auth_required
except ImportError:
    from ..config_manager import (
        load_all_configs,
        load_stt_engine,
        save_stt_engine,
        load_tts_engine,
        save_tts_engine,
        load_render_config,
        save_render_config,
        load_voice_config,
        save_voice_config,
        load_voices_by_engine,
    )
    from ..middleware import auth_required

logger = logging.getLogger("AutoDubSubBot")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Keyboard & text builders
# ---------------------------------------------------------------------------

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
        f"🎙️ *STT Engine*: `{stt_engine}` (Ngôn ngữ: `{stt_cfg.get('stt_lang', 'zh')}`)\\n"
        f"🔊 *TTS Engine*: `{tts_engine}` (Giọng: `{voice_display}`)\\n"
        f"⚡ *Tốc độ Audio*: `{speed_cfg.get('audio_speed', 1.0)}x`\\n"
        f"💧 *Blur Sub Gốc*: `{'Bật' if render_cfg.get('do_blur_orig', True) else 'Tắt'}`\\n"
        f"🎵 *Audio Mode*: `{render_cfg.get('audio_mode', 'duck')}`\\n"
        f"📝 *Sub Mode*: `{render_cfg.get('sub_mode', 'hardsub')}`\\n"
        f"🎨 *Màu Sub*: `{render_cfg.get('sub_color', 'Vàng (Yellow)')}`\\n"
        "------------------------------------\n"
        "💡 *Hướng dẫn sử dụng*:\\n"
        "- Bấm các nút bên dưới để bật/tắt hoặc đổi cấu hình (tự động lưu vào JSON).\\n"
        "- Gửi **Link chia sẻ Video (Douyin, TikTok, YouTube, ...)** vào chat để bắt đầu lồng tiếng & phụ đề tự động!\\n"
    )
    return text


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Callback query handler (config panel)
# ---------------------------------------------------------------------------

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
