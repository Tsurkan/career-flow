import base64
import tempfile
import unittest
from pathlib import Path

from app.services.ingest_gmail import (
    _build_gmail_service,
    _compose_gmail_query,
    _detect_provider,
    _extract_candidates,
    _extract_message_payload,
    _is_noise_label,
    _normalize_link,
    _normalize_gmail_job,
    _resolve_stepstone_return_url,
    _resolve_gmail_label_id,
)


def _b64url(s: str) -> str:
    raw = s.encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


class IngestGmailParserTest(unittest.TestCase):
    def test_compose_query_adds_after(self):
        q = _compose_gmail_query("from:alerts", 1700000000)
        self.assertIn("from:alerts", q)
        self.assertIn("after:1699999995", q)

    def test_normalize_link_unwraps_tracking_url(self):
        wrapped = "https://www.google.com/url?q=https%3A%2F%2Fde.indeed.com%2Fviewjob%3Fjk%3D123&sa=D"
        out = _normalize_link(wrapped)
        self.assertTrue(out.startswith("https://de.indeed.com/viewjob"))
        self.assertIn("jk=123", out)

    def test_detect_provider_from_sender(self):
        provider = _detect_provider(
            "StepStone Job Alerts <noreply@stepstone.de>",
            "Neue Jobs",
            [],
        )
        self.assertEqual(provider, "stepstone_email")
        indeed_provider = _detect_provider(
            "Indeed Alerts <alert@indeed.com>",
            "Neue Jobs",
            [],
        )
        self.assertEqual(indeed_provider, "indeed_email")

    def test_extract_payload_and_candidates(self):
        html = (
            '<html><body>'
            '<a href="https://de.indeed.com/viewjob?jk=abc">Python Backend - ACME - Berlin</a>'
            '<a href="https://example.com/unsubscribe">Unsubscribe</a>'
            '</body></html>'
        )
        message = {
            "id": "gmail_msg_1",
            "threadId": "thread_1",
            "internalDate": "1700000100000",
            "payload": {
                "headers": [
                    {"name": "From", "value": "Indeed Alerts <alerts@indeed.com>"},
                    {"name": "Subject", "value": "Indeed jobs"},
                    {"name": "Date", "value": "Mon, 01 Jan 2024 12:00:00 +0000"},
                ],
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64url("plain text")}},
                    {"mimeType": "text/html", "body": {"data": _b64url(html)}},
                ],
            },
        }
        meta = _extract_message_payload(message)
        self.assertEqual(meta.get("gmail_message_id"), "gmail_msg_1")
        self.assertIn("indeed.com", " ".join(meta.get("links") or []))

        candidates = _extract_candidates(meta, "indeed_email")
        self.assertEqual(len(candidates), 1)
        self.assertIn("viewjob", candidates[0]["url"])

    def test_extract_indeed_plain_cards(self):
        plain = (
            "Indeed Job-E-Mail\n\n"
            "2 Jobs in Bensheim, Hessen\n\n"
            "Backend Engineer (m/w/d)\n"
            "ACME GmbH - Berlin\n"
            "Build API and backend platform.\n"
            "Vor 3 Tagen\n"
            "https://de.indeed.com/rc/clk/dl?jk=abc123&from=ja\n\n"
            "Cloud Engineer (m/w/d)\n"
            "Tech Corp - Frankfurt am Main\n"
            "Jetzt direkt bewerben\n"
            "60.000 € pro Jahr\n"
            "Gerade geschaltet\n"
            "https://de.indeed.com/pagead/clk/dl?mo=r&ad=xyz\n\n"
            "Datenschutzerklärung: https://de.indeed.com/legal?hl=de#privacy\n"
        )
        message = {
            "id": "gmail_msg_3",
            "threadId": "thread_3",
            "internalDate": "1700000300000",
            "payload": {
                "headers": [
                    {"name": "From", "value": "Indeed <alert@indeed.com>"},
                    {"name": "Subject", "value": "Indeed jobs"},
                    {"name": "Date", "value": "Mon, 01 Jan 2024 12:00:00 +0000"},
                ],
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64url(plain)}},
                ],
            },
        }
        meta = _extract_message_payload(message)
        candidates = _extract_candidates(meta, "indeed_email")
        self.assertEqual(len(candidates), 2)
        self.assertEqual(candidates[0].get("title"), "Backend Engineer (m/w/d)")
        self.assertEqual(candidates[0].get("company"), "ACME GmbH")
        self.assertEqual(candidates[0].get("location"), "Berlin")
        self.assertIn("rc/clk/dl", candidates[0].get("url") or "")
        self.assertEqual(candidates[1].get("title"), "Cloud Engineer (m/w/d)")
        self.assertEqual(candidates[1].get("salary_text"), "60.000 € pro Jahr")
        self.assertIn("pagead/clk/dl", candidates[1].get("url") or "")

    def test_normalize_gmail_job_keeps_indeed_jk_link_as_received(self):
        row = _normalize_gmail_job(
            "indeed_email",
            {
                "message_id": "m2",
                "gmail_message_id": "g2",
                "gmail_thread_id": "t2",
                "sender": "alert@indeed.com",
                "subject": "Indeed jobs",
                "date_dt": None,
                "plain_text": "",
                "html_text": "",
                "links": [],
            },
            {
                "url": "https://de.indeed.com/rc/clk/dl?jk=abc123def4567890&from=ja",
                "title": "Backend Engineer",
                "company": "ACME GmbH",
                "location": "Berlin",
            },
        )
        self.assertEqual(
            row.get("url"),
            "https://de.indeed.com/rc/clk/dl?jk=abc123def4567890&from=ja",
        )

    def test_extract_indeed_candidates_skip_non_job_links(self):
        html = (
            '<html><body>'
            '<a href="https://de.indeed.com/jobs?q=python">Alle Jobs ansehen</a>'
            '<a href="https://subscriptions.indeed.com/alerts/cancel?token=1">Diese E-Mail abbestellen</a>'
            "</body></html>"
        )
        message = {
            "id": "gmail_msg_4",
            "threadId": "thread_4",
            "internalDate": "1700000400000",
            "payload": {
                "headers": [
                    {"name": "From", "value": "Indeed <alert@indeed.com>"},
                    {"name": "Subject", "value": "Indeed jobs"},
                    {"name": "Date", "value": "Mon, 01 Jan 2024 12:00:00 +0000"},
                ],
                "parts": [
                    {"mimeType": "text/html", "body": {"data": _b64url(html)}},
                ],
            },
        }
        meta = _extract_message_payload(message)
        candidates = _extract_candidates(meta, "indeed_email")
        self.assertEqual(candidates, [])

    def test_noise_label_filter(self):
        self.assertTrue(_is_noise_label("Privacy policy"))
        self.assertTrue(_is_noise_label("Contact us"))
        self.assertFalse(_is_noise_label("Java Backend Developer"))

    def test_extract_stepstone_plain_cards(self):
        plain = (
            "Picked for you!\n\n"
            "Junior Java Developer (m/w/d)\n"
            "https://click.stepstone.de/f/a/job1\n"
            "ACME GmbH\n"
            "Frankfurt am Main\n"
            "Feste Anstellung\n"
            "Homeoffice moeglich, Vollzeit\n"
            "55.000 - 70.000 /Jahr\n"
            "Build backend systems...\n"
            "more\n"
            "https://click.stepstone.de/f/a/more1\n"
            "6 days ago\n\n"
            "Manage all your subscriptions\n"
            "https://click.stepstone.de/f/a/manage\n"
        )
        message = {
            "id": "gmail_msg_2",
            "threadId": "thread_2",
            "internalDate": "1700000200000",
            "payload": {
                "headers": [
                    {"name": "From", "value": "Stepstone Daily Jobs <info@jobagent.stepstone.de>"},
                    {"name": "Subject", "value": "New job opportunities for you"},
                    {"name": "Date", "value": "Mon, 01 Jan 2024 12:00:00 +0000"},
                ],
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64url(plain)}},
                ],
            },
        }
        meta = _extract_message_payload(message)
        candidates = _extract_candidates(meta, "stepstone_email")
        self.assertEqual(len(candidates), 1)
        row = candidates[0]
        self.assertEqual(row.get("title"), "Junior Java Developer (m/w/d)")
        self.assertEqual(row.get("company"), "ACME GmbH")
        self.assertEqual(row.get("location"), "Frankfurt am Main")
        self.assertEqual(row.get("salary_text"), "55.000 - 70.000 /Jahr")
        self.assertEqual(int(row.get("is_remote") or 0), 1)
        self.assertIn("click.stepstone.de/f/a/job1", row.get("url") or "")

    def test_resolve_gmail_label_id_by_name(self):
        class _Exec:
            def execute(self):
                return {
                    "labels": [
                        {"id": "INBOX", "name": "INBOX"},
                        {"id": "Label_123", "name": "Работа рассылки"},
                    ]
                }

        class _Labels:
            def list(self, **_kwargs):
                return _Exec()

        class _Users:
            def labels(self):
                return _Labels()

        class _Service:
            def users(self):
                return _Users()

        label_id = _resolve_gmail_label_id(_Service(), "Работа рассылки")
        self.assertEqual(label_id, "Label_123")


    def test_normalize_gmail_job_keeps_long_stepstone_url(self):
        long_url = "https://click.stepstone.de/f/a/" + ("x" * 1400)
        row = _normalize_gmail_job(
            "stepstone_email",
            {
                "message_id": "m1",
                "gmail_message_id": "g1",
                "gmail_thread_id": "t1",
                "sender": "info@jobagent.stepstone.de",
                "subject": "Daily jobs",
                "date_dt": None,
                "plain_text": "",
                "html_text": "",
                "links": [],
            },
            {
                "url": long_url,
                "title": "Backend Developer",
                "company": "ACME GmbH",
                "location": "Berlin",
            },
        )
        self.assertEqual(row.get("url"), long_url)
        self.assertEqual((row.get("source_meta") or {}).get("extracted_link"), long_url)
        self.assertGreater(len(row.get("url") or ""), 1024)

    def test_resolve_stepstone_return_url_from_redirect(self):
        import app.services.ingest_gmail as mod

        class _Resp:
            status_code = 302
            headers = {
                "Location": (
                    "https://www.stepstone.de/v2/magiclink/exchange?magicLink=abc"
                    "&returnUrl=%2Fjobs----12660776-inline.html%3FCID%3Dxyz"
                )
            }

        old_get = mod._stepstone_helpers.requests.get
        try:
            mod._stepstone_helpers.requests.get = lambda *args, **kwargs: _Resp()
            out = _resolve_stepstone_return_url("https://click.stepstone.de/f/a/some-token")
        finally:
            mod._stepstone_helpers.requests.get = old_get

        self.assertEqual(out, "https://www.stepstone.de/jobs----12660776-inline.html")

    def test_build_gmail_service_resets_invalid_grant_token_and_reauths(self):
        import app.services.ingest_gmail as mod

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            token_path = tmp / "gmail_token.json"
            credentials_path = tmp / "gmail_credentials.json"
            token_path.write_text('{"token":"old"}', encoding="utf-8")
            credentials_path.write_text('{"installed":{}}', encoding="utf-8")

            events: dict[str, object] = {"flow_called": 0}

            class _ExpiredCreds:
                valid = False
                expired = True
                refresh_token = "refresh-token"

                def refresh(self, _request):
                    raise RuntimeError("invalid_grant: Token has been expired or revoked")

                def to_json(self):
                    return '{"token":"expired"}'

            class _FreshCreds:
                valid = True
                expired = False
                refresh_token = "fresh-refresh-token"

                def to_json(self):
                    return '{"token":"fresh"}'

            class _Credentials:
                @staticmethod
                def from_authorized_user_file(path, scopes):
                    self.assertEqual(path, str(token_path))
                    self.assertEqual(scopes, ["https://www.googleapis.com/auth/gmail.readonly"])
                    return _ExpiredCreds()

            class _Flow:
                @staticmethod
                def from_client_secrets_file(path, scopes):
                    self.assertEqual(path, str(credentials_path))
                    self.assertEqual(scopes, ["https://www.googleapis.com/auth/gmail.readonly"])
                    self.assertFalse(token_path.exists())
                    return _Flow()

                def run_local_server(flow_self, port=0):
                    _ = flow_self
                    self.assertEqual(port, 0)
                    events["flow_called"] = int(events["flow_called"] or 0) + 1
                    return _FreshCreds()

            def _build(api_name, api_version, *, credentials=None, cache_discovery=False):
                self.assertEqual(api_name, "gmail")
                self.assertEqual(api_version, "v1")
                self.assertTrue(cache_discovery is False)
                self.assertIsInstance(credentials, _FreshCreds)
                return {"service": "gmail"}

            old_import = mod._import_gmail_sdk
            try:
                mod._import_gmail_sdk = lambda: (_Credentials, object, _Flow, _build)
                service = _build_gmail_service(
                    credentials_file=str(credentials_path),
                    token_file=str(token_path),
                )
            finally:
                mod._import_gmail_sdk = old_import

            self.assertEqual(service, {"service": "gmail"})
            self.assertEqual(events["flow_called"], 1)
            self.assertEqual(token_path.read_text(encoding="utf-8"), '{"token":"fresh"}')

if __name__ == "__main__":
    unittest.main()
