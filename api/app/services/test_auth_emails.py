import importlib.util
import re
import unittest
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[3] / "deploy"


def rendered(template: str, invited: bool) -> str:
    return re.sub(r"\{\{ if \.Data\.invite \}\}(.*?)\{\{ else \}\}(.*?)\{\{ end \}\}", lambda m: m[1 if invited else 2], template, flags=re.S)


class ConfirmationEmail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("auth_emails", DEPLOY / "auth_emails.py")
        cls.emails = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.emails)
        cls.subject, cls.html = cls.emails.build("confirmation")

    def test_an_invited_person_is_told_to_accept_and_not_to_upload(self):
        mail = rendered(self.html, invited=True)
        for words in ("قبول الدعوة", "Accept invitation", "{{ .ConfirmationURL }}"):
            self.assertIn(words, mail)
        for words in ("ترفع", "upload", "Health Score", "وين عم تخسر", "{{ if", "{{ else", "{{ end"):
            self.assertNotIn(words, mail)

    def test_somebody_opening_their_own_shop_reads_what_they_read_before(self):
        mail = rendered(self.html, invited=False)
        for words in ("ترفع أول ملف", "upload your first file", "وين عم تخسر", "{{ .ConfirmationURL }}"):
            self.assertIn(words, mail)
        for words in ("قبول الدعوة", "Accept invitation", "{{ if", "{{ else", "{{ end"):
            self.assertNotIn(words, mail)

    def test_it_gives_the_time_the_link_really_lasts(self):
        """Supabase ends these links after `mailer_otp_exp`, set to 3600 seconds."""
        for words in ("صالح لمدة ساعة وحدة", "valid for 1 hour"):
            self.assertIn(words, self.html)
        self.assertNotIn("24", re.sub(r"<[^>]+>", "", self.html))

    def test_the_saved_copy_is_the_one_the_script_builds(self):
        self.assertEqual((DEPLOY / "emails" / "confirmation.html").read_text(encoding="utf-8"), self.html)
