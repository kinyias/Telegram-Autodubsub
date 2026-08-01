#!/usr/bin/env python3
"""
AutoDubSub Telegram Bot — application entry & handler registration.

This module is intentionally kept thin: it only sets up the Application,
registers all handlers, and runs polling. Business logic lives in:
  - src/middleware.py       (auth, helpers)
  - src/handlers/config_handler.py  (config UI & callbacks)
  - src/handlers/video_handler.py   (video processing)
"""
import os
import sys
import logging

from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
)

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

try:
    from config_manager import load_env_file
    from approve import approve_command, revoke_command
    from handlers.config_handler import start_command, config_command, callback_query_handler
    from handlers.video_handler import handle_video_message, handle_text_message, handle_video_format_choice
except ImportError:
    from .config_manager import load_env_file
    from .approve import approve_command, revoke_command
    from .handlers.config_handler import start_command, config_command, callback_query_handler
    from .handlers.video_handler import handle_video_message, handle_text_message, handle_video_format_choice

load_env_file()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO
)
logger = logging.getLogger("AutoDubSubBot")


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

    # --- Command handlers ---
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("menu", config_command))
    app.add_handler(CommandHandler("config", config_command))
    app.add_handler(CommandHandler("approve", approve_command))
    app.add_handler(CommandHandler("revoke", revoke_command))

    # --- Callback query handlers (specific patterns first) ---
    app.add_handler(CallbackQueryHandler(handle_video_format_choice, pattern=r"^(vfmt|vcancel)_"))
    app.add_handler(CallbackQueryHandler(callback_query_handler))

    # --- Message handlers ---
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO, handle_video_message))
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_text_message))

    print("✅ Telegram Bot đã sẵn sàng nhận tin nhắn!")
    app.run_polling()


if __name__ == "__main__":
    main()