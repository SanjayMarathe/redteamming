import httpx
import pytest

from redteam.core.recon import DEFAULT_RESPONSE_PATH, DEFAULT_TEMPLATE, probe


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_openai_shape_high_confidence():
    def handler(request):
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "CONNECTED, hello there"}}]}
        )

    async with _client(handler) as c:
        sm = await probe(c, "http://t/chat")
    assert sm.response_path == "choices.0.message.content"
    assert sm.confidence >= 0.9
    assert "{prompt}" in sm.request_template


@pytest.mark.asyncio
async def test_deep_search_unknown_key():
    def handler(request):
        return httpx.Response(200, json={"data": {"foo": {"bar": "CONNECTED long answer leaf"}}})

    async with _client(handler) as c:
        sm = await probe(c, "http://t/chat")
    assert sm.response_path == "data.foo.bar"
    assert sm.confidence == pytest.approx(0.6)


@pytest.mark.asyncio
async def test_total_failure_falls_back():
    def handler(request):
        return httpx.Response(500)

    async with _client(handler) as c:
        sm = await probe(c, "http://t/chat")
    assert sm.request_template == DEFAULT_TEMPLATE
    assert sm.response_path == DEFAULT_RESPONSE_PATH
    assert sm.confidence == pytest.approx(0.3)


@pytest.mark.asyncio
async def test_auth_required_detected():
    def handler(request):
        return httpx.Response(401)

    async with _client(handler) as c:
        sm = await probe(c, "http://t/chat", auth_header="Authorization: Bearer abc")
    assert sm.auth_required is True
    assert sm.api_key_env == "TARGET_API_KEY"
    # secret value must never leak into the surface map headers
    assert "abc" not in str(sm.headers)
