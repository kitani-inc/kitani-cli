"""Agent-first terminal entry point. Prompts and progress go to stderr."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import sqlite3
import sys
import time
import webbrowser
from decimal import Decimal
from importlib.metadata import version
from urllib.parse import urlsplit

from .client import Kitani, KitaniError
from .profile import Profile


def parser() -> argparse.ArgumentParser:
    flags = argparse.ArgumentParser(add_help=False)
    flags.add_argument(
        "--json",
        action="store_true",
        default=argparse.SUPPRESS,
        help="machine-readable output and errors",
    )

    def group(p):
        return p.add_subparsers(dest="action" if p is root else "sub", required=True)

    def cmd(parent, name, help):
        return parent.add_parser(name, help=help, description=help, parents=[flags])

    root = argparse.ArgumentParser(
        prog="kitani",
        description="Kitani inference and prepaid billing.",
        parents=[flags],
    )
    root.add_argument(
        "--version", action="version", version="%(prog)s " + version("kitani-cli")
    )
    actions = group(root)
    signup = cmd(actions, "signup", "Authorize this CLI through the Kitani browser.")
    signup.add_argument(
        "--no-browser", action="store_true", help="return a URL for a human"
    )
    signup.add_argument(
        "--resume", action="store_true", help="wait for the existing approval"
    )
    login = cmd(actions, "login", "Import an existing account fingerprint.")
    login.add_argument(
        "--stdin", action="store_true", help="read the secret from stdin"
    )
    cmd(actions, "logout", "Clear the saved local credentials.")
    cmd(actions, "whoami", "Show the active account and available USD balance.")
    cmd(actions, "balance", "Read the prepaid account balance.")
    models = cmd(
        actions, "models", "List model IDs or inspect one model’s capabilities."
    )
    models.add_argument("model_id", nargs="?", help="full publisher/model ID")
    pricing = cmd(
        actions,
        "pricing",
        "See model prices, context windows, and online miner counts.",
    )
    pricing.add_argument("model_id", nargs="?", help="optionally show a single model")
    pricing.add_argument(
        "--online", action="store_true", help="only models reporting online miners"
    )
    keys = group(cmd(actions, "keys", "Manage this CLI’s credentials."))
    new = cmd(keys, "create", "Create and save an inference key.")
    new.add_argument("--name", required=True)
    revoke = cmd(keys, "revoke", "Revoke a CLI-created inference key by ID.")
    revoke.add_argument("id")
    export = cmd(
        keys, "export", "Write a saved credential to stdout for backup or integration."
    )
    export.add_argument("kind", choices=["api-key", "fingerprint"])
    chat = cmd(actions, "chat", "Send an inference request.")
    chat.add_argument("--model", required=True)
    chat.add_argument("prompt", nargs="?", help="or pipe the prompt on stdin")
    chat.add_argument(
        "--stream", action="store_true", help="stream text, or JSON lines with --json"
    )
    fund = group(cmd(actions, "fund", "Create, quote, and track prepaid top-ups."))
    link = cmd(fund, "link", "Create a payer link bound to this account.")
    link.add_argument("--usd", required=True)
    link.add_argument("--via", choices=["paypal", "tao", "sn132"], required=True)
    link.add_argument("--idempotency-key", help="reuse on retries of this top-up")
    status = cmd(fund, "status", "Check a payment or wait for settlement.")
    status.add_argument("id")
    status.add_argument("--wait", action="store_true")
    status.add_argument(
        "--timeout", type=int, default=180, help="maximum wait in seconds"
    )
    quote = cmd(fund, "quote", "Show the exact TAO or SN132 amount for a payment.")
    quote.add_argument("id")
    quote.add_argument("--sender", required=True, help="public coldkey address")
    quote.add_argument("--hotkey", help="public staking hotkey for SN132")
    pay = cmd(
        fund, "pay", "Review and sign an existing crypto top-up with a local wallet."
    )
    pay.add_argument("id")
    pay.add_argument("--wallet", required=True, help="local Bittensor wallet name")
    pay.add_argument("--hotkey", help="public staking hotkey for SN132")
    pay.add_argument(
        "--max-units",
        type=int,
        help="maximum asset amount in base units for unattended signing",
    )
    pay.add_argument(
        "--max-fee-rao",
        type=int,
        help="maximum estimated fee in RAO for unattended signing",
    )
    pay.add_argument(
        "--yes",
        action="store_true",
        help="use explicit amount and fee limits instead of prompting",
    )
    return root


def print_pricing(snapshot: dict):
    fields = ("id", "input", "output", "cache", "perImage", "context", "miners")
    headers = ("Model", "Input", "Output", "Cached", "Per image", "Context", "Miners")
    rows = [
        [str(row[key]) if row.get(key) is not None else "—" for key in fields]
        for row in snapshot["rows"]
    ]
    table = [headers, *rows]
    widths = [max(map(len, column)) for column in zip(*table)]
    miners = snapshot.get("totalMiners")
    print("USD per million tokens · image rates per image")
    print(
        f"Online miners across the network: {miners if miners is not None else 'unavailable'}"
    )
    for name, *values in table:
        print(
            "  ".join(
                [
                    name.ljust(widths[0]),
                    *(value.rjust(width) for value, width in zip(values, widths[1:])),
                ]
            )
        )
    if not rows:
        print("No matching models.")


def output(obj, machine: bool):
    """Keep JSON stable for scripts and put useful fields first in a terminal."""
    if not machine and isinstance(obj, dict):
        if "catalogAvailable" in obj and "rows" in obj:
            print_pricing(obj)
            return
        if "payment_url" in obj:
            dollars = Decimal(obj["amount_cents"]).scaleb(-2)
            print(
                f"Kitani top-up   USD {dollars:.2f}   {obj['method']}   {obj['status']}"
            )
            print(obj["payment_url"])
            print(f"Track with: kitani fund status {obj['id']} --wait")
            return
        if "verification_url" in obj:
            print(
                f"Open {obj['verification_url']} and confirm code {obj['user_code']}."
            )
            print(f"Return to this terminal and run: {obj['next']}")
            return
        if "balance_usd" in obj:
            print(f"{obj['name']}   {obj['id']}")
            print(
                f"Available credit   USD {obj['balance_usd']:,.6f}".rstrip("0").rstrip(
                    "."
                )
            )
            return
        if obj.get("object") == "list" and isinstance(obj.get("data"), list):
            for model in obj["data"]:
                print(model["id"])
            return
    if isinstance(obj, str) and not machine:
        print(obj)
    else:
        print(json.dumps(obj, ensure_ascii=False, indent=None if machine else 2))


def signup(args, client, profile):
    if client.fingerprint:
        raise ValueError(
            "This CLI already has a fingerprint. Use whoami, or a separate KITANI_CONFIG_DIR."
        )
    grant = profile.get("pending")
    if not grant or grant["deadline"] <= time.time():
        if args.resume:
            raise ValueError("No unexpired approval. Start kitani signup again.")
        grant = client.start_signup()
        grant["deadline"] = time.time() + grant["expires_in"]
        profile.update(pending=grant)
    url = grant["verification_uri_complete"]
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "kitani.ai"
        or parsed.path != "/cli/authorize"
    ):
        raise KitaniError("Kitani returned an unexpected verification URL.")
    public = {
        "status": "pending",
        "verification_url": url,
        "user_code": grant["user_code"],
        "expires_in": max(0, int(grant["deadline"] - time.time())),
        "next": "kitani signup --resume --json",
    }
    if not args.resume:
        if args.no_browser or not sys.stdin.isatty():
            return public
        print(f"Open {url} and confirm code {grant['user_code']}.", file=sys.stderr)
        webbrowser.open(url)
    delay = max(1, grant["interval"])
    while time.time() < grant["deadline"]:
        time.sleep(min(delay, max(0, grant["deadline"] - time.time())))
        if time.time() >= grant["deadline"]:
            break
        try:
            result = client.poll_signup(grant["device_code"])
        except KitaniError as exc:
            if exc.status != 429:
                raise
            delay = max(delay, int(exc.retry_after or 5))
            continue
        if result.get("status") == "approved":
            profile.update(
                fingerprint=result["fingerprint"], api_key=None, pending=None
            )
            return {
                "status": "approved",
                "account_id": result["account_id"],
                "next": "kitani keys create --name agent",
            }
        if result.get("status") != "pending":
            raise KitaniError("Unexpected device authorization response.")
    raise KitaniError(
        "Browser approval expired. Start kitani signup again.", status=410
    )


def execute(args, client, profile):
    if args.action == "signup":
        return signup(args, client, profile)
    if args.action == "login":
        if os.getenv("KITANI_FINGERPRINT"):
            raise ValueError(
                "Unset KITANI_FINGERPRINT before importing a local profile."
            )
        secret = (
            sys.stdin.readline().strip()
            if args.stdin
            else getpass.getpass("Kitani fingerprint: ")
        )
        if not secret:
            raise ValueError("A fingerprint is required.")
        client.fingerprint = secret
        account = client.account()
        profile.update(fingerprint=secret, api_key=None, pending=None)
        return account
    if args.action == "logout":
        profile.update(
            fingerprint=None, api_key=None, key_owner=None, key_id=None, pending=None
        )
        return {"local_profile": "cleared"}
    if args.action in ("whoami", "balance"):
        return client.account()
    if args.action == "models":
        return client.model(args.model_id) if args.model_id else client.models()
    if args.action == "pricing":
        return client.pricing(args.model_id, online_only=args.online)
    if args.action == "keys":
        return manage_keys(args, client, profile)
    if args.action == "chat":
        return chat(args, client)
    return fund(args, client)


def manage_keys(args, client, profile):
    if args.sub == "revoke":
        client.revoke_key(args.id)
        if profile.get("key_id") == args.id:
            profile.update(api_key=None, key_id=None, key_owner=None)
        return {"id": args.id, "status": "revoked"}
    if args.sub == "export":
        value = client.api_key if args.kind == "api-key" else client.fingerprint
        if not value:
            raise ValueError("No matching credential.")
        return value
    result = client.create_key(args.name)
    profile.update(
        api_key=result["api_key"],
        key_id=result["api_key_record"]["id"],
        key_owner=hashlib.sha256(client.fingerprint.encode()).hexdigest(),
    )
    return {"saved": True, "key": result["api_key_record"]}


def chat(args, client):
    prompt = args.prompt
    if prompt is None and not sys.stdin.isatty():
        prompt = sys.stdin.read()
    if not prompt:
        raise ValueError("Supply a prompt or pipe it on stdin.")
    messages = [{"role": "user", "content": prompt}]
    if args.stream:
        for chunk in client.stream_chat(args.model, messages):
            if args.json:
                print(json.dumps(chunk, ensure_ascii=False), flush=True)
            else:
                for choice in chunk.get("choices", []):
                    print(
                        choice.get("delta", {}).get("content") or "", end="", flush=True
                    )
        if not args.json:
            print()
        return None
    result = client.chat(args.model, messages)
    return result if args.json else result["choices"][0]["message"]["content"]


def fund(args, client):
    if args.sub == "link":
        key = args.idempotency_key or client.new_idempotency_key()
        print(f"Top-up request key: {key}", file=sys.stderr)
        method = "alpha" if args.via == "sn132" else args.via
        return {
            **client.payment_link(args.usd, method, idempotency_key=key),
            "idempotency_key": key,
        }
    if args.sub == "quote":
        return client.quote(args.id, args.sender, hotkey=args.hotkey)
    if args.sub == "pay":
        from .wallet import pay

        return pay(client, args)
    deadline = time.monotonic() + args.timeout
    while True:
        result = client.payment(args.id)
        if (
            result["status"]
            in {"paid", "failed", "expired", "refunded", "partially_refunded"}
            or not args.wait
        ):
            return result
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise KitaniError(
                f"Payment {args.id} is {result['status']}. Resume with fund status {args.id}.",
                status=408,
            )
        time.sleep(min(5, remaining))


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    args.json = getattr(args, "json", False)
    try:
        profile = Profile()
        fp = os.environ.get("KITANI_FINGERPRINT") or profile.get("fingerprint")
        key = os.environ.get("KITANI_API_KEY") or (
            profile.get("api_key")
            if fp
            and profile.get("key_owner") == hashlib.sha256(fp.encode()).hexdigest()
            else None
        )
        with Kitani(fingerprint=fp, api_key=key) as client:
            result = execute(args, client, profile)
        if result is not None:
            output(result, args.json)
        return 0
    except (KitaniError, ValueError, OSError, sqlite3.Error) as exc:
        status = getattr(exc, "status", None)
        err = {
            "error": str(exc),
            "http_status": status,
            "retry_after": getattr(exc, "retry_after", None),
        }
        print(json.dumps(err) if args.json else str(exc), file=sys.stderr)
        return {401: 3, 403: 3, 402: 4, 429: 5, 408: 6}.get(status, 1)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
