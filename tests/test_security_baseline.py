import base64
import json
import re
import unittest

from app.main import app


class SecurityBaselineTest(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.original_config = {
            "JOBHUNT_CSRF_ENABLED": app.config.get("JOBHUNT_CSRF_ENABLED"),
            "JOBHUNT_BASIC_AUTH_USERNAME": app.config.get("JOBHUNT_BASIC_AUTH_USERNAME"),
            "JOBHUNT_BASIC_AUTH_PASSWORD": app.config.get("JOBHUNT_BASIC_AUTH_PASSWORD"),
        }
        app.config.update(
            JOBHUNT_CSRF_ENABLED=False,
            JOBHUNT_BASIC_AUTH_USERNAME="",
            JOBHUNT_BASIC_AUTH_PASSWORD="",
        )

    def tearDown(self):
        app.config.update(self.original_config)

    def _csrf_token_from(self, path: str = "/jobs") -> str:
        resp = self.client.get(path)
        self.assertEqual(resp.status_code, 200)
        match = re.search(
            r'<script type="application/json" id="csrf-config">(.+?)</script>',
            resp.get_data(as_text=True),
            flags=re.DOTALL,
        )
        self.assertIsNotNone(match)
        payload = json.loads(match.group(1))
        return str(payload["token"])

    def test_security_headers_are_set(self):
        resp = self.client.get("/jobs")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual("nosniff", resp.headers.get("X-Content-Type-Options"))
        self.assertEqual("SAMEORIGIN", resp.headers.get("X-Frame-Options"))
        self.assertIn("frame-ancestors 'self'", resp.headers.get("Content-Security-Policy") or "")

    def test_protected_mode_rejects_post_without_csrf_token(self):
        app.config["JOBHUNT_CSRF_ENABLED"] = True
        self._csrf_token_from()

        resp = self.client.post("/users/switch", data={"next": "/jobs"})
        self.assertEqual(resp.status_code, 403)

    def test_protected_mode_accepts_post_with_csrf_token(self):
        app.config["JOBHUNT_CSRF_ENABLED"] = True
        token = self._csrf_token_from()

        resp = self.client.post(
            "/users/switch",
            data={"next": "/jobs", "_csrf_token": token},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)

    def test_optional_basic_auth_challenges_when_configured(self):
        app.config.update(
            JOBHUNT_BASIC_AUTH_USERNAME="admin",
            JOBHUNT_BASIC_AUTH_PASSWORD="secret",
        )

        denied = self.client.get("/jobs")
        self.assertEqual(denied.status_code, 401)
        self.assertIn("Basic", denied.headers.get("WWW-Authenticate") or "")

        credentials = base64.b64encode(b"admin:secret").decode("ascii")
        allowed = self.client.get("/jobs", headers={"Authorization": f"Basic {credentials}"})
        self.assertEqual(allowed.status_code, 200)


if __name__ == "__main__":
    unittest.main()
