"""
approve.py — Pairing code generation and /approve command handler.

Flow:
  1. An unauthorized user messages the bot.
  2. bot.py calls ``get_or_create_pairing_code(user_id)`` and replies with it.
  3. The admin sends ``/approve <CODE>`` in any chat.
  4. ``approve_command`` validates the code, whitelists the user, and notifies
     both the admin and the newly approved user.
"""

import secrets
import string
import logging

from telegram import Update
from telegram.ext import ContextTypes

try:
    from storage import (
        get_admin_id,
        is_authorized,
        add_to_whitelist,
        store_pending_code,
        get_pending_code_for_user,
        get_user_by_code,
        remove_pending_code,
    )
except ImportError:
    from .storage import (
        get_admin_id,
        is_authorized,
        add_to_whitelist,
        store_pending_code,
        get_pending_code_for_user,
        get_user_by_code,
        remove_pending_code,
    )

logger = logging.getLogger(__name__)

_CODE_LENGTH = 8
_CODE_ALPHABET = string.ascii_uppercase + string.digits  # e.g. "A3FX9KQT"


# ---------------------------------------------------------------------------
# Code generation
# ---------------------------------------------------------------------------

def _generate_code() -> str:
    """Generate a cryptographically random pairing code."""
    return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(_CODE_LENGTH))


def get_or_create_pairing_code(user_id: int) -> str:
    """
    Return the existing pairing code for ``user_id``, or generate and store
    a new one. This ensures the same code is shown to the user on repeated
    messages before they are approved.
    """
    existing = get_pending_code_for_user(user_id)
    if existing:
        return existing

    code = _generate_code()
    store_pending_code(user_id, code)
    logger.info(f"[approve] Generated pairing code '{code}' for user {user_id}.")
    return code


def build_unauthorized_message(code: str) -> str:
    """Build the reply shown to an unauthorized user."""
    return (
        "🔒 *Bạn chưa được cấp quyền sử dụng bot này.*\n\n"
        "Vui lòng liên hệ quản trị viên và cung cấp mã ghép nối dưới đây:\n\n"
        f"🔑 *Mã ghép nối của bạn:*\n"
        f"`{code}`\n\n"
        "Sau khi được duyệt, bạn có thể sử dụng đầy đủ các chức năng của bot."
    )


# ---------------------------------------------------------------------------
# /approve command handler
# ---------------------------------------------------------------------------

async def approve_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /approve <CODE>

    Admin-only. Approves the user associated with the given pairing code.
    """
    sender_id = update.effective_user.id
    admin_id = get_admin_id()

    # --- Guard: only admin may approve ---
    if admin_id is None:
        await update.message.reply_text(
            "⚠️ Chưa cấu hình ADMIN_TELEGRAM_ID trong file .env.\n"
            "Vui lòng thêm `ADMIN_TELEGRAM_ID=<your_telegram_id>` và khởi động lại bot.",
            parse_mode="Markdown",
        )
        return

    if sender_id != admin_id:
        await update.message.reply_text("❌ Chỉ quản trị viên mới có thể sử dụng lệnh này.")
        return

    # --- Validate arguments ---
    if not context.args:
        await update.message.reply_text(
            "⚠️ *Cách dùng:* `/approve <MÃ_GHÉP_NỐI>`\n\n"
            "Ví dụ: `/approve A3FX9KQT`",
            parse_mode="Markdown",
        )
        return

    code = context.args[0].strip().upper()
    target_user_id = get_user_by_code(code)

    if target_user_id is None:
        await update.message.reply_text(
            f"❌ Mã `{code}` không hợp lệ hoặc đã hết hạn.",
            parse_mode="Markdown",
        )
        return

    # --- Already approved? ---
    if is_authorized(target_user_id):
        remove_pending_code(code)
        await update.message.reply_text(
            f"ℹ️ Người dùng `{target_user_id}` đã được cấp quyền trước đó.",
            parse_mode="Markdown",
        )
        return

    # --- Approve ---
    add_to_whitelist(target_user_id)
    remove_pending_code(code)

    logger.info(f"[approve] Admin {sender_id} approved user {target_user_id} with code '{code}'.")

    # Notify admin
    await update.message.reply_text(
        f"✅ Đã cấp quyền thành công cho người dùng `{target_user_id}`!",
        parse_mode="Markdown",
    )

    # Notify the approved user
    try:
        await context.bot.send_message(
            chat_id=target_user_id,
            text=(
                "🎉 *Yêu cầu của bạn đã được chấp thuận!*\n\n"
                "Bạn đã được cấp quyền sử dụng bot.\n"
                "Gửi /start để bắt đầu sử dụng."
            ),
            parse_mode="Markdown",
        )
    except Exception as e:
        logger.warning(f"[approve] Could not notify user {target_user_id}: {e}")
        await update.message.reply_text(
            f"⚠️ Không thể gửi thông báo đến người dùng `{target_user_id}` "
            f"(họ có thể chưa từng nhắn tin với bot).",
            parse_mode="Markdown",
        )


# ---------------------------------------------------------------------------
# /revoke command handler (bonus: admin can revoke access)
# ---------------------------------------------------------------------------

async def revoke_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    /revoke <USER_ID>

    Admin-only. Removes a user from the whitelist.
    """
    sender_id = update.effective_user.id
    admin_id = get_admin_id()

    if admin_id is None or sender_id != admin_id:
        await update.message.reply_text("❌ Chỉ quản trị viên mới có thể sử dụng lệnh này.")
        return

    if not context.args:
        await update.message.reply_text(
            "⚠️ *Cách dùng:* `/revoke <USER_ID>`\n\nVí dụ: `/revoke 123456789`",
            parse_mode="Markdown",
        )
        return

    arg = context.args[0].strip()
    if not arg.isdigit():
        await update.message.reply_text("❌ USER_ID phải là một số nguyên hợp lệ.")
        return

    target_id = int(arg)

    try:
        from storage import remove_from_whitelist
    except ImportError:
        from .storage import remove_from_whitelist

    removed = remove_from_whitelist(target_id)
    if removed:
        await update.message.reply_text(
            f"✅ Đã thu hồi quyền truy cập của người dùng `{target_id}`.",
            parse_mode="Markdown",
        )
    else:
        await update.message.reply_text(
            f"ℹ️ Người dùng `{target_id}` không có trong danh sách được duyệt.",
            parse_mode="Markdown",
        )
