"""A pooled client for browser authorization, funding, and inference."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import uuid4

import httpx

JSON = dict[str, Any]
Method = Literal["paypal", "tao", "alpha"]


class KitaniError(Exception):
    """An API or transport error, with HTTP status and optional retry delay."""

    def __init__(
        self, message: str, *, status: int = 0, retry_after: str | None = None
    ):
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def usd_cents(amount: str | Decimal) -> int:
    try:
        value = Decimal(amount)
        if not value.is_finite() or not Decimal(5) <= value <= Decimal(1000):
            raise ValueError("Enter a USD amount between 5 and 1000.")
        numerator, denominator = value.as_integer_ratio()
        cents, remainder = divmod(numerator * 100, denominator)
        if remainder:
            raise ValueError("USD amounts support up to two decimal places.")
        return int(cents)
    except InvalidOperation as exc:
        raise ValueError("Enter a decimal USD amount.") from exc


def segment(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", value):
        raise ValueError("Invalid resource ID.")
    return value


class Kitani(AbstractContextManager["Kitani"]):
    """Use as a context manager. A caller-supplied HTTP client remains caller-owned."""

    def __init__(
        self,
        *,
        fingerprint: str | None = None,
        api_key: str | None = None,
        client: httpx.Client | None = None,
    ):
        self.fingerprint = fingerprint or os.getenv("KITANI_FINGERPRINT")
        self.api_key = api_key or os.getenv("KITANI_API_KEY")
        self._http = (
            client
            if client is not None
            else httpx.Client(
                base_url="https://api.kitani.ai/v1/",
                timeout=httpx.Timeout(90, connect=10),
                headers={"User-Agent": "kitani-python/0.1.0"},
                follow_redirects=False,
            )
        )
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._http.close()

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _headers(self, credential: str | None) -> dict[str, str]:
        if credential is None:
            return {}
        secret = self.api_key if credential == "api_key" else self.fingerprint
        if not secret:
            raise KitaniError(
                f"A {credential.replace('_', ' ')} is required.", status=401
            )
        return {"Authorization": f"Bearer {secret}"}

    @staticmethod
    def _check(r: httpx.Response) -> None:
        if r.is_success:
            return
        try:
            data = r.json()
            error = data.get("error", data) if isinstance(data, dict) else {}
            message = error.get("message") if isinstance(error, dict) else str(error)
        except ValueError:
            message = None
        raise KitaniError(
            message or f"Kitani returned HTTP {r.status_code}.",
            status=r.status_code,
            retry_after=r.headers.get("Retry-After"),
        )

    def _request(
        self,
        verb: str,
        path: str,
        *,
        credential: str | None = None,
        body: JSON | None = None,
    ) -> JSON:
        try:
            r = self._http.request(
                verb, path, headers=self._headers(credential), json=body
            )
            self._check(r)
            if r.status_code == 204:
                return {}
            result = r.json()
            if not isinstance(result, dict):
                raise KitaniError("Kitani returned an invalid JSON response.")
            return result
        except httpx.HTTPError as exc:
            raise KitaniError(
                "Connection failed. Check the operation status before retrying a write."
            ) from exc
        except ValueError as exc:
            raise KitaniError("Kitani returned an invalid JSON response.") from exc

    def start_signup(self) -> JSON:
        """Return a public verification URL and a private device polling credential."""
        return self._request("POST", "cli/device/start", body={})

    def poll_signup(self, device_code: str) -> JSON:
        """Poll once at the advertised interval. Approved responses contain a secret."""
        return self._request(
            "POST", "cli/device/token", body={"device_code": device_code}
        )

    def account(self) -> JSON:
        return self._request("GET", "cli/account", credential="fingerprint")

    def revoke_fingerprint(self) -> JSON:
        return self._request("DELETE", "cli/credential", credential="fingerprint")

    def create_key(self, name: str) -> JSON:
        """Create an inference key. The response contains the secret once."""
        return self._request(
            "POST", "cli/keys", credential="fingerprint", body={"name": name}
        )

    def revoke_key(self, key_id: str) -> JSON:
        """Revoke a CLI-created inference key belonging to the current account."""
        return self._request(
            "DELETE", f"cli/keys/{segment(key_id)}", credential="fingerprint"
        )

    def models(self) -> JSON:
        return self._request("GET", "models")

    def model(self, model_id: str) -> JSON:
        """Retrieve one model’s published capabilities, limits, and serving details."""
        if not re.fullmatch(
            r"[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*", model_id
        ):
            raise ValueError("Use the complete publisher/model ID from kitani models.")
        return self._request("GET", f"models/{model_id}")

    def pricing(
        self, model_id: str | None = None, *, online_only: bool = False
    ) -> JSON:
        """Get the website’s pricing snapshot. A null miner count means unavailable."""
        # Use the public website's snapshot without copying API credentials or cookies
        # to a second origin, including defaults supplied on an injected HTTP client.
        request = httpx.Request(
            "GET",
            "https://kitani.ai/api/pricing",
            headers={"Accept": "application/json"},
        )
        try:
            response = self._http.send(request, auth=None, follow_redirects=False)
            self._check(response)
            snapshot = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise KitaniError("Could not read the Kitani pricing snapshot.") from exc
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("catalogAvailable") is not True
        ):
            raise KitaniError(
                "The model pricing catalog is temporarily unavailable.", status=503
            )
        rows = snapshot.get("rows")
        if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("id"), str) for row in rows
        ):
            raise KitaniError("Kitani returned an invalid pricing catalog.")
        if model_id is not None:
            rows = [row for row in rows if row["id"] == model_id]
            if not rows:
                raise KitaniError(f"Unknown catalog model: {model_id}", status=404)
        if online_only:
            if snapshot.get("totalMiners") is None:
                raise KitaniError(
                    "Online miner counts are temporarily unavailable.", status=503
                )
            rows = [row for row in rows if (row.get("miners") or 0) > 0]
        return {**snapshot, "rows": rows}

    def chat(
        self, model: str, messages: Sequence[Mapping[str, Any]], **options: Any
    ) -> JSON:
        if options.get("stream"):
            raise ValueError("Use stream_chat() for streaming responses.")
        return self._request(
            "POST",
            "chat/completions",
            credential="api_key",
            body={**options, "model": model, "messages": list(messages)},
        )

    def stream_chat(
        self, model: str, messages: Sequence[Mapping[str, Any]], **options: Any
    ) -> Iterator[JSON]:
        """Yield OpenAI-compatible SSE chunks, including usage and tool-call deltas."""
        body = {**options, "model": model, "messages": list(messages), "stream": True}
        try:
            with self._http.stream(
                "POST", "chat/completions", json=body, headers=self._headers("api_key")
            ) as r:
                if not r.is_success:
                    r.read()
                    self._check(r)
                data: list[str] = []
                for line in r.iter_lines():
                    if line.startswith("data:"):
                        data.append(line[5:].lstrip(" "))
                    elif not line and data:
                        event = "\n".join(data)
                        data.clear()
                        if event == "[DONE]":
                            return
                        chunk = json.loads(event)
                        if not isinstance(chunk, dict) or "error" in chunk:
                            raise KitaniError(
                                "Kitani reported an error during streaming."
                            )
                        yield chunk
                raise KitaniError("Stream ended before the completion marker.")
        except (httpx.HTTPError, ValueError) as exc:
            raise KitaniError("The inference stream was interrupted.") from exc

    @staticmethod
    def new_idempotency_key() -> str:
        return str(uuid4())

    def payment_link(
        self, usd: str | Decimal, method: Method, *, idempotency_key: str
    ) -> JSON:
        """Reuse the same key, amount and method for retries of one top-up."""
        if method not in ("paypal", "tao", "alpha"):
            raise ValueError("Choose paypal, tao, or alpha.")
        return self._request(
            "POST",
            "cli/payments",
            credential="fingerprint",
            body={
                "amount_cents": usd_cents(usd),
                "method": method,
                "idempotency_key": idempotency_key,
            },
        )

    def payment(self, payment_id: str) -> JSON:
        return self._request(
            "GET", f"cli/payments/{segment(payment_id)}", credential="fingerprint"
        )

    def quote(self, payment_id: str, sender: str, *, hotkey: str | None = None) -> JSON:
        """Request a sender-bound Finney quote. For alpha, identify the staked hotkey."""
        body = {"sender": sender}
        if hotkey:
            body["hotkey"] = hotkey
        return self._request(
            "POST",
            f"cli/payments/{segment(payment_id)}/quote",
            credential="fingerprint",
            body=body,
        )

    def submit(self, payment_id: str, quote_id: str, signature: str) -> JSON:
        return self._request(
            "POST",
            f"cli/payments/{segment(payment_id)}/submit",
            credential="fingerprint",
            body={"quote_id": quote_id, "signature": signature},
        )
