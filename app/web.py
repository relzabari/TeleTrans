from __future__ import annotations

import logging
import json
import os
import secrets
from datetime import datetime
from contextlib import asynccontextmanager
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Annotated
from uuid import UUID
import re

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from app.admin_store import ReaderGrantError, SupabaseAdminStore
from app.completion import telegram_chat_id
from app.runtime import BotRuntime
from app.reader_auth import COOKIE, auth_call, contact_link, reader_allowed, require_reader

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

runtime = BotRuntime()
security = HTTPBasic(auto_error=False)


class ChannelCreate(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    display_name: str | None = Field(default=None, max_length=200)


class ChannelUpdate(BaseModel):
    username: str | None = Field(default=None, min_length=1, max_length=64)
    display_name: str | None = Field(default=None, max_length=200)
    source_chat_id: int | None = None
    enabled: bool | None = None
    sort_order: int | None = None


class KeywordCreate(BaseModel):
    phrase: str = Field(min_length=1, max_length=500)
    language: str | None = Field(default=None, max_length=50)
    category: str | None = Field(default=None, max_length=100)


class KeywordUpdate(BaseModel):
    phrase: str | None = Field(default=None, min_length=1, max_length=500)
    language: str | None = Field(default=None, max_length=50)
    category: str | None = Field(default=None, max_length=100)
    enabled: bool | None = None


class SettingsUpdate(BaseModel):
    destination: str | None = Field(default=None, min_length=1, max_length=200)
    important_destination: str | None = Field(default=None, max_length=200)
    destination_chat_id: int | None = None
    important_destination_chat_id: int | None = None
    backfill_days: int | None = Field(default=None, ge=0)
    config_refresh_seconds: int | None = Field(default=None, ge=10)


def require_admin(
    credentials: Annotated[HTTPBasicCredentials | None, Depends(security)],
) -> str:
    expected_username = os.getenv("ADMIN_USERNAME", "").strip()
    expected_password = os.getenv("ADMIN_PASSWORD", "")
    if not expected_username or not expected_password:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin access is not configured",
        )
    authenticated = credentials is not None and secrets.compare_digest(
        credentials.username.encode("utf-8"), expected_username.encode("utf-8")
    ) and secrets.compare_digest(
        credentials.password.encode("utf-8"), expected_password.encode("utf-8")
    )
    if not authenticated:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": 'Basic realm="TeleTrans Admin"'},
        )
    return expected_username


@lru_cache(maxsize=1)
def get_admin_store() -> SupabaseAdminStore:
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_KEY", "").strip()
    if not url or not key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Supabase admin storage is not configured",
        )
    return SupabaseAdminStore(url, key)


def _clean_optional(value: str | None) -> str | None:
    cleaned = value.strip() if value else ""
    return cleaned or None


def _channel_values(values: dict) -> dict:
    if "username" in values and values["username"] is not None:
        values["username"] = values["username"].strip().lstrip("@")
        if not values["username"]:
            raise HTTPException(status_code=422, detail="Channel username is required")
    if "display_name" in values:
        values["display_name"] = _clean_optional(values["display_name"])
    return values


def _keyword_values(values: dict) -> dict:
    if "phrase" in values and values["phrase"] is not None:
        values["phrase"] = values["phrase"].strip()
        if not values["phrase"]:
            raise HTTPException(status_code=422, detail="Keyword phrase is required")
    for field in ("language", "category"):
        if field in values:
            values[field] = _clean_optional(values[field])
    return values


async def _resolve_source_channel(username: str) -> tuple[str, int]:
    client = runtime.client
    if not client or not client.is_connected():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Telegram is not connected; try again after the service is ready",
        )
    try:
        entity = await client.get_entity(username)
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "Could not resolve admin source channel %r: %s", username, exc
        )
        raise HTTPException(
            status_code=422,
            detail="Telegram channel was not found or is not accessible",
        ) from exc
    resolved_username = str(getattr(entity, "username", None) or username)
    return resolved_username, telegram_chat_id(entity)


@asynccontextmanager
async def lifespan(app: FastAPI):
    runtime.start()
    yield
    await runtime.stop()


app = FastAPI(title="TeleTrans", lifespan=lifespan)


@app.get("/health")
async def health() -> JSONResponse:
    status_code = 503 if runtime.status == "error" else 200
    return JSONResponse(runtime.health(), status_code=status_code)


@app.get("/admin", response_class=HTMLResponse)
async def admin_page(_admin: Annotated[str, Depends(require_admin)]) -> HTMLResponse:
    html = Path(__file__).with_name("admin.html").read_text(encoding="utf-8")
    return HTMLResponse(html)


@app.get("/api/admin/config")
async def admin_config(
    _admin: Annotated[str, Depends(require_admin)],
) -> dict:
    return await get_admin_store().get_configuration()


READER_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


class ReaderEmail(BaseModel):
    email: str = Field(min_length=3, max_length=254)


def valid_reader_email(value: str) -> str:
    email = value.strip()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(422, "כתובת המייל אינה תקינה")
    return email


class ReaderCode(ReaderEmail):
    token: str = Field(pattern=r"^[0-9]{6,10}$")


class ReaderInvite(BaseModel):
    token_hash: str = Field(pattern=r"^[A-Za-z0-9_-]{16,256}$")


def reader_landing():
    href = contact_link()
    contact = (f'<a id="access-email" href="{escape(href, quote=True)}">שליחת מייל לבקשת הרשאה</a> '
               '<button type="button" id="copy-email">העתקת כתובת</button>'
               if href else "לבקשת הרשאה, פנו למנהל האתר.")
    html = Path(__file__).with_name("reader_login.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("{{CONTACT}}", contact), headers=READER_HEADERS)


def require_json(request: Request):
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")


@app.post("/api/reader/access-requests", dependencies=[Depends(require_json)])
def submit_reader_request(payload: ReaderEmail):
    email = valid_reader_email(payload.email).lower()
    try:
        get_admin_store().request_reader_access(email)
    except Exception:
        raise HTTPException(503, "לא ניתן לשמור את הבקשה כרגע") from None
    return JSONResponse({"accepted": True}, status_code=202, headers=READER_HEADERS)


@app.get("/api/admin/reader-requests")
def admin_reader_requests(_admin: Annotated[str, Depends(require_admin)]):
    try:
        rows = get_admin_store().list_reader_requests()
    except Exception:
        raise HTTPException(503, "לא ניתן לטעון את הבקשות") from None
    return JSONResponse(rows, headers=READER_HEADERS)


@app.post("/api/admin/reader-requests/{request_id}/{action}",
          dependencies=[Depends(require_json)])
def decide_reader_request(request_id: UUID, action: str,
                          _admin: Annotated[str, Depends(require_admin)]):
    if action not in {"approve", "reject"}:
        raise HTTPException(404, "פעולה לא מוכרת")
    try:
        store = get_admin_store()
        if action == "approve":
            changed = store.approve_reader_request(str(request_id))
        else:
            changed = store.transition_reader_request(str(request_id), "pending", "rejected")
    except Exception:
        raise HTTPException(503, "הפעולה לא הושלמה. רענן ובדוק את מצב הבקשה לפני ניסיון נוסף.") from None
    if not changed:
        raise HTTPException(409, "הבקשה כבר אינה ממתינה")
    return Response(status_code=204, headers=READER_HEADERS)


@app.get("/api/admin/readers")
def admin_readers(_admin: Annotated[str, Depends(require_admin)]):
    try:
        return JSONResponse(get_admin_store().list_readers(), headers=READER_HEADERS)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "לא ניתן לטעון את רשימת הקוראים") from None


@app.post("/api/admin/readers", dependencies=[Depends(require_json)])
def admin_invite_reader(payload: ReaderEmail, _admin: Annotated[str, Depends(require_admin)]):
    email = valid_reader_email(payload.email)
    try:
        reader = get_admin_store().invite_reader(email)
        return JSONResponse(reader, status_code=201, headers=READER_HEADERS)
    except ReaderGrantError as exc:
        raise HTTPException(503, f"ההזמנה נוצרה, אך שמירת ההרשאה נכשלה. בדוק ב-Supabase את המשתמש {exc}.") from None
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "שליחת ההזמנה נכשלה. בדוק את הגדרות המייל ואם כבר קיים חשבון לכתובת.") from None


@app.post("/api/admin/readers/{user_id}/restore", dependencies=[Depends(require_json)])
def admin_restore_reader(user_id: UUID, _admin: Annotated[str, Depends(require_admin)]):
    try:
        get_admin_store().restore_reader(str(user_id))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "לא ניתן להחזיר את ההרשאה. ודא שהחשבון עדיין קיים.") from None
    return Response(status_code=204, headers=READER_HEADERS)


@app.post("/api/admin/readers/{user_id}/revoke", dependencies=[Depends(require_json)])
def admin_revoke_reader(user_id: UUID, _admin: Annotated[str, Depends(require_admin)]):
    try:
        get_admin_store().revoke_reader(str(user_id))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "לא ניתן לבטל את ההרשאה") from None
    return Response(status_code=204, headers=READER_HEADERS)


@app.post("/api/reader/auth/code", dependencies=[Depends(require_json)])
def reader_send_code(payload: ReaderEmail):
    result = auth_call("otp", {"email": payload.email.strip(), "create_user": False})
    if result.status_code >= 500:
        raise HTTPException(503, "Reader sign-in unavailable")
    return JSONResponse({"accepted": True}, headers=READER_HEADERS)


def reader_session(payload):
    result = auth_call("verify", payload)
    if result.status_code >= 500:
        raise HTTPException(503, "Reader sign-in unavailable")
    if result.status_code != 200:
        raise HTTPException(401, "Invalid or expired code")
    data = result.json()
    user_id = (data.get("user") or {}).get("id")
    if not user_id or not reader_allowed(user_id):
        raise HTTPException(403, "Reader access not granted")
    response = JSONResponse({"ok": True}, headers=READER_HEADERS)
    response.set_cookie(COOKIE, data["access_token"], max_age=min(int(data["expires_in"]), 3600),
                        secure=True, httponly=True, samesite="strict")
    return response


@app.post("/api/reader/auth/verify", dependencies=[Depends(require_json)])
def reader_verify(payload: ReaderCode):
    return reader_session({"email": payload.email.strip(), "token": payload.token, "type": "email"})


@app.post("/api/reader/auth/invite", dependencies=[Depends(require_json)])
def reader_accept_invite(payload: ReaderInvite):
    return reader_session({"token_hash": payload.token_hash, "type": "invite"})


@app.post("/api/reader/auth/logout", dependencies=[Depends(require_json)])
def reader_logout():
    response = JSONResponse({"ok": True}, headers=READER_HEADERS)
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
    return response
READER_FIELDS = (
    "source_chat_id,source_message_id,sent_at,original_text,translated_text,"
    "translation_status,matched_keywords,media_type"
)


def reader_row(row: dict) -> dict:
    return {**row, "source_chat_id": str(row["source_chat_id"]),
            "source_message_id": str(row["source_message_id"])}


@app.get("/api/reader/neighbors")
def reader_neighbors(
    _reader: Annotated[str, Depends(require_reader)],
    channel: Annotated[int, Query(ge=-(2**63), lt=2**63)],
    message: Annotated[int, Query(gt=0, lt=2**63)],
) -> JSONResponse:
    try:
        client = get_admin_store().client

        def same_channel():
            return client.table("message_archive").select(READER_FIELDS).eq(
                "source_chat_id", channel
            )

        if not same_channel().eq("source_message_id", message).limit(1).execute().data:
            raise HTTPException(404, "Archive message not found")
        older = (same_channel().lt("source_message_id", message)
                 .order("source_message_id", desc=True).limit(3).execute().data)
        newer = (same_channel().gt("source_message_id", message)
                 .order("source_message_id").limit(3).execute().data)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Archive context unavailable") from exc
    return JSONResponse(
        {"older": [reader_row(row) for row in older],
         "newer": [reader_row(row) for row in reversed(newer)]},
        headers=READER_HEADERS,
    )


@app.get("/", response_class=HTMLResponse)
@app.get("/reader", response_class=HTMLResponse)
def reader_page(request: Request) -> Response:
    try:
        require_reader(request)
    except HTTPException as exc:
        if exc.status_code not in (401, 403):
            raise
        return reader_landing()
    return HTMLResponse(
        Path(__file__).with_name("reader.html").read_text(encoding="utf-8"),
        headers=READER_HEADERS,
    )


@app.get("/api/reader/channels")
async def reader_channels(_reader: Annotated[str, Depends(require_reader)]) -> JSONResponse:
    try:
        config = await get_admin_store().get_configuration()
        channels = [
            {"id": str(row["source_chat_id"]),
             "username": row["username"],
             "name": row.get("display_name") or row["username"]}
            for row in config["channels"] if row.get("source_chat_id") is not None
        ]
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Archive channels unavailable") from exc
    return JSONResponse(channels, headers=READER_HEADERS)


@app.get("/api/reader/messages")
def reader_messages(
    _reader: Annotated[str, Depends(require_reader)],
    channel: Annotated[str, Query(max_length=20)],
    before: Annotated[str | None, Query(max_length=150)] = None,
) -> JSONResponse:
    try:
        source = None if channel in {"all", "important"} else int(channel)
        if source is not None and not -(2**63) <= source < 2**63:
            raise ValueError
        cursor = None
        if before is not None:
            sent, chat, message = json.loads(before)
            sent = datetime.fromisoformat(sent).isoformat() if sent is not None else None
            if type(chat) is not int or type(message) is not int:
                raise ValueError
            if not -(2**63) <= chat < 2**63 or not 0 < message < 2**63:
                raise ValueError
            cursor = sent, chat, message
    except (ValueError, TypeError):
        raise HTTPException(422, "Invalid archive filter or cursor") from None
    try:
        query = get_admin_store().client.table("message_archive").select(READER_FIELDS)
        if source is not None:
            query = query.eq("source_chat_id", source)
        if channel == "important":
            query = query.neq("matched_keywords", "{}")
        if cursor:
            sent, chat, message = cursor
            identity = f"source_chat_id.lt.{chat},and(source_chat_id.eq.{chat},source_message_id.lt.{message})"
            if sent is None:
                query = query.is_("sent_at", "null").or_(identity)
            else:
                query = query.or_(
                    f'sent_at.lt."{sent}",sent_at.is.null,and(sent_at.eq."{sent}",or({identity}))'
                )
        rows = (query.order("sent_at", desc=True, nullsfirst=False)
                .order("source_chat_id", desc=True).order("source_message_id", desc=True)
                .limit(31).execute().data)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(503, "Archive messages unavailable") from exc
    page = rows[:30]
    next_cursor = None
    if len(rows) > 30:
        last = page[-1]
        next_cursor = json.dumps([last["sent_at"], last["source_chat_id"], last["source_message_id"]])
    return JSONResponse(
        {"messages": [reader_row(row) for row in page],
         "before": next_cursor},
        headers=READER_HEADERS,
    )


@app.post("/api/admin/channels", status_code=201)
async def create_channel(
    payload: ChannelCreate,
    _admin: Annotated[str, Depends(require_admin)],
) -> dict:
    values = _channel_values(payload.model_dump())
    values["username"], values["source_chat_id"] = await _resolve_source_channel(
        values["username"]
    )
    return await get_admin_store().insert("source_channels", values)


@app.patch("/api/admin/channels/{row_id}")
async def update_channel(
    row_id: int,
    payload: ChannelUpdate,
    _admin: Annotated[str, Depends(require_admin)],
) -> dict:
    values = _channel_values(payload.model_dump(exclude_unset=True))
    if not values:
        raise HTTPException(status_code=422, detail="No channel changes supplied")
    if "username" in values:
        values["username"], values["source_chat_id"] = await _resolve_source_channel(
            values["username"]
        )
    return await get_admin_store().update("source_channels", row_id, values)


@app.delete("/api/admin/channels/{row_id}", status_code=204)
async def delete_channel(
    row_id: int,
    _admin: Annotated[str, Depends(require_admin)],
) -> Response:
    await get_admin_store().delete("source_channels", row_id)
    return Response(status_code=204)


@app.post("/api/admin/keywords", status_code=201)
async def create_keyword(
    payload: KeywordCreate,
    _admin: Annotated[str, Depends(require_admin)],
) -> dict:
    values = _keyword_values(payload.model_dump())
    return await get_admin_store().insert("important_keywords", values)


@app.patch("/api/admin/keywords/{row_id}")
async def update_keyword(
    row_id: int,
    payload: KeywordUpdate,
    _admin: Annotated[str, Depends(require_admin)],
) -> dict:
    values = _keyword_values(payload.model_dump(exclude_unset=True))
    if not values:
        raise HTTPException(status_code=422, detail="No keyword changes supplied")
    return await get_admin_store().update("important_keywords", row_id, values)


@app.delete("/api/admin/keywords/{row_id}", status_code=204)
async def delete_keyword(
    row_id: int,
    _admin: Annotated[str, Depends(require_admin)],
) -> Response:
    await get_admin_store().delete("important_keywords", row_id)
    return Response(status_code=204)


@app.patch("/api/admin/settings")
async def update_settings(
    payload: SettingsUpdate,
    _admin: Annotated[str, Depends(require_admin)],
) -> dict:
    values = payload.model_dump(exclude_unset=True)
    for field in ("destination", "important_destination"):
        if field in values:
            values[field] = _clean_optional(values[field])
    if not values:
        raise HTTPException(status_code=422, detail="No setting changes supplied")
    if values.get("destination") is None and "destination" in values:
        raise HTTPException(status_code=422, detail="Destination is required")
    return await get_admin_store().update("app_settings", 1, values)


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "10000")),
        log_level="info",
    )
