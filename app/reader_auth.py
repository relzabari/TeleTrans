import os
from urllib.parse import quote

import requests
from fastapi import HTTPException, Request
from supabase import ClientOptions, create_client

COOKIE = "__Host-teletrans-reader"
PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def auth_call(endpoint, payload=None, token=None):
    url = os.getenv("SUPABASE_URL", "").rstrip("/")
    key = os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip()
    if not url or not key:
        raise HTTPException(503, "Reader sign-in is not configured")
    headers = {"apikey": key}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        return requests.request("GET" if payload is None else "POST",
                                f"{url}/auth/v1/{endpoint}", headers=headers,
                                json=payload, timeout=5, allow_redirects=False)
    except requests.RequestException:
        raise HTTPException(503, "Reader sign-in unavailable") from None


def reader_allowed(user_id):
    try:
        client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"],
                               options=ClientOptions(postgrest_client_timeout=5))
        return bool(client.table("reader_members").select("user_id").eq(
            "user_id", user_id
        ).limit(1).execute().data)
    except Exception:
        raise HTTPException(503, "Reader authorization unavailable") from None


def require_reader(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        response = auth_call("user", token=token)
        if response.status_code == 200:
            user_id = response.json().get("id")
            if user_id and reader_allowed(user_id):
                return user_id
            raise HTTPException(403, "Reader access not granted", headers=PRIVATE)
        if response.status_code >= 500:
            raise HTTPException(503, "Reader sign-in unavailable", headers=PRIVATE)
    raise HTTPException(401, "Reader sign-in required", headers=PRIVATE)


def contact_link():
    email = os.getenv("READER_ACCESS_EMAIL", "").strip()
    return "mailto:" + quote(email, safe="@") + "?subject=Reader%20access" if email else ""
