import unittest
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient

from app.web import app
from app.reader_auth import COOKIE


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, base_url="https://testserver")
        self.credentials = ("reader", "password")
        self.client.cookies.set(COOKIE, "test-token")
        checks = patch("app.reader_auth.auth_call", return_value=Mock(
            status_code=200, **{"json.return_value": {"id": "reader-id"}}
        ))
        membership = patch("app.reader_auth.reader_allowed", return_value=True)
        checks.start()
        self.membership = membership.start()
        self.addCleanup(checks.stop)
        self.addCleanup(membership.stop)
        env = patch.dict("os.environ", {
            "ADMIN_USERNAME": self.credentials[0],
            "ADMIN_PASSWORD": self.credentials[1],
        })
        env.start()
        self.addCleanup(env.stop)

    def test_all_reader_routes_require_authentication(self):
        with patch("app.web.get_admin_store") as store:
            self.client.cookies.clear()
            for path in ("/api/reader/channels",
                         "/api/reader/neighbors?channel=-1001&message=20",
                         "/api/reader/messages?channel=-1001"):
                self.assertEqual(self.client.get(path).status_code, 401)
            store.assert_not_called()

    def test_public_landing_and_revocation_with_same_session(self):
        with patch.dict("os.environ", {"READER_ACCESS_EMAIL": "access@example.com"}):
            visitor = TestClient(app, base_url="https://testserver")
            for path in ("/", "/reader"):
                page = visitor.get(path)
                self.assertIn("mailto:access@example.com", page.text)
                self.assertIn('id="copy-email"', page.text)
                self.assertIn('href="/admin">כניסת מנהל</a>', page.text)
                self.assertNotIn("ארכיון קריאה", page.text)
        self.assertEqual(self.client.get("/reader").status_code, 200)
        self.assertEqual(self.client.get("/admin").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/config").status_code, 401)
        self.assertEqual(self.client.post("/api/admin/channels",
                                         json={"username": "test"}).status_code, 401)
        self.membership.return_value = False
        with patch("app.web.get_admin_store") as store:
            for path in ("/api/reader/channels", "/api/reader/messages?channel=all",
                         "/api/reader/neighbors?channel=-1001&message=20"):
                self.assertEqual(self.client.get(path).status_code, 403)
            store.assert_not_called()

    def test_login_never_creates_users_and_checks_membership_before_cookie(self):
        with (patch("app.web.auth_call") as auth,
              patch("app.web.reader_allowed", self.membership)):
            auth.return_value.status_code = 200
            self.client.post("/api/reader/auth/code", json={"email": "reader@example.com"})
            auth.assert_called_once_with("otp", {"email": "reader@example.com", "create_user": False})
            auth.return_value.json.return_value = {
                "user": {"id": "reader-id"}, "access_token": "test-token", "expires_in": 3600
            }
            self.membership.return_value = False
            self.assertEqual(self.client.post("/api/reader/auth/verify", json={
                "email": "reader@example.com", "token": "123456"
            }).status_code, 403)
            self.membership.return_value = True
            response = self.client.post("/api/reader/auth/invite",
                                        json={"token_hash": "test_invite_token_hash"})
            self.assertEqual(response.status_code, 200)
            for attribute in ("Secure", "HttpOnly", "SameSite=strict"):
                self.assertIn(attribute, response.headers["set-cookie"])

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
        self.assertEqual(channels.json(), [{"id": "-1001", "name": "מקור", "username": "source"}])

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

    def test_neighbors_use_source_channel_and_exclude_anchor(self):
        store = Mock()
        select = store.client.table.return_value.select.return_value
        scoped = select.eq.return_value
        def row(mid):
            return {"source_chat_id": -1001, "source_message_id": mid}
        scoped.eq.return_value.limit.return_value.execute.return_value.data = [row(20)]
        for op, ids in (("lt", [19, 14, 11]), ("gt", [21, 25, 28])):
            branch = getattr(scoped, op).return_value
            branch.order.return_value.limit.return_value.execute.return_value.data = [
                row(mid) for mid in ids
            ]
        with patch("app.web.get_admin_store", return_value=store):
            response = self.client.get("/api/reader/neighbors?channel=-1001&message=20",
                                       auth=self.credentials)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(select.eq.call_count, 3)
        for call in select.eq.call_args_list:
            self.assertEqual(call.args, ("source_chat_id", -1001))
        scoped.lt.assert_called_once_with("source_message_id", 20)
        scoped.gt.assert_called_once_with("source_message_id", 20)
        data = response.json()
        self.assertEqual([r["source_message_id"] for r in data["older"]], ["19", "14", "11"])
        self.assertEqual([r["source_message_id"] for r in data["newer"]], ["28", "25", "21"])

    def test_neighbors_missing_anchor_does_not_query_surroundings(self):
        store = Mock()
        scoped = store.client.table.return_value.select.return_value.eq.return_value
        scoped.eq.return_value.limit.return_value.execute.return_value.data = []
        with patch("app.web.get_admin_store", return_value=store):
            response = self.client.get("/api/reader/neighbors?channel=-1001&message=20",
                                       auth=self.credentials)
        self.assertEqual(response.status_code, 404)
        scoped.lt.assert_not_called()
        scoped.gt.assert_not_called()
