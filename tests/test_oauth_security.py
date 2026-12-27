import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from cryptography.fernet import Fernet

from autoclips_worker.oauth_security import (
    build_oauth_flow,
    decrypt_refresh_token,
    encrypt_refresh_token,
)


class YouTubeOAuthSecurityTests(unittest.TestCase):
    def test_refresh_token_is_encrypted_and_round_trips(self):
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {"AUTOCLIPS_TOKEN_ENCRYPTION_KEY": key}):
            encrypted = encrypt_refresh_token("refresh-token-secret")
            self.assertNotEqual(encrypted, "refresh-token-secret")
            self.assertNotIn("refresh-token-secret", encrypted)
            self.assertEqual(decrypt_refresh_token(encrypted), "refresh-token-secret")

    def test_wrong_encryption_key_fails_closed(self):
        first_key = Fernet.generate_key().decode("ascii")
        second_key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {"AUTOCLIPS_TOKEN_ENCRYPTION_KEY": first_key}):
            encrypted = encrypt_refresh_token("refresh-token-secret")
        with patch.dict(os.environ, {"AUTOCLIPS_TOKEN_ENCRYPTION_KEY": second_key}):
            with self.assertRaises(RuntimeError):
                decrypt_refresh_token(encrypted)

    def test_authorization_url_requests_offline_access_and_nonce(self):
        values = {
            "YOUTUBE_OAUTH_CLIENT_ID": "client-id.apps.googleusercontent.com",
            "YOUTUBE_OAUTH_CLIENT_SECRET": "client-secret",
        }
        with patch.dict(os.environ, values):
            flow = build_oauth_flow(
                "https://clips.example/api/v1/youtube/oauth/callback",
                state="one-time-random-state",
            )
            url, returned_state = flow.authorization_url(
                access_type="offline",
                include_granted_scopes="true",
                prompt="consent",
            )
        query = parse_qs(urlparse(url).query)
        self.assertEqual(returned_state, "one-time-random-state")
        self.assertEqual(query["state"], ["one-time-random-state"])
        self.assertEqual(query["access_type"], ["offline"])
        self.assertEqual(query["prompt"], ["consent"])


if __name__ == "__main__":
    unittest.main()
