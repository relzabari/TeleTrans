import unittest
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from app.web import app


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)
        self.credentials = ("reader", "password")
        env = patch.dict("os.environ", {
            "ADMIN_USERNAME": self.credentials[0],
            "ADMIN_PASSWORD": self.credentials[1],
        })
        env.start()
        self.addCleanup(env.stop)

    def test_all_reader_routes_require_authentication(self):
        with patch("app.web.get_admin_store") as store:
            for path in ("/reader", "/api/reader/channels",
                         "/api/reader/messages?channel=-1001"):
                self.assertEqual(self.client.get(path).status_code, 401)
            store.assert_not_called()

    def test_reader_page_and_channel_labels(self):
        store = SimpleNamespace(get_configuration=AsyncMock(return_value={
            "channels": [{"source_chat_id": -1001, "username": "source",
                          "display_name": "מקור"}, {"source_chat_id": None}]
        }))
        with patch("app.web.get_admin_store", return_value=store):
            page = self.client.get("/reader", auth=self.credentials)
            channels = self.client.get("/api/reader/channels", auth=self.credentials)
        self.assertEqual(page.status_code, 200)
        self.assertIn('dir="rtl"', page.text)
        self.assertEqual(channels.headers["Cache-Control"], "no-store")
        self.assertEqual(channels.json(), [{"id": "-1001", "name": "מקור"}])

    def test_messages_filter_and_cursor(self):
        store, query = Mock(), Mock()
        store.client.table.return_value.select.return_value.eq.return_value = query
        query.or_.return_value = query
        query.order.return_value = query
        query.limit.return_value.execute.return_value.data = [
            {"source_chat_id": -1001, "sent_at": "2026-01-01T00:00:00+00:00",
             "source_message_id": i, "original_text": "مرحبا", "translated_text": "שלום"}
            for i in range(41, 10, -1)
        ]
        with patch("app.web.get_admin_store", return_value=store):
            response = self.client.get("/api/reader/messages", auth=self.credentials,
                                       params={"channel": "-1001", "before": json.dumps(
                                           ["2026-01-01T00:00:00+00:00", -1001, 42])})
        store.client.table.return_value.select.return_value.eq.assert_called_once_with(
            "source_chat_id", -1001)
        self.assertIn("source_message_id.lt.42", query.or_.call_args.args[0])
        self.assertEqual(query.order.call_args_list[0].args, ("sent_at",))
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        data = response.json()
        self.assertEqual(len(data["messages"]), 30)
        self.assertEqual(json.loads(data["before"])[-1], 12)
        self.assertEqual(data["messages"][0]["source_message_id"], "41")
        self.assertEqual(data["messages"][-1]["translated_text"], "שלום")

    def test_combined_views(self):
        store = Mock()
        query = store.client.table.return_value.select.return_value
        query.neq.return_value = query
        query.order.return_value = query
        query.limit.return_value.execute.return_value.data = []
        with patch("app.web.get_admin_store", return_value=store):
            for channel in ("all", "important"):
                response = self.client.get("/api/reader/messages", auth=self.credentials,
                                           params={"channel": channel})
                self.assertEqual(response.json(), {"messages": [], "before": None})
        query.eq.assert_not_called()
        query.neq.assert_called_once_with("matched_keywords", "{}")
