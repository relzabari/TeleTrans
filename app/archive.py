import asyncio
import logging
import os
from typing import Any

from app.translation_glossary import apply_glossary

logger = logging.getLogger(__name__)


class MessageArchive:
    def __init__(self, client: Any, *, glossary_enabled: bool = False) -> None:
        self.client = client
        self.glossary_enabled = glossary_enabled

    @classmethod
    def from_environment(cls, url: str | None, key: str | None):
        if os.getenv("MESSAGE_ARCHIVE_ENABLED", "").strip().lower() != "true":
            return None
        try:
            if not url or not key:
                raise ValueError("Missing Supabase configuration")
            from supabase import ClientOptions, create_client

            return cls(
                create_client(url, key, options=ClientOptions(postgrest_client_timeout=3)),
                glossary_enabled=os.getenv("ARCHIVE_GLOSSARY_ENABLED", "").strip().lower() == "true",
            )
        except Exception as exc:
            logger.warning("Message archive unavailable at startup (%s)", type(exc).__name__)
            return None

    async def save(self, event: Any, text: str, status: str,
                   translation: str | None = None, matches=()) -> None:
        chat_id = getattr(event, "chat_id", None)
        message_id = getattr(event, "id", None)
        try:
            if chat_id is None or message_id is None:
                raise ValueError("Missing source identity")
            sent_at = getattr(event, "date", None)
            media = getattr(event, "media", None)
            row = {
                "source_chat_id": chat_id,
                "source_message_id": message_id,
                "sent_at": sent_at.isoformat() if sent_at else None,
                "reply_to_message_id": getattr(event, "reply_to_msg_id", None),
                "media_type": type(media).__name__ if media is not None else None,
                "original_text": text,
                "translated_text": translation,
                "translation_status": status,
                "matched_keywords": list(matches),
            }
            await asyncio.wait_for(asyncio.to_thread(self._upsert, row), timeout=4)
        except Exception as exc:
            logger.warning(
                "Message archive write failed for chat %s message %s (%s); "
                "continuing Telegram processing; archive may have a gap",
                chat_id, message_id, type(exc).__name__,
            )

    def _upsert(self, row: dict) -> None:
        options = {}
        if self.glossary_enabled:
            if row["translation_status"] == "translated" and row["translated_text"]:
                row = {**row, "translated_text": apply_glossary(
                    row["original_text"], row["translated_text"]
                )}
            options["ignore_duplicates"] = True
        self.client.table("message_archive").upsert(
            row, on_conflict="source_chat_id,source_message_id", **options
        ).execute()
