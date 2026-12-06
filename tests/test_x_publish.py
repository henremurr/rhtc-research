import os
import time
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from starlette.requests import Request

from app.options.api import DASHBOARD_SESSION_COOKIE
from app.options.dashboard_passkeys import ORIGIN, prepare_store, publish_binding
from app.options.publish_jobs import publish_digest
from app.options.security_state import security_store
from main import app

from app.options.x_publish import compose_x_post, missing_x_settings, oauth1_header
from app.options import x_publish


def test_compose_x_post_stays_within_limit_and_includes_link():
    url = "https://example.com/story"
    text = compose_x_post("A" * 600, url, "AI/I")
    assert len(text) <= 280
    assert url in text
    assert "#AI #Infrastructure" in text
    assert text.startswith("A")


def test_x_settings_and_oauth_header():
    values = {
        "X_API_KEY": "consumer-key",
        "X_API_SECRET": "consumer-secret",
        "X_ACCESS_TOKEN": "access-token",
        "X_ACCESS_TOKEN_SECRET": "access-secret",
    }
    with patch.dict(os.environ, values, clear=False):
        assert missing_x_settings() == []
        header = oauth1_header("POST", "https://api.x.com/2/tweets")
    assert header.startswith("OAuth ")
    assert 'oauth_consumer_key="consumer-key"' in header
    assert 'oauth_signature_method="HMAC-SHA1"' in header
    assert 'oauth_signature="' in header


def test_successful_x_publish_returns_the_created_post_without_repeating_request(tmp_path):
    calls = []
    saved = AsyncMock()
    title = "A major contract"
    video_url = "https://www.youtube.com/watch?v=video123"
    story_url = "https://example.com/story"
    peak = "DS/I"
    artwork_theme = "policy_power_news"
    digest = publish_digest("x", title, video_url, peak, story_url, artwork_theme)

    class FakeResponse:
        status_code = 201

        def __init__(self, identifier):
            self.identifier = identifier

        def json(self):
            return {"data": {"id": self.identifier}}

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return FakeResponse("media123" if url == x_publish.MEDIA_UPLOAD_URL else "1900123456789")

    password = "isolated-test-dashboard-password"
    credentials = {
        "RHTC_DATA_DIR": str(tmp_path),
        "RHTC_DASHBOARD_PASSWORD": password,
        "RHTC_PASSKEY_MODE": "legacy",
        "RAILWAY_ENVIRONMENT_ID": "",
        "X_API_KEY": "consumer-key",
        "X_API_SECRET": "consumer-secret",
        "X_ACCESS_TOKEN": "access-token",
        "X_ACCESS_TOKEN_SECRET": "access-secret",
    }
    path = "/options/api/x/publish"
    body = {"title": title, "url": video_url, "peak": peak, "story_url": story_url, "artwork_theme": artwork_theme}
    with (
        patch.dict(os.environ, credentials, clear=False),
        patch.object(x_publish.httpx, "AsyncClient", FakeClient),
        patch.object(x_publish, "oauth1_header", return_value="OAuth test"),
        patch.object(x_publish, "mark_news_x_published", new=saved),
    ):
        client = TestClient(app, base_url=ORIGIN)
        headers = {"origin": ORIGIN}
        assert client.post(path, json=body, headers=headers).status_code == 401
        login = client.post("/options/auth/login", json={"password": password}, headers=headers)
        assert login.status_code == 200
        assert client.post(path, json=body, headers=headers).status_code == 403

        request = Request({"type": "http", "headers": [
            (b"cookie", f"{DASHBOARD_SESSION_COOKIE}={client.cookies[DASHBOARD_SESSION_COOKIE]}".encode()),
        ]})
        purpose = f"approved:{publish_binding(request, digest)}"
        with security_store() as db:
            prepare_store(db)
            for approval in ("first-approval", "second-approval"):
                db.execute("INSERT INTO passkey_challenge VALUES (?, ?, ?, ?)",
                           (approval, purpose, b"", int(time.time()) + 60))

        published = client.post(path, json={**body, "approval": "first-approval"}, headers=headers)
        assert published.status_code == 200, published.text
        assert client.post(path, json={**body, "approval": "first-approval"}, headers=headers).status_code == 403
        retry = client.post(path, json={**body, "approval": "second-approval"}, headers=headers)
        assert retry.status_code == 200, retry.text
        assert retry.json() == published.json()

    assert published.json()["post_id"] == "1900123456789"
    assert published.json()["url"] == "https://x.com/i/web/status/1900123456789"
    assert [url for url, _ in calls] == [x_publish.MEDIA_UPLOAD_URL, x_publish.CREATE_POST_URL]
    assert calls[0][1]["files"]["media"][0].endswith(".jpg")
    assert calls[1][1]["json"]["media"] == {"media_ids": ["media123"]}
    saved.assert_awaited_once()
    assert saved.await_args.args[0].url == story_url
    assert saved.await_args.args[0].post_id == "1900123456789"
