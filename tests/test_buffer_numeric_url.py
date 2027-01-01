"""Regression tests for the Buffer URL returned on 2027-01-01."""
import unittest
from test_buffer_x import m, MemoryRepo, FakeBuffer, NOW

class NumericAccountURLTests(unittest.TestCase):
    def test_numeric_account_url_reconciles_without_resend(self):
        repo, buffer = MemoryRepo(), FakeBuffer()
        config = repo.files[m.CONFIG]
        items = m.articles(repo, NOW)
        row = m.plan(config, items, repo.ledgers(), [], NOW)[0]
        m.send_once(repo, buffer, {"id": "test-channel"}, row)
        buffer.rows[0].update(status="sent",
            externalLink="https://x.com/2137021927323799553/status/2138787652497195477",
            sentAt="2027-01-01T00:01:27Z")
        m.reconcile(repo, buffer.rows, items)
        m.reconcile(repo, buffer.rows, items)
        self.assertEqual(len(buffer.rows), 1)
        record = repo.ledgers()[row["slug"]]
        self.assertEqual(record["status"], "published")
        self.assertEqual(record["sent_at"], "2027-01-01T00:01:27Z")
        self.assertEqual(record["buffer_post_id"], "1")

    def test_other_accounts_and_untrusted_urls_are_rejected(self):
        for url in [
            "https://x.com/999999/status/2138787652497195477",
            "https://x.com/anotheraccount/status/2138787652497195477",
            "https://x.com.evil.example/2137021927323799553/status/2138787652497195477",
            "http://x.com/2137021927323799553/status/2138787652497195477",
            "https://x.com/2137021927323799553/status/not-a-number",
        ]:
            with self.subTest(url=url), self.assertRaises(m.Stop):
                m.record_for({"id":"1","status":"sent","schedulingType":"automatic",
                              "externalLink":url}, {})

    def test_existing_supported_url_formats_remain_valid(self):
        for path in ["moneywelloffice", "i", "i/web"]:
            with self.subTest(path=path):
                row = m.record_for({"id":"1","status":"sent","schedulingType":"automatic",
                    "externalLink":"https://x.com/" + path + "/status/2138787652497195477"}, {})
                self.assertEqual(row["status"], "published")
