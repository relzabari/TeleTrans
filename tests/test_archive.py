import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from app.archive import MessageArchive


class MessageArchiveTests(unittest.IsolatedAsyncioTestCase):
    async def test_glossary_applies_only_to_new_archive_rows_when_enabled(self):
        client = Mock()
        rows = {}

        def upsert(row, *, on_conflict, ignore_duplicates=False):
            self.assertEqual(on_conflict, "source_chat_id,source_message_id")
            key = (row["source_chat_id"], row["source_message_id"])
            if not ignore_duplicates or key not in rows:
                rows[key] = row
            return Mock()

        client.table.return_value.upsert.side_effect = upsert
        original, baseline = "عاجل| خبر", "שבירה| חדשות"
        old = SimpleNamespace(chat_id=-10042, id=5)
        new = SimpleNamespace(chat_id=-10042, id=6)
        await MessageArchive(client).save(old, original, "translated", baseline)
        enabled = MessageArchive(client, glossary_enabled=True)
        await enabled.save(old, original, "translated", baseline)
        await enabled.save(new, original, "translated", baseline)
        self.assertEqual(rows[-10042, 5]["translated_text"], baseline)
        self.assertEqual(rows[-10042, 6]["translated_text"], "דחוף | חדשות")

    async def test_glossary_does_not_change_telegram_text_or_keyword_matching(self):
        from app.telegram_client import process_message

        db = Mock()
        event = SimpleNamespace(chat_id=-10042, id=5, raw_text="عاجل| خبر",
                                get_chat=AsyncMock(return_value=SimpleNamespace(title="source")))
        config = SimpleNamespace(destination="normal", important_destination="important",
                                 important_keywords=["דחוף"])
        with (
            patch("app.telegram_client.is_arabic_text", return_value=True),
            patch("app.telegram_client.translate_with_retry",
                  AsyncMock(side_effect=["שבירה| חדשות", "מקור"])),
            patch("app.telegram_client.send_text_chunks", new_callable=AsyncMock) as send,
        ):
            await process_message(Mock(), config, event, archive=MessageArchive(db, glossary_enabled=True))
        send.assert_awaited_once()
        self.assertIn("שבירה| חדשות", send.await_args.args[2])
        row = db.table.return_value.upsert.call_args.args[0]
        self.assertEqual(row["translated_text"], "דחוף | חדשות")
        self.assertEqual(row["matched_keywords"], [])

    def test_enabled_archive_constructs_real_sync_client_without_network(self):
        from supabase import Client

        with (
            patch.dict(os.environ, {"MESSAGE_ARCHIVE_ENABLED": "true"}, clear=True),
            patch("httpx.Client.send", side_effect=AssertionError("Unexpected network request")) as send,
        ):
            archive = MessageArchive.from_environment("https://example.invalid", "dummy")

        self.assertIsNotNone(archive)
        self.assertIsInstance(archive.client, Client)
        self.assertEqual(archive.client.options.postgrest_client_timeout, 3)
        send.assert_not_called()

    def test_disabled_by_default_even_with_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(MessageArchive.from_environment("url", "key"))

    def test_enabled_uses_dedicated_client_with_timeout(self):
        with (
            patch.dict(os.environ, {"MESSAGE_ARCHIVE_ENABLED": "true"}, clear=True),
            patch("supabase.create_client") as create_client,
        ):
            archive = MessageArchive.from_environment("url", "key")
        self.assertIs(archive.client, create_client.return_value)
        self.assertEqual(
            create_client.call_args.kwargs["options"].postgrest_client_timeout, 3
        )

    async def test_replay_upserts_using_composite_source_identity(self):
        client = Mock()
        rows = {}

        def upsert(row, *, on_conflict):
            self.assertEqual(on_conflict, "source_chat_id,source_message_id")
            rows[row["source_chat_id"], row["source_message_id"]] = row
            return Mock()

        client.table.return_value.upsert.side_effect = upsert
        archive = MessageArchive(client)
        event = SimpleNamespace(chat_id=-10042, id=5, reply_to_msg_id=4,
                                date=datetime(2026, 1, 1, tzinfo=timezone.utc))
        await archive.save(event, "مرحبا", "failed")
        await archive.save(event, "مرحبا", "translated", "שלום", ["שלום"])
        self.assertEqual(len(rows), 1)
        row = rows[-10042, 5]
        self.assertEqual(row["original_text"], "مرحبا")
        self.assertEqual(row["translated_text"], "שלום")
        self.assertEqual(row["matched_keywords"], ["שלום"])
        self.assertEqual(row["reply_to_message_id"], 4)
        client.table.assert_called_with("message_archive")

    async def test_write_failure_is_nonfatal_and_omits_sensitive_details(self):
        client = Mock()
        client.table.return_value.upsert.return_value.execute.side_effect = (
            RuntimeError("private details")
        )
        with self.assertLogs("app.archive", level="WARNING") as logs:
            await MessageArchive(client).save(
                SimpleNamespace(chat_id=-10042, id=5), "private source", "failed"
            )
        self.assertIn("chat -10042 message 5", logs.output[0])
        self.assertNotIn("private", logs.output[0])

    async def test_archive_failure_does_not_prevent_telegram_delivery(self):
        from app.telegram_client import process_message

        db = Mock()
        db.table.return_value.upsert.return_value.execute.side_effect = RuntimeError
        event = SimpleNamespace(
            chat_id=-10042, id=5, raw_text="مرحبا",
            get_chat=AsyncMock(return_value=SimpleNamespace(title="source")),
        )
        config = SimpleNamespace(destination="normal", important_destination="important",
                                 important_keywords=["שלום"])
        with (
            patch("app.telegram_client.is_arabic_text", return_value=True),
            patch("app.telegram_client.translate_with_retry",
                  AsyncMock(side_effect=["שלום", "מקור"])),
            patch("app.telegram_client.send_text_chunks", new_callable=AsyncMock) as send,
            self.assertLogs("app.archive", level="WARNING"),
        ):
            await process_message(Mock(), config, event, archive=MessageArchive(db))
        self.assertEqual([call.args[1] for call in send.await_args_list],
                         ["normal", "important"])
