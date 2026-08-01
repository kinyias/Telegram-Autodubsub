#!/usr/bin/env python3
"""
Video handler for AutoDubSub Bot.

Handles:
- handle_video_message: reject direct video file uploads
- handle_text_message: detect video share URLs and start resolution picker
- handle_video_format_choice: process user's format/resolution selection
- process_video_pipeline: run the full dubsub worker and report results
"""
import os
import sys
import asyncio
import logging
import time
from copy import deepcopy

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
    from middleware import auth_required, safe_edit_message
except ImportError:
    from ..config_manager import (
        load_all_configs,
        get_output_dir,
    )
    from ..video_downloader import (
        is_video_share_url,
        extract_url_from_text,
        extract_video_info,
        build_format_choices,
        download_chosen_format,
        format_filesize,
    )
    from ..worker import run_unified_dubsub_worker
    from ..middleware import auth_required, safe_edit_message

logger = logging.getLogger("AutoDubSubBot")


# ---------------------------------------------------------------------------
# Keyboard builder
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Message handlers
# ---------------------------------------------------------------------------

@auth_required
async def handle_video_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "⚠️ **Bot hiện không nhận file video truyền trực tiếp từ Telegram Chat** (do giới hạn dung lượng của Telegram API).\n\n"
        "💡 **Vui lòng gửi Link chia sẻ Video (Douyin, TikTok, YouTube, ...)** trực tiếp vào chat để Bot tự động tải video gốc về xử lý!",
        parse_mode="Markdown"
    )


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


# ---------------------------------------------------------------------------
# Video processing pipeline
# ---------------------------------------------------------------------------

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
