"""Tests for confirmation.py. The sample emails are modelled on each service's usual wording; they are not captured mail."""
import json
import os
import stat
import tempfile
import unittest

import confirmation as c

GMAIL_SUBJECT = "(#123456789) Gmail Forwarding Confirmation - Receive Mail from someone@gmail.com"
GMAIL_PLAIN = """someone@gmail.com has requested to automatically forward mail to your email
address newsletters@ingest.example.org.
Confirmation code: 123456789

To allow someone@gmail.com to automatically forward mail to your address,
please click the link below to confirm the request:

https://mail-settings.google.com/mail/vf-%5BAAA%5D-xyz

If you click the link and it appears to be broken, please copy and paste it
into a new browser window.

If you accidentally clicked the link to confirm this request, but you do not
want to allow it, click this link to cancel the confirmation:
https://mail-settings.google.com/mail/uf-%5BAAA%5D-xyz

To learn more about why you might have received this message, please
visit: http://support.google.com/mail/bin/answer.py?answer=184973.
"""
MAILCHIMP_HTML = """<h1>Please Confirm Subscription</h1>
<a href="https://org.us1.list-manage.com/subscribe/confirm?u=1&amp;id=2&amp;e=3">Yes, subscribe me to this list.</a>
<p>If you received this email by mistake, simply delete it.</p>
<a href="https://org.us1.list-manage.com/profile?u=1">update your preferences</a>
<a href="https://org.example/">Our website</a>"""
MAILERLITE_HTML = """<p>Thank you for signing up. Please confirm your email address.</p>
<a href="https://click.mlsend.com/link/c/abc">Confirm subscription</a>
<a href="https://click.mlsend.com/link/c/unsubscribe-def">Unsubscribe</a>"""
SUBSTACK_PLAIN = "Here is your verification code\n\n482913\n\nThis code expires in 10 minutes."


class Detect(unittest.TestCase):
    def test_gmail_forwarding(self):
        r = c.detect(GMAIL_SUBJECT, GMAIL_PLAIN, "")
        self.assertEqual(r["code"], "123456789")
        urls = [u for _, u in r["links"]]
        self.assertEqual(urls, ["https://mail-settings.google.com/mail/vf-%5BAAA%5D-xyz"])

    def test_mailchimp(self):
        r = c.detect("Example Org: Please Confirm Subscription", "", MAILCHIMP_HTML)
        self.assertEqual(r["links"][0][1], "https://org.us1.list-manage.com/subscribe/confirm?u=1&id=2&e=3")
        self.assertFalse(any("profile" in u for _, u in r["links"]))

    def test_mailerlite(self):
        r = c.detect("Please confirm your subscription", "", MAILERLITE_HTML)
        self.assertEqual([u for _, u in r["links"]], ["https://click.mlsend.com/link/c/abc"])

    def test_confirmation_required(self):
        # wording of a real Mailchimp confirmation that the first version missed (2026-11-26), addresses replaced
        plain = ("Please confirm to get the newsletter\n\n------\nClick here to confirm (https://a.us6.list-manage.com/subscribe/confirm?u=1)\n\n"
                 "This is the newsletter you just signed up for at www.example.com/newsletter\n\n"
                 "If you ignore this message, you will not be subscribed.\n\n"
                 "You can read the privacy policy here (https://www.example.com/privacy) : by confirming you agree to this.\n")
        r = c.detect("Example's Newsletter: confirmation required", plain, "")
        self.assertEqual([u for _, u in r["links"]], ["https://a.us6.list-manage.com/subscribe/confirm?u=1"])
        self.assertIsNotNone(c.detect("Example's Newsletter", plain, ""))        # body alone is enough

    def test_substack_code(self):
        r = c.detect("482913 is your Substack verification code", SUBSTACK_PLAIN, "")
        self.assertEqual(r["code"], "482913")

    def test_lone_code(self):
        self.assertEqual(c.detect("Your sign-in code", "Your sign-in code\n\n771204\n", "")["code"], "771204")

    def test_sign_in_link(self):
        r = c.detect("Sign in to The Example", "", '<a href="https://example.org/magic?token=1">Sign in now</a>')
        self.assertEqual(len(r["links"]), 1)

    def test_forwarded_prefix(self):
        self.assertIsNotNone(c.detect("Fwd: Please confirm your subscription", "", MAILERLITE_HTML))

    def test_generic_subject_body_match(self):
        r = c.detect("Welcome!", "Please click here to confirm your subscription:\nhttps://x.example/confirm/1", "")
        self.assertEqual(r["links"][0][1], "https://x.example/confirm/1")

    def test_unrecognised_link_is_flagged(self):
        r = c.detect("Please confirm your subscription", "", '<a href="https://x.example/a1b2">here</a>')
        self.assertTrue(r["guessed"])

    def test_long_newsletter_is_not_diverted(self):
        body = "Please confirm your subscription to democracy. " + "word " * 900 + "https://x.example/confirm"
        self.assertIsNone(c.detect("Confirm your subscription: why it matters", body, ""))

    def test_ordinary_newsletters(self):
        for subject in ("Officials confirm AI summit dates", "THE DIGEST", "Weekly Compass: EU enlargement",
                        "A verification regime for AI", "Chartbook Top Links 2026", "How to sign up allies"):
            self.assertIsNone(c.detect(subject, "Short note with a link https://x.example/story " + "w " * 100, ""), subject)

    def test_no_code_and_no_link(self):
        self.assertIsNone(c.detect("Please confirm your attendance", "Reply to this email.", ""))


class FetchGuard(unittest.TestCase):
    def test_confirm_links_are_never_articles(self):
        self.assertTrue(c.is_confirmation_link("https://org.us1.list-manage.com/subscribe/confirm?u=1", "anything"))
        self.assertTrue(c.is_confirmation_link("https://click.mlsend.com/link/c/abc", "Confirm subscription"))
        self.assertTrue(c.is_confirmation_link("https://x.example/z", "Yes, subscribe me to this list."))
        self.assertTrue(c.is_confirmation_link("https://mail-settings.google.com/mail/vf-x", ""))

    def test_articles_still_fetched(self):
        for anchor in ("Ministers confirm AI summit", "How to verify identity at scale", "Confirmed: the new DPI fund"):
            self.assertFalse(c.is_confirmation_link("https://news.example/story/confirm-ai", anchor), anchor)


class FakeResponse:
    def __init__(self, ok):
        self.ok = ok

    def json(self):
        return {"ok": self.ok}


class Relay(unittest.TestCase):
    def fields(self):
        return {"from": "Org <news@org.example>", "recipient": "org@ingest.example.org",
                "subject": "Please confirm your subscription", "Message-Id": "<1@x>", "body-plain": "x",
                "message-headers": json.dumps([["X-Mailgun-Dkim-Check-Result", "Pass"]])}

    def test_sends_with_previews_off_and_private_copy(self):
        calls = []
        def post(url, **kw):
            calls.append((url, kw["data"]))
            return FakeResponse(True)
        with tempfile.TemporaryDirectory() as d:
            conf = c.detect("Please confirm your subscription", "", MAILERLITE_HTML)
            self.assertEqual(c.handle(conf, self.fields(), d, "T", "1", post=post), "sent")
            files = os.listdir(d)
            self.assertEqual(len(files), 1)
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, files[0])).st_mode), 0o600)
        url, data = calls[0]
        self.assertEqual(len(calls), 1)
        self.assertTrue(url.startswith("https://api.telegram.org/botT/"))       # the only request made
        self.assertEqual(data["disable_web_page_preview"], "true")
        self.assertIn("click.mlsend.com/link/c/abc", data["text"])
        self.assertIn("DKIM): pass", data["text"])

    def test_send_failure_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(c.handle({"code": "1234", "links": []}, self.fields(), d, "", ""), "send-failed")
            with open(os.path.join(d, os.listdir(d)[0])) as f:
                self.assertEqual(json.load(f)["code"], "1234")

    def test_rate_limit(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(c.MAX_PER_HOUR):
                open(os.path.join(d, "%d.json" % i), "w").close()
            self.assertEqual(c.handle({"code": "1", "links": []}, self.fields(), d, "T", "1",
                                      post=lambda *a, **k: self.fail("sent")), "rate-limited")

    def test_long_link_is_never_cut(self):
        long_url = "https://x.example/" + "a" * 5000
        msg = c.format_message({"links": [("Confirm", long_url), ("Confirm", "https://x.example/ok")]}, "a", "b", "s", "pass")
        self.assertNotIn("aaaa", msg)
        self.assertIn("https://x.example/ok", msg)
        self.assertLess(len(msg), 4096)


if __name__ == "__main__":
    unittest.main()
