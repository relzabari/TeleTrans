import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app.admin_store import ReaderGrantError, SupabaseAdminStore
from app.reader_auth import COOKIE
from app.web import app

UID = "11111111-1111-4111-8111-111111111111"


class ReaderManagementTests(unittest.TestCase):
    def test_reader_cookie_cannot_administer_accounts(self):
        client = TestClient(app, base_url="https://testserver")
        client.cookies.set(COOKIE, "reader-token")
        with patch.dict("os.environ", {"ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "test"}), patch("app.web.get_admin_store") as store:
            self.assertEqual(client.get("/api/admin/readers").status_code, 401)
            self.assertEqual(client.post("/api/admin/readers", json={"email": "a@example.com"}).status_code, 401)
            self.assertEqual(client.post(f"/api/admin/readers/{UID}/revoke", json={}).status_code, 401)
            store.assert_not_called()

    def test_admin_list_invite_revoke_and_partial_failure(self):
        client = TestClient(app)
        auth = ("admin", "test")
        with patch.dict("os.environ", {"ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "test"}), patch("app.web.get_admin_store") as factory:
            store = factory.return_value
            store.list_readers.return_value = [{"id": UID, "email": "a@example.com", "signed_in": False}]
            store.invite_reader.return_value = {"id": UID, "email": "a@example.com"}
            self.assertEqual(client.get("/api/admin/readers", auth=auth).json(), store.list_readers.return_value)
            self.assertEqual(client.post("/api/admin/readers", auth=auth, json={"email": "a@example.com"}).status_code, 201)
            store.invite_reader.assert_called_once_with("a@example.com")
            self.assertEqual(client.post(f"/api/admin/readers/{UID}/revoke", auth=auth, json={}).status_code, 204)
            store.revoke_reader.assert_called_once_with(UID)
            store.invite_reader.side_effect = ReaderGrantError(UID)
            response = client.post("/api/admin/readers", auth=auth, json={"email": "a@example.com"})
            self.assertEqual(response.status_code, 503)
            self.assertIn(UID, response.json()["detail"])

    def test_store_invites_then_grants_and_revokes_only_membership(self):
        with patch("supabase.create_client", return_value=Mock()) as factory:
            store = SupabaseAdminStore("url", "key")
        client = factory.return_value
        user = client.auth.admin.invite_user_by_email.return_value.user
        user.id, user.email = UID, "a@example.com"
        self.assertEqual(store.invite_reader(user.email)["id"], UID)
        table = client.table.return_value
        table.insert.assert_called_once_with({"user_id": UID})
        store.revoke_reader(UID)
        table.delete.return_value.eq.assert_called_once_with("user_id", UID)
        client.auth.admin.delete_user.assert_not_called()

    def test_existing_accounts_can_be_listed_and_restored_without_invite(self):
        from types import SimpleNamespace

        with patch("supabase.create_client") as factory:
            store = SupabaseAdminStore("url", "key")
        client = factory.return_value
        table = client.table.return_value
        table.select.return_value.order.return_value.range.return_value.execute.return_value.data = []
        client.auth.admin.list_users.return_value = [
            SimpleNamespace(id=UID, email="a@example.com", last_sign_in_at=None)
        ]
        self.assertFalse(store.list_readers()[0]["has_access"])
        browser = TestClient(app, base_url="https://testserver")
        browser.cookies.set(COOKIE, "reader-token")
        path = f"/api/admin/readers/{UID}/restore"
        with (
            patch.dict("os.environ", {"ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "test"}),
            patch("app.web.get_admin_store", return_value=store),
        ):
            self.assertEqual(browser.post(path, json={}).status_code, 401)
            table.upsert.assert_not_called()
            self.assertEqual(browser.post(path, json={}, auth=("admin", "test")).status_code, 204)
        table.upsert.assert_called_once_with({"user_id": UID}, on_conflict="user_id", ignore_duplicates=True)
        client.auth.admin.invite_user_by_email.assert_not_called()
