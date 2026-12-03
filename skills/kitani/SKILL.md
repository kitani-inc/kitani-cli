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

After publication, install from GitHub with `pipx install 'git+https://github.com/kitani-inc/kitani-cli.git'`. From a local checkout use `pipx install .`. Use `kitani --help` and subcommand help for the installed interface. If an older program owns the kitani command, check with `kitani fund --help`. In the virtual environment containing this SDK, `python -m kitani.cli` invokes the correct CLI. In Python import `Kitani` from `kitani`. The base package supports inference, checkout links and browser wallets. Local coldkey signing requires the wallet extra.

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
