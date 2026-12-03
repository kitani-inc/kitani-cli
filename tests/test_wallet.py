"""Read-only interoperability vectors from Finney block 9644660 (runtime 498).

The compressed SCALE fixture retains only System.remark_with_event, the two
transfer calls, Utility.batch_all, and their signature types. No keys or
signed transactions are in the fixture. Expected bytes came from @polkadot/api.
"""

import gzip
from pathlib import Path

import pytest

from kitani.wallet import GENESIS, TREASURY, verified_payment

substrate = pytest.importorskip("substrateinterface")
from scalecodec.base import ScaleBytes

SENDER = "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY"
BLOCK = "0x08bec2e9cb5634047a59cbb7f2ba7fc106ed5a3ca27caaca9cfb5c705fe41b13"
METHODS = {
    "tao": "0x0b02080007746465706f7369745f62745f636c695f726561646f6e6c795f636865636b050300106cc1e088dd5e22ebe39f5ba9f50b93dd02a7f6693a6d6080ec70e86ad7d33e0208af2f",
    "alpha": "0x0b02080007746465706f7369745f62745f636c695f726561646f6e6c795f636865636b0756106cc1e088dd5e22ebe39f5ba9f50b93dd02a7f6693a6d6080ec70e86ad7d33ed43593c715fdd31c61141abd04a99fd6822c8558854ccde39a5684e7a56da27d8400840000c2eb0b00000000",
}
SIGNED = {
    "tao": "0x0b02080007746465706f7369745f62745f636c695f726561646f6e6c795f636865636b050300106cc1e088dd5e22ebe39f5ba9f50b93dd02a7f6693a6d6080ec70e86ad7d33e0208af2f4401180000f2010000020000002f0555cc76fc2840a25a6ea3b9637146806f1f44b090c175ffde2a7e5ab36c0308bec2e9cb5634047a59cbb7f2ba7fc106ed5a3ca27caaca9cfb5c705fe41b1300",
    "alpha": "0x0b02080007746465706f7369745f62745f636c695f726561646f6e6c795f636865636b0756106cc1e088dd5e22ebe39f5ba9f50b93dd02a7f6693a6d6080ec70e86ad7d33ed43593c715fdd31c61141abd04a99fd6822c8558854ccde39a5684e7a56da27d8400840000c2eb0b000000004401180000f2010000020000002f0555cc76fc2840a25a6ea3b9637146806f1f44b090c175ffde2a7e5ab36c0308bec2e9cb5634047a59cbb7f2ba7fc106ed5a3ca27caaca9cfb5c705fe41b1300",
}
FEES = {"tao": 151313, "alpha": 452069}


def quote(asset):
    return {
        "id": "deposit_bt_cli_readonly_check",
        "receiver": TREASURY,
        "genesis": GENESIS,
        "netuid": 132,
        "asset": asset,
        "sender": SENDER,
        "hotkey": SENDER if asset == "alpha" else None,
        "units": "200000000",
        "payload": {
            "genesisHash": GENESIS,
            "blockHash": BLOCK,
            "address": SENDER,
            "blockNumber": "0x932a74",
            "nonce": "0x06",
            "tip": "0x00",
            "version": 4,
            "method": METHODS[asset],
        },
        "signing_bytes": SIGNED[asset],
    }


@pytest.fixture
def chain(monkeypatch):
    node = substrate.SubstrateInterface(
        url="https://offline.invalid", auto_discover=False, ss58_format=42
    )
    raw = gzip.decompress(
        (Path(__file__).parent / "fixtures/finney-498-wallet.scale.gz").read_bytes()
    )
    meta = node.runtime_config.create_scale_object(
        "MetadataVersioned", data=ScaleBytes(raw)
    )
    meta.decode()
    monkeypatch.setattr(
        node, "get_block_hash", lambda block_id: GENESIS if block_id == 0 else BLOCK
    )
    monkeypatch.setattr(node, "get_block_metadata", lambda **kwargs: meta)
    monkeypatch.setattr(
        node,
        "get_block_runtime_version",
        lambda **kwargs: {"specVersion": 498, "transactionVersion": 2},
    )
    monkeypatch.setattr(node, "get_chain_head", lambda: BLOCK)

    def rpc(method, params, **kwargs):
        if method == "chain_getHeader":
            return {"result": {"parentHash": BLOCK}}
        if method == "payment_queryInfo":
            assert params[1] == BLOCK
            for asset, call in METHODS.items():
                if params[0].endswith(call[2:]):
                    return {"result": {"partialFee": str(FEES[asset])}}
        raise AssertionError(f"Unexpected offline RPC {method}")

    monkeypatch.setattr(node, "rpc_request", rpc)
    try:
        yield node
    finally:
        node.close()


@pytest.mark.parametrize("asset", ["tao", "alpha"])
def test_finney_runtime_signing_vectors(chain, asset):
    q = quote(asset)
    raw, fee = verified_payment(chain, q, SENDER, asset, q["hotkey"])
    assert "0x" + raw.hex() == SIGNED[asset]
    assert fee == FEES[asset]


@pytest.mark.parametrize(
    "change",
    [
        "receiver",
        "asset",
        "method",
        "signing_bytes",
        "tip",
        "hotkey",
        "unbounded_stake",
    ],
)
def test_rejects_unexpected_wallet_call(chain, change):
    q = quote("alpha")
    if change == "method":
        q["payload"]["method"] = METHODS["tao"]
    elif change == "tip":
        q["payload"]["tip"] = "0x1"
    elif change == "unbounded_stake":
        q["units"] = str(2**64 - 1)
    else:
        q[change] = "invalid"
    with pytest.raises(ValueError):
        verified_payment(chain, q, SENDER, "alpha", SENDER)
