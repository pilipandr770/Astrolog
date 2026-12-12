import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import MagicMock, patch

import pytest

from app import webhook_auth
from app.config import Config
from app.services import evolution_api, stripe_service


def test_channels_have_different_secrets():
    assert webhook_auth.secret("evolution") != webhook_auth.secret("telegram")


def test_evolution_webhook_is_registered_with_the_secret_header():
    with patch.object(evolution_api.requests, "post", return_value=MagicMock()) as mock_post:
        evolution_api.set_webhook("https://example.test/webhook/evolution")

    sent = mock_post.call_args.kwargs["json"]["webhook"]
    assert sent["headers"] == {webhook_auth.EVOLUTION_HEADER: webhook_auth.secret("evolution")}


def test_stripe_webhook_is_closed_without_a_configured_secret(monkeypatch):
    monkeypatch.setattr(Config, "STRIPE_WEBHOOK_SECRET", "")
    with pytest.raises(ValueError):
        stripe_service.verify_webhook(b"{}", "t=1,v1=abc")
