#!/usr/bin/env python3
"""
Middleware & shared helpers for AutoDubSub Bot.

- auth_required: decorator that gates handlers behind the whitelist check.
- safe_edit_message: helper to safely edit a Telegram message with truncation.
"""
import os
import sys
import logging
from functools import wraps
from typing import Optional

from telegram import Update
from telegram.ext import ContextTypes

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

try:
    from storage import is_authorized
    from approve import get_or_create_pairing_code, build_unauthorized_message
except ImportError:
    from .storage import is_authorized
    from .approve import get_or_create_pairing_code, build_unauthorized_message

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


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

async def safe_edit_message(msg, text: str, parse_mode: Optional[str] = None, reply_markup=None):
    """Safely edit a Telegram message, truncating if over 3800 chars."""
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
