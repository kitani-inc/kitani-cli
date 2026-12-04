---
name: kitani
description: Use the Kitani CLI or Python SDK to authorize a terminal, manage inference keys, list models, stream inference, quote TAO or SN132 alpha, create prepaid checkout links, and verify settlement. Use for agents building or running workflows against the Kitani inference API.
---

# Kitani for agents

Kitani sells prepaid inference. A fingerprint controls an account, an inference key spends its available balance, and a payment link allows a payer to fund one particular account. Keep the user's existing account whenever they want to spend its balance.

## Choose your entry point

| What you have | First action |
| --- | --- |
| The user needs the public model catalog | Run `kitani models --json`. Public reads need no signup. |
| An inference key supplied through a secret store | Inject `KITANI_API_KEY` and call the model. |
| A fingerprint or a configured runner | Use `KITANI_FINGERPRINT` or the saved profile. Run `kitani whoami --json` to check the beneficiary before funding. |
| An existing Kitani account on another device | Start CLI signup and have the owner select their existing account in the browser. This terminal will use the same balance. |
| A user wants a new email-less account | Start fingerprint signup. A person completes Turnstile on kitani.ai. The new account starts at zero. |
| A checkout is already in progress | Resume using the existing payment ID. Check its status before initiating another payment. |

Install the published CLI with `pipx install kitani-cli` and update with `pipx upgrade kitani-cli`. Before the first PyPI release, install from GitHub with `pipx install 'git+https://github.com/kitani-inc/kitani-cli.git'`. From a local checkout use `pipx install .`. Use `kitani --help` and subcommand help for the installed interface. If an older program owns the kitani command, check with `kitani fund --help`. In the virtual environment containing this SDK, `python -m kitani.cli` invokes the correct CLI. In Python import `Kitani` from `kitani`. The base package supports inference, checkout links and browser wallets. Local coldkey signing requires the wallet extra.

## Authorize one terminal

```sh
kitani signup --no-browser --json
```

Give the person the returned **verification_url** and **user_code**. Ask them to compare the code, choose fingerprint signup or their existing account, and complete Turnstile. They can close the tab when Kitani confirms approval. The terminal that started signup claims the credential:

```sh
kitani signup --resume --json
kitani whoami --json
```

Resume in the **same profile directory**. A disconnect during approval does not require another signup. Approval lasts ten minutes. The SDK’s `poll_signup` reports pending until approval; wait the advertised interval, normally five seconds. Start a fresh authorization when the grant expires. Interactive terminals can run `kitani signup`.

The fingerprint is the account login secret. Save it in a secret manager before destroying a runner, especially for an account with no email. `kitani keys export fingerprint` deliberately emits the raw credential. Direct it into private storage. Avoid recording secrets in conversation, CI logs or shell tracing. `kitani login --stdin` accepts an existing fingerprint through a pipe. Set `KITANI_CONFIG_DIR` to isolate projects. Local logout removes saved credentials. Server credentials remain active until revoked.

## Choose a model and check its price

Run `kitani pricing --online --json` to see models with reported online miners. For one model, run `kitani pricing MODEL_ID --json`: the matching row includes input, output and cache prices in USD per million tokens, per-image pricing where applicable, context length and miner count. `totalMiners` counts distinct online miners across the network. A null count means coverage data was unavailable; zero means no online miners reported that model. Run `kitani models MODEL_ID --json` for capabilities and the model’s API contract. These reads are public.

## Call inference

```sh
kitani keys create --name inference-worker --json
kitani models --json
kitani chat --model MODEL_ID "Respond in one sentence." --json
kitani chat --model MODEL_ID "Respond in one sentence." --stream --json
```

Create a key when the task needs one. The command saves it and prints its record ID and identifying metadata. Keep that ID for `kitani keys revoke KEY_ID`. Select an actual API model ID from the current catalog. Nonstreaming JSON is an OpenAI-compatible completion. Streaming JSON mode emits one object per line; incremental text is in `choices[].delta.content`. Tool call and usage chunks can contain no text. A timeout after an inference POST can still correspond to a billable request.

In Python reuse one `Kitani` context across requests. Use `chat` for a complete response and `stream_chat` for an iterator. Neither method silently resubmits ambiguous inference requests. An inference key cannot mint account credentials or create payment links.

## Give a payer a checkout link

Record the authorized USD amount, payment method and a stable idempotency key before creating a top-up. Use 16–128 letters, digits, periods, colons, underscores or hyphens per unique payment request. Retry with the same amount, method and key if the response is lost.

```sh
# Generate once per intended top-up. Persist this ID with the order before calling Kitani.
request_id=$(python3 -c 'import uuid; print(uuid.uuid4())')
kitani fund link --usd 10.00 --via paypal --idempotency-key "$request_id" --json
kitani fund status PAYMENT_ID --json
kitani fund status PAYMENT_ID --wait --timeout 180 --json
```

Return the exact **payment_url** to the intended payer, including its hash fragment. Keep **id** for status queries. The link fixes the beneficiary, method and USD amount. The payer never needs the fingerprint. For PayPal they open Kitani checkout and approve at PayPal. For a browser wallet choose `--via tao` or `--via sn132`; the payer connects their wallet on Kitani and reviews the transaction there. Creating a link does not charge anyone. An agent without a wallet should share the existing link and check status. It can skip the quote and sign commands.

A PayPal session already opened can settle even after link expiry. Check the original order before replacing it. Each link accepts USD 5.00–1,000.00 and expires after thirty minutes. `amount_cents` is the credit requested; `charge_cents` is the checkout charge. If the payer changes the method or amount, create a new request with a new key. Creating another link merely because confirmation is delayed can result in two independently payable requests.

## Quote and pay crypto from a terminal

1. Create a link using TAO or SN132 ⴵ. Identify the sending coldkey. For ⴵ also identify the public hotkey holding that coldkey’s SN132 stake.
2. Request a quote with that wallet. The first quote binds the link to the sender and staking hotkey. The API calls SN132 ⴵ `alpha`.
3. Review the amount, estimated fee, recipient and block expiry. A quote expires sooner than its hosted link. Sign the invoice-bound payment through the supported flow. A plain transfer to the displayed recipient lacks the invoice reference.
4. Poll the payment ID through settlement. Give the payer the final status and transaction hash when available.

```sh
kitani fund quote PAYMENT_ID --sender PUBLIC_COLDKEY --json
kitani fund pay PAYMENT_ID --wallet LOCAL_WALLET_NAME
kitani fund status PAYMENT_ID --wait --json
```

For SN132, add `--hotkey PUBLIC_STAKING_HOTKEY` to quote and pay. The quote’s `amount` is the human-readable token amount and `units` is its integer base-unit amount (1 billion per token). `fee_tao` and `fee` give the estimated network fee in TAO and RAO respectively. The wallet signs on Finney mainnet. Its coldkey stays local. Never ask a user for a seed phrase or wallet file.

Unattended signing requires a payment ID, `--yes`, `--max-units` and `--max-fee-rao`. Derive both bounds from the authorized spending instruction and inspected quote. The fee limit applies to the current fee estimate; chain fees can change before inclusion. If a limit is exceeded, let the user decide whether to change it. For a user-owned wallet, sending the hosted link is usually simpler.

## Interpret the result

| Status | Agent action |
| --- | --- |
| pending | The link exists. Give it to the payer or let the existing checkout finish. |
| quoted | A sender-specific quote exists. Check expiry and wallet identity before signing. |
| submitted | A signed transaction is in flight. Poll this payment ID. |
| paid | Kitani has credited the account. Use `kitani balance --json` for the current balance. |
| failed or expired | Check the transaction and payment history before creating a replacement. |
| refunded or partially_refunded | Report the status. Use the current balance for spending decisions. |

A successful command exit means the status query succeeded. Only `paid` confirms that particular top-up. Exit 6 while waiting means the terminal reached its timeout. Resume with the same ID. After a connection loss while submitting a signature or capturing PayPal, query status first. A balance comparison alone is inconclusive because inference may be spending concurrently.

## Rate limits and failures

Honor HTTP 429 and its integer `Retry-After` in seconds. Pause parallel attempts sharing the limited IP or account. Device start and approval each allow 5 attempts per IP per 15 minutes and 20 per day. Pending polls are limited to once per grant per five seconds and 30 per IP per minute. Fingerprint endpoints share 120 requests per account per minute. CLI key creation allows 5 per account per hour; new payment links allow 10 per account per hour. Other authentication, network and model limits can apply simultaneously. Read the [public limits](https://kitani.ai/docs/agents#limits) before planning high-volume jobs.

Exit 3 indicates missing credentials or denied access. Check whether the operation needs a fingerprint or an inference key. Exit 4 means insufficient funded credit. Exit 5 is rate limiting. Exit 1 covers other failures and exit 2 invalid syntax. Only start another authorization when the previous one expires or the credential is lost, revoked, or belongs to the wrong account.

## Direct API integration

Use `https://api.kitani.ai/v1` as the API base. Call `POST /cli/device/start` with an empty object. Keep `device_code` private. Share the returned verification URL and user code. Poll `POST /cli/device/token` with the device code. HTTP 202 means pending. On approval save the returned fingerprint. The website completes human verification. An SDK client never needs a Turnstile secret.

Send the fingerprint as a bearer token to `GET /cli/account`, `POST /cli/keys`, `DELETE /cli/keys/{id}` and the CLI payment endpoints. Use an inference key on `POST /chat/completions`. Creating a checkout uses `POST /cli/payments` with `method` (paypal, tao or alpha), integer `amount_cents`, and `idempotency_key`. Read `GET /cli/payments/{id}` for settlement. Crypto uses `POST /cli/payments/{id}/quote` with sender and optional staking hotkey, then `POST /cli/payments/{id}/submit` with quote ID and the verified payload’s local signature. Prefer the SDK’s terminal command or the hosted extension flow for signing.

## Operate a long-running agent

1. Run `python -m kitani.cli doctor --json` inside the installed environment if a shell resolves a different `kitani` executable. Check the Python path, invoked file, PATH match, profile, and credential sources. `--offline` skips the account lookup. An inference key alone can call inference but cannot identify or administer the account.
2. Label a new device with `kitani signup --name BUILD_RUNNER`. Before funding an email-free account, offer `kitani recovery add EMAIL`. The owner reads their code from email and runs `kitani recovery verify`, or pipes the code into `kitani recovery verify --stdin`. Complete enrollment within ten minutes in the same private profile. Check `kitani recovery status`. For a lost fingerprint, direct the owner to [recover their account](https://kitani.ai/cli/recover) before authorizing a replacement terminal. List existing devices with `kitani terminals list --json` and revoke the identified terminal by its ID.
3. Give each workload a named key. Use `kitani keys create --name WORKLOAD --budget-usd 5.00 --json` with the owner's intended maximum lifetime spend. `kitani keys list --json` returns records, spend, and limits. A key's ceiling and the account's prepaid balance both apply. Use `kitani keys budget KEY_ID --usd 10.00` to update a CLI-issued key when the owner authorizes a new limit. Zero pauses spending. Removing the ceiling requires the explicit `--unlimited` flag. To replace a CLI key’s secret, take its short public fingerprint from `keys list` and run `kitani keys rotate KEY_ID --current-fingerprint SHORT_FINGERPRINT`. This selects the replacement as the profile’s active inference key and keeps the existing spend, history, and budget. If the short fingerprint is stale, list keys again and check which runner is using it. Check both when a funded account gets an insufficient-credit error.
4. Discover eligible models with `kitani pricing --online --capability tools --min-context 128000 --sort input-price --json`. The first row is cheapest by input price among matches; output, cache and image units are separate. Real historical p50 latency includes the whole request, and throughput counts output tokens per elapsed second. Unavailable measurements remain null. Use `api.performance()` to read the sample size and measurement window directly.
5. Send a structured payload with `kitani chat --request-file - --json < request.json`. Supply normal chat fields in the JSON object, including a model and a nonempty array of messages. On tool-capable models, use `tools` and `tool_choice`; inspect returned tool calls before dispatching them. `stream: true` emits one JSON object per line, including tool deltas and usage. Preserve the complete response for your application.
6. Read `kitani usage --since 7d --by key --json` for totals, or `--by model`. Query recent request IDs and charges with `kitani requests --last 10 --since 24h --model MODEL_ID --key KEY_ID --json`. For a stable multi-page time range, pass a fixed ISO start time. Pass `next_cursor` verbatim to `--cursor` with the same filters until it is null.
7. Check completed and pending funding from all channels with `kitani fund history --last 20 --json`. Read or wait for the most recent payment with `kitani fund status --last --wait --json`. If several checkouts overlap, pass the original payment ID. A query with no payments returns `status: no_payments`.

Fingerprint-authenticated read routes are `GET /cli/keys`, `/cli/usage`, `/cli/requests`, `/cli/payments`, `/cli/recovery/email` and `/cli/terminals`, relative to the API base above. Use `group_by` for usage and `limit` for paged lists (1–100). Python exposes `keys()`, `usage(since=..., group_by=...)`, `requests(limit=..., key_id=..., model=..., cursor=...)`, `payment_history()`, and `terminals()`. A dashboard session uses `/account/reports/{keys,usage,requests,payments}`. A fingerprint and an inference key have different authority. The public network performance endpoint is `GET /network/performance`.

### Dashboard session API reference

These existing browser endpoints share the same API base. Use a dashboard session for account settings and role-based workspace or provider operations. For a terminal, use the fingerprint and inference operations above. Keep the dashboard cookie in its browser.

| Dashboard task | HTTP operation |
| --- | --- |
| Overview, balance and usage | `GET /account`, `GET /account/usage` |
| Request diagnostics | `GET /account/requests`, `GET /account/requests/{id}` |
| Usage export | `GET /account/usage/export?start=YYYY-MM-DD&end=YYYY-MM-DD`; end is exclusive, at most 32 days |
| Update a key's budget | `PATCH /account/api-keys/{id}/usage-limit` with `usage_limit_usd` |
| Read a deposit receipt | `GET /billing/deposits/{deposit_id}/receipt` |
| Notification and residence settings | `GET` or `POST /account/notifications` and `/account/residence` |
| Billing preferences and refill | `GET /billing/preferences`, `POST /billing/auto-refill` |
| Workspaces and project access | `GET` or `POST /account/workspaces`, `GET /account/workspaces/{org}`; project, invitation, key, member and webhook operations live under the workspace |
| Provider activity and withdrawals | `GET /account/provider/activity`, `POST /account/withdrawals` for eligible provider accounts |
