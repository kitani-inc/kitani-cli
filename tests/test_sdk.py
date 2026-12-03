import json
from decimal import Decimal

import httpx
import pytest

from kitani import Kitani, KitaniError
from kitani.client import usd_cents


def mock(handler):
    return httpx.Client(
        base_url="https://api.kitani.ai/v1/", transport=httpx.MockTransport(handler)
    )


def test_credentials_and_idempotency():
    requests = []

    def handle(r):
        requests.append(
            (r.url.path, r.headers.get("Authorization"), json.loads(r.content or "{}"))
        )
        return httpx.Response(200, json={})

    with (
        mock(handle) as http,
        Kitani(client=http, fingerprint="fp-test", api_key="sk-test") as client,
    ):
        client.models()
        client.account()
        client.chat("example", [{"role": "user", "content": "test"}])
        for _ in range(2):
            client.payment_link("10.01", "tao", idempotency_key="same-checkout-001")
    assert [r[1] for r in requests] == [
        None,
        "Bearer fp-test",
        "Bearer sk-test",
        "Bearer fp-test",
        "Bearer fp-test",
    ]
    assert (
        requests[-1]
        == requests[-2]
        == (
            "/v1/cli/payments",
            "Bearer fp-test",
            {
                "amount_cents": 1001,
                "method": "tao",
                "idempotency_key": "same-checkout-001",
            },
        )
    )


@pytest.mark.parametrize(
    "amount", ["NaN", "inf", "4.99", "1000.01", "10.009", "-16", "hello"]
)
def test_invalid_amounts(amount):
    with pytest.raises(ValueError):
        usd_cents(amount)


def test_decimal():
    assert usd_cents(Decimal("9.99")) == 999


def test_rate_limit():
    def limit(r):
        return httpx.Response(
            429, headers={"Retry-After": "60"}, json={"error": {"message": "Slow down"}}
        )

    with (
        mock(limit) as http,
        Kitani(client=http) as client,
        pytest.raises(KitaniError) as info,
    ):
        client.models()
    assert info.value.status == 429 and info.value.retry_after == "60"


@pytest.mark.parametrize(
    "data,success",
    [
        (b': ping\n\ndata: {"choices":[]}\n\ndata: [DONE]\n\n', True),
        (b'data: {"choices":[]}\n\n', False),
        (b'data: {"error":{"message":"failed"}}\n\n', False),
    ],
)
def test_stream(data, success):
    with (
        mock(lambda r: httpx.Response(200, content=data)) as http,
        Kitani(client=http, api_key="sk") as client,
    ):
        stream = client.stream_chat("m", [])
        if success:
            assert list(stream) == [{"choices": []}]
        else:
            with pytest.raises(KitaniError):
                list(stream)


def test_invalid_id_rejected_before_network():
    with (
        mock(lambda r: pytest.fail("unexpected request")) as http,
        Kitani(client=http) as client,
        pytest.raises(ValueError),
    ):
        client.payment("../admin")


def test_pricing_uses_public_snapshot_without_credentials():
    def handle(request):
        assert str(request.url) == "https://kitani.ai/api/pricing"
        assert (
            "authorization" not in request.headers and "cookie" not in request.headers
        )
        return httpx.Response(
            200,
            json={
                "catalogAvailable": True,
                "totalMiners": 2,
                "rows": [
                    {"id": "org/model", "miners": 2, "input": 0.003},
                    {"id": "org/other", "miners": 0},
                ],
            },
        )

    with (
        httpx.Client(
            transport=httpx.MockTransport(handle),
            headers={"Authorization": "Bearer test"},
            cookies={"session": "test"},
        ) as http,
        Kitani(client=http) as api,
    ):
        snapshot = api.pricing(online_only=True)
        assert snapshot["totalMiners"] == 2
        assert snapshot["rows"] == [{"id": "org/model", "miners": 2, "input": 0.003}]
        assert api.pricing("org/other")["rows"][0]["miners"] == 0
        with pytest.raises(KitaniError) as info:
            api.pricing("org/missing")
        assert info.value.status == 404


def test_unknown_miner_counts_remain_unknown():
    with (
        mock(
            lambda _: httpx.Response(
                200,
                json={
                    "catalogAvailable": True,
                    "totalMiners": None,
                    "rows": [{"id": "org/m", "miners": None}],
                },
            )
        ) as http,
        Kitani(client=http) as api,
    ):
        assert api.pricing()["rows"][0]["miners"] is None
        with pytest.raises(KitaniError) as info:
            api.pricing(online_only=True)
        assert info.value.status == 503


def test_get_model():
    def handle(request):
        assert request.url.path == "/v1/models/org/m.v1"
        return httpx.Response(200, json={"id": "org/m.v1"})

    with mock(handle) as http, Kitani(client=http) as api:
        assert api.model("org/m.v1")["id"] == "org/m.v1"
        with pytest.raises(ValueError):
            api.model("../admin")
