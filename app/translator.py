import os

import requests
from deep_translator import GoogleTranslator
from deep_translator.exceptions import TooManyRequests
from langdetect import detect

AZURE_TRANSLATION_API_VERSION = "3.0"
TRANSLATION_REQUEST_TIMEOUT_SECONDS = 60
AZURE_ERROR_MESSAGE_MAX_LENGTH = 500


class AzureTranslationError(RuntimeError):
    """A sanitized Azure Translator error that is safe to write to logs."""


def is_arabic_text(text: str) -> bool:
    try:
        return detect(text) == "ar"
    except Exception:
        return False


def translate_to_hebrew(text: str) -> str:
    provider = os.getenv("TRANSLATION_PROVIDER", "google").strip().lower()
    if provider == "azure":
        return _translate_with_azure(text)
    if provider != "google":
        raise RuntimeError(f"Unsupported translation provider: {provider}")
    return GoogleTranslator(source="ar", target="iw").translate(text)


def _translate_with_azure(text: str) -> str:
    key = _required_setting("AZURE_TRANSLATOR_KEY")
    endpoint = _required_setting("AZURE_TRANSLATOR_ENDPOINT").rstrip("/")
    region = _required_setting("AZURE_TRANSLATOR_REGION")
    headers = {
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": "application/json",
    }
    if region.lower() != "global":
        headers["Ocp-Apim-Subscription-Region"] = region

    response = requests.post(
        f"{endpoint}/translate",
        params={"api-version": AZURE_TRANSLATION_API_VERSION, "from": "ar", "to": "he"},
        headers=headers,
        json=[{"text": text}],
        timeout=TRANSLATION_REQUEST_TIMEOUT_SECONDS,
    )
    if response.status_code == 429:
        raise TooManyRequests()
    if not response.ok:
        raise AzureTranslationError(_format_azure_error(response))
    try:
        return str(response.json()[0]["translations"][0]["text"])
    except (IndexError, KeyError, TypeError) as exc:
        raise RuntimeError("Azure Translator returned an unexpected response") from exc


def _format_azure_error(response: requests.Response) -> str:
    error_code = "unknown"
    error_message = "No error message returned"
    try:
        payload = response.json()
        error = payload.get("error", {}) if isinstance(payload, dict) else {}
        if isinstance(error, dict):
            error_code = str(error.get("code") or error_code)
            error_message = str(error.get("message") or error_message)
    except (ValueError, TypeError):
        # Azure normally returns JSON. Avoid logging an arbitrary HTML response body.
        pass

    error_message = " ".join(error_message.split())[:AZURE_ERROR_MESSAGE_MAX_LENGTH]
    request_id = (
        response.headers.get("X-RequestId")
        or response.headers.get("apim-request-id")
        or "unavailable"
    )
    return (
        f"Azure Translator request failed: HTTP {response.status_code}; "
        f"code={error_code}; message={error_message}; request_id={request_id}"
    )


def _required_setting(name: str) -> str:
    value = os.getenv(name)
    if value is None or not value.strip():
        raise RuntimeError(f"Missing environment variable: {name}")
    return value.strip()
