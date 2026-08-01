"""
storage.py — Persistent whitelist store for bot authorization.

Manages:
  - Admin ID (from ADMIN_TELEGRAM_ID env var)
  - Approved users list
  - Pending pairing codes (code -> user_id mapping)

Data is persisted to `data/whitelist.json` relative to the project root.
"""

import os
import json
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

# src/ → project root → data/
_SRC_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_SRC_DIR)
_DATA_DIR = os.path.join(_ROOT_DIR, "data")
_WHITELIST_FILE = os.path.join(_DATA_DIR, "whitelist.json")

_DEFAULT_WHITELIST: dict = {
    "approved_users": [],
    "pending_codes": {},  # code (str) -> user_id (int)
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _ensure_data_dir() -> None:
    os.makedirs(_DATA_DIR, exist_ok=True)


def load_whitelist() -> dict:
    """Load the whitelist from disk. Returns a default structure if missing."""
    _ensure_data_dir()
    if not os.path.exists(_WHITELIST_FILE):
        return dict(_DEFAULT_WHITELIST)
    try:
        with open(_WHITELIST_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Ensure all expected keys exist (forward-compatibility)
        for key, default_val in _DEFAULT_WHITELIST.items():
            data.setdefault(key, default_val)
        # Strip admin_id if it was previously persisted (migration)
        data.pop("admin_id", None)
        return data
    except Exception as e:
        logger.error(f"[storage] Failed to load whitelist: {e}")
        return dict(_DEFAULT_WHITELIST)


def save_whitelist(data: dict) -> None:
    """Persist the whitelist to disk."""
    _ensure_data_dir()
    try:
        with open(_WHITELIST_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.error(f"[storage] Failed to save whitelist: {e}")


# ---------------------------------------------------------------------------
# Admin resolution
# ---------------------------------------------------------------------------

def get_admin_id() -> int | None:
    """
    Return the admin Telegram user ID from the ``ADMIN_TELEGRAM_ID``
    environment variable **only**. The ID is never written to disk so it
    stays out of version control.
    """
    env_val = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if env_val.isdigit():
        return int(env_val)
    logger.warning(
        "[storage] ADMIN_TELEGRAM_ID is not set or invalid. "
        "Set it in your .env file."
    )
    return None


# ---------------------------------------------------------------------------
# Authorization checks
# ---------------------------------------------------------------------------

def is_authorized(user_id: int) -> bool:
    """Return True if the user is the admin or is on the approved list."""
    admin_id = get_admin_id()
    if admin_id and user_id == admin_id:
        return True
    data = load_whitelist()
    return user_id in data.get("approved_users", [])


# ---------------------------------------------------------------------------
# Whitelist management
# ---------------------------------------------------------------------------

def add_to_whitelist(user_id: int) -> None:
    """Approve a user — add them to the approved_users list."""
    data = load_whitelist()
    approved: list = data.get("approved_users", [])
    if user_id not in approved:
        approved.append(user_id)
        data["approved_users"] = approved
        save_whitelist(data)
        logger.info(f"[storage] User {user_id} added to whitelist.")


def remove_from_whitelist(user_id: int) -> bool:
    """Remove a user from the approved list. Returns True if they were present."""
    data = load_whitelist()
    approved: list = data.get("approved_users", [])
    if user_id in approved:
        approved.remove(user_id)
        data["approved_users"] = approved
        save_whitelist(data)
        logger.info(f"[storage] User {user_id} removed from whitelist.")
        return True
    return False


# ---------------------------------------------------------------------------
# Pairing code management
# ---------------------------------------------------------------------------

def store_pending_code(user_id: int, code: str) -> None:
    """Record a pairing code for an unauthorized user."""
    data = load_whitelist()
    pending: dict = data.get("pending_codes", {})
    # Remove any previous code belonging to the same user first
    data["pending_codes"] = {c: uid for c, uid in pending.items() if uid != user_id}
    data["pending_codes"][code] = user_id
    save_whitelist(data)
    logger.info(f"[storage] Pairing code '{code}' stored for user {user_id}.")


def get_pending_code_for_user(user_id: int) -> str | None:
    """Return the existing pairing code for a user, or None if none exists."""
    data = load_whitelist()
    for code, uid in data.get("pending_codes", {}).items():
        if uid == user_id:
            return code
    return None


def get_user_by_code(code: str) -> int | None:
    """Look up which user_id a pairing code belongs to."""
    data = load_whitelist()
    return data.get("pending_codes", {}).get(code)


def remove_pending_code(code: str) -> None:
    """Delete a pairing code after it has been used or expired."""
    data = load_whitelist()
    pending: dict = data.get("pending_codes", {})
    if code in pending:
        del pending[code]
        data["pending_codes"] = pending
        save_whitelist(data)
        logger.info(f"[storage] Pairing code '{code}' removed.")
