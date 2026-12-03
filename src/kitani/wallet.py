"""Optional local wallet integration. Import chain libraries only for terminal payments."""

from __future__ import annotations

import re
import sys
from contextlib import contextmanager
from decimal import Decimal
from functools import partial

from .client import KitaniError

GENESIS = "0x2f0555cc76fc2840a25a6ea3b9637146806f1f44b090c175ffde2a7e5ab36c03"
TREASURY = "5CSEvx7KDfj47iSkwQoNVaT1WWkfw3uDmJgmNZZsAMQaJpgs"
RPC = "https://entrypoint-finney.opentensor.ai"


@contextmanager
def finney():
    from substrateinterface import SubstrateInterface

    # HTTPS avoids downloading the complete runtime metadata in a single WS frame.
    chain = SubstrateInterface(url=RPC, ss58_format=42, auto_discover=False)
    session = chain.transport.session
    session.request = partial(session.request, timeout=(10, 60))
    try:
        yield chain
    finally:
        session.close()
        chain.close()


def verified_payment(
    chain, quote: dict, sender: str, asset: str, hotkey: str | None
) -> tuple[bytes, int]:
    """Independently encode the two permitted calls using Finney runtime metadata."""
    from substrateinterface import Keypair

    p = quote["payload"]
    if (
        quote["receiver"] != TREASURY
        or quote["genesis"] != GENESIS
        or quote["netuid"] != 132
        or p["genesisHash"] != GENESIS
        or chain.get_block_hash(0) != GENESIS
        or p["address"] != sender
        or quote["sender"] != sender
        or quote["asset"] != asset
        or not re.fullmatch(r"deposit_bt_[A-Za-z0-9_-]{1,64}", quote["id"])
        or not 0 < int(quote["units"]) < 2**63
        or p["version"] != 4
        or int(p["tip"], 16) != 0
    ):
        raise ValueError(
            "The quote does not match this wallet, asset, network, or Kitani recipient."
        )
    block = int(p["blockNumber"], 16)
    block_hash = chain.get_block_hash(block)
    if block_hash != p["blockHash"]:
        raise ValueError("Quote block differs from Finney.")
    memo = chain.compose_call(
        "System",
        "remark_with_event",
        {"remark": "0x" + quote["id"].encode().hex()},
        block_hash,
    )
    if asset == "tao":
        transfer = chain.compose_call(
            "Balances",
            "transfer_keep_alive",
            {"dest": TREASURY, "value": int(quote["units"])},
            block_hash,
        )
    elif asset == "alpha" and hotkey and quote["hotkey"] == hotkey:
        transfer = chain.compose_call(
            "SubtensorModule",
            "transfer_stake",
            {
                "destination_coldkey": TREASURY,
                "hotkey": hotkey,
                "origin_netuid": 132,
                "destination_netuid": 132,
                "alpha_amount": int(quote["units"]),
            },
            block_hash,
        )
    else:
        raise ValueError(
            "SN132 payments require the hotkey holding the sender’s stake."
        )
    batch = chain.compose_call(
        "Utility", "batch_all", {"calls": [memo, transfer]}, block_hash
    )
    if str(batch.data) != p["method"]:
        raise ValueError("Quoted calls differ from the expected Kitani deposit.")
    # The service uses a 32-block mortal transaction and zero tip. Never sign an
    # opaque blob supplied by the service. Refuse new runtime layouts on mismatch.
    expected = bytes(
        chain.generate_signature_payload(
            batch,
            era={"period": 32, "current": block},
            nonce=int(p["nonce"], 16),
            tip=0,
        ).data
    )
    if "0x" + expected.hex() != quote["signing_bytes"]:
        raise ValueError(
            "Signing bytes do not match the locally reconstructed payment."
        )
    # A zero-filled signature is sufficient for the read-only payment_queryInfo RPC.
    # Estimate the same call, nonce and mortality that the wallet will sign.
    unsigned = chain.create_signed_extrinsic(
        call=batch,
        keypair=Keypair(ss58_address=sender),
        nonce=int(p["nonce"], 16),
        era={"period": 32, "current": block},
        tip=0,
        signature=bytes(64),
    )
    info = chain.rpc_request("payment_queryInfo", [str(unsigned.data), block_hash])[
        "result"
    ]
    fee = int(info["partialFee"])
    if fee < 0:
        raise ValueError("Finney returned an invalid fee estimate.")
    return expected, fee


def pay(client, args):
    try:
        from bittensor_wallet import Wallet
    except ImportError as exc:
        raise ValueError(
            "Terminal signing requires the optional kitani-cli[wallet] dependencies."
        ) from exc
    if args.yes and (args.max_units is None or args.max_fee_rao is None):
        raise ValueError("Unattended signing requires --max-units and --max-fee-rao.")
    if not args.yes and not sys.stdin.isatty():
        raise ValueError(
            "Use an interactive terminal or specify --yes and both spending limits."
        )
    payment = client.payment(args.id)
    if payment["status"] not in ("pending", "quoted"):
        return payment
    asset = payment["method"]
    if asset not in ("tao", "alpha") or (asset == "alpha" and not args.hotkey):
        raise ValueError(
            "Choose a TAO payment or supply --hotkey for an SN132 payment."
        )
    try:
        wallet = Wallet(name=args.wallet)
        sender = wallet.coldkeypub.ss58_address
        quote = client.quote(args.id, sender, hotkey=args.hotkey)
        if quote["cents"] != payment["amount_cents"]:
            raise ValueError("Quote USD value differs from the payment.")
        units, fee = int(quote["units"]), int(quote["fee"])
        if (
            fee < 0
            or (args.max_units is not None and units > args.max_units)
            or (args.max_fee_rao is not None and fee > args.max_fee_rao)
        ):
            raise ValueError("The quote exceeds your amount or fee limit.")
        with finney() as chain:
            payload, network_fee = verified_payment(
                chain, quote, sender, asset, args.hotkey
            )
        fee = max(fee, network_fee)
        if args.max_fee_rao is not None and fee > args.max_fee_rao:
            raise ValueError(
                "The independently estimated network fee exceeds your fee limit."
            )
        symbol = "TAO" if asset == "tao" else "SN132 ⴵ"
        print(
            f"Pay {Decimal(units).scaleb(-9):f} {symbol} for USD {Decimal(quote['cents']).scaleb(-2):.2f}"
            f"\nFrom {sender}\nTo   {TREASURY}\nEstimated fee {Decimal(fee).scaleb(-9):f} TAO",
            file=sys.stderr,
        )
        if not args.yes:
            print("Sign this payment? [y/N] ", end="", file=sys.stderr, flush=True)
            if input().strip().lower() not in {"y", "yes"}:
                return {"id": args.id, "status": "unsigned"}
        signer = wallet.coldkey
        if signer.ss58_address != sender or signer.crypto_type not in (0, 1):
            raise ValueError("Select a matching ed25519 or sr25519 coldkey.")
        signature = "0x" + (bytes([signer.crypto_type]) + signer.sign(payload)).hex()
    except (ValueError, KitaniError):
        raise
    except Exception as exc:
        raise KitaniError(
            "Could not prepare or sign the payment. Check your local wallet and Finney connection."
        ) from exc
    return {"id": args.id, **client.submit(args.id, quote["id"], signature)}
