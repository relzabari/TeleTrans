from __future__ import annotations

import asyncio
from typing import Any


class ReaderGrantError(RuntimeError):
    """Auth created the invitation but the archive grant could not be saved."""


class SupabaseAdminStore:
    def __init__(self, url: str, key: str) -> None:
        from supabase import create_client

        self.client = create_client(url, key)

    def list_readers(self) -> list[dict]:
        readers = []
        offset = 0
        while True:
            rows = (self.client.table("reader_members").select("user_id")
                    .order("user_id").range(offset, offset + 99).execute().data)
            for row in rows:
                user = self.client.auth.admin.get_user_by_id(row["user_id"]).user
                readers.append({"id": row["user_id"], "email": user.email if user else None,
                                "signed_in": bool(user and user.last_sign_in_at)})
            if len(rows) < 100:
                return readers
            offset += len(rows)

    def invite_reader(self, email: str) -> dict:
        user = self.client.auth.admin.invite_user_by_email(email).user
        if not user:
            raise RuntimeError("Invitation did not return a user")
        try:
            self.client.table("reader_members").insert({"user_id": str(user.id)}).execute()
        except Exception:
            raise ReaderGrantError(str(user.id)) from None
        return {"id": str(user.id), "email": user.email}

    def revoke_reader(self, user_id: str) -> None:
        self.client.table("reader_members").delete().eq("user_id", user_id).execute()

    async def get_configuration(self) -> dict[str, Any]:
        def query() -> dict[str, Any]:
            channels = (
                self.client.table("source_channels")
                .select("*")
                .order("sort_order")
                .order("id")
                .execute()
                .data
            )
            keywords = (
                self.client.table("important_keywords")
                .select("*")
                .order("id")
                .execute()
                .data
            )
            settings = (
                self.client.table("app_settings")
                .select("*")
                .eq("id", 1)
                .limit(1)
                .execute()
                .data
            )
            return {
                "channels": channels,
                "keywords": keywords,
                "settings": settings[0] if settings else None,
            }

        return await asyncio.to_thread(query)

    async def insert(self, table: str, values: dict[str, Any]) -> dict[str, Any]:
        def query() -> dict[str, Any]:
            response = self.client.table(table).insert(values).execute()
            return response.data[0]

        return await asyncio.to_thread(query)

    async def update(
        self, table: str, row_id: int, values: dict[str, Any]
    ) -> dict[str, Any]:
        def query() -> dict[str, Any]:
            response = (
                self.client.table(table)
                .update(values)
                .eq("id", row_id)
                .execute()
            )
            if not response.data:
                raise LookupError(f"Row {row_id} was not found in {table}")
            return response.data[0]

        return await asyncio.to_thread(query)

    async def delete(self, table: str, row_id: int) -> None:
        def query() -> None:
            self.client.table(table).delete().eq("id", row_id).execute()

        await asyncio.to_thread(query)
