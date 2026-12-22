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
