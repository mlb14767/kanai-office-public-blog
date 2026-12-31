import copy
import datetime as dt
import importlib.util
import contextlib
import io
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("buffer_x", ROOT / "scripts/buffer_x.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
NOW = m.instant("2026-12-31T18:00:00+09:00")


class MemoryRepo:
    def __init__(self):
        local = m.Local(ROOT)
        self.files = {m.CONFIG: local.read(m.CONFIG)[0]}
        self.files[m.CONFIG]["enabled"] = False
        self.files[m.CONFIG]["legacy_x_writers_paused"] = False
        # Stable fixtures: live articles and dispatch history must not affect unit tests.
        sample = {"title": "事業者向けの確認事項", "summary": "必要な書類を事前に確認しましょう。",
                  "published": "2026-12-29", "status": "published", "sources": [{"path": "https://www.moj.go.jp/"}]}
        self.files["posts.json"] = {"schemaVersion": 1, "posts": [
            {**sample, "slug": slug} for slug in ["immigration-arrival-forms-2027-01-29",
            "employment-conditions-notice-checklist", "article-two", "article-three"]]}
        self.files["legacy-posts.json"] = [
            {**sample, "slug": slug, "published": "2026-12-27"} for slug in [
            "construction-license-renewal-nagano", "first-consultation-checklist", "keishin-w-score", "keishin-machinery-nagano"]]
        for slug in ["employment-conditions-notice-checklist", "keishin-w-score"]:
            self.files[f"dispatch/{slug}-x.json"] = {"slug": slug, "status": "published"}
        self.version = {p: 1 for p in self.files}
        self.conflict = False
        self.fail_after_send = False

    def read(self, path):
        return copy.deepcopy(self.files.get(path)), self.version.get(path)

    def ledgers(self):
        return {v["slug"]: copy.deepcopy(v) for p, v in self.files.items() if p.startswith("dispatch/")}

    def write(self, path, row, expected_sha=None):
        if self.conflict or self.version.get(path) != expected_sha:
            raise m.Stop("Conflict")
        if self.fail_after_send and expected_sha is not None:
            raise m.Stop("GitHub write lost")
        self.files[path] = copy.deepcopy(row)
        self.version[path] = self.version.get(path, 0) + 1
        return self.version[path]


class FakeBuffer:
    def __init__(self):
        self.rows = []
        self.timeout_after_accept = False

    def connect(self, handle):
        return {"id": "test-channel"}

    def posts(self, channel):
        return copy.deepcopy(self.rows)

    def create(self, channel, text, due_at):
        row = {"id": str(len(self.rows) + 1), "text": text, "dueAt": due_at,
               "status": "scheduled", "schedulingType": "automatic", "channelId": channel["id"]}
        self.rows.append(row)
        if self.timeout_after_accept:
            raise m.Stop("Timeout")
        return row


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)
        self.repo, self.buffer = MemoryRepo(), FakeBuffer()
        self.config = self.repo.files[m.CONFIG]
        self.items = m.articles(self.repo, NOW)

    def proposals(self, now=NOW):
        return m.plan(self.config, self.items, self.repo.ledgers(), self.buffer.rows, now)

    def test_nine_am_japan_and_fixed_saturday_copy(self):
        rows = self.proposals()
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["slug"], "immigration-arrival-forms-2027-01-29")
        special = next(r for r in rows if r["slug"] == "construction-license-renewal-nagano")
        self.assertEqual(special["due_at"], "2027-01-02T00:00:00Z")
        self.assertEqual(special["caption"], self.config["reserved_posts"][0]["text"])
        for row in rows:
            self.assertEqual(m.instant(row["due_at"]).astimezone(m.JST).hour, 9)

    def test_historical_and_withdrawn_articles_are_excluded(self):
        for row in self.proposals():
            self.assertNotIn(row["slug"], ["keishin-w-score", "employment-conditions-notice-checklist", "keishin-machinery-nagano"])

    def test_disabled_cutover_cannot_send(self):
        with self.assertRaises(m.Stop):
            m.run("sync", self.repo, self.buffer, NOW)
        self.assertEqual(self.buffer.rows, [])

    def test_existing_pending_never_retried(self):
        item = self.proposals()[0]
        path = f"dispatch/{item['slug']}-x.json"
        self.repo.files[path] = {**item, "provider": "buffer", "status": "pending"}
        with self.assertRaises(m.Stop):
            m.send_once(self.repo, self.buffer, {"id": "test-channel"}, item)
        self.assertEqual(len(self.buffer.rows), 0)

    def test_atomic_claim_conflict_cannot_send(self):
        self.repo.conflict = True
        with self.assertRaises(m.Stop):
            m.send_once(self.repo, self.buffer, {"id": "test-channel"}, self.proposals()[0])
        self.assertEqual(self.buffer.rows, [])

    def test_timeout_after_accept_recovers_without_resend(self):
        self.buffer.timeout_after_accept = True
        row = self.proposals()[0]
        with self.assertRaises(m.Stop):
            m.send_once(self.repo, self.buffer, {"id": "test-channel"}, row)
        self.assertEqual(self.repo.ledgers()[row["slug"]]["status"], "pending")
        m.reconcile(self.repo, self.buffer.rows, self.items)
        self.assertEqual(self.repo.ledgers()[row["slug"]]["status"], "scheduled")
        self.assertEqual(len(self.buffer.rows), 1)

    def test_result_write_failure_does_not_repeat_buffer_mutation(self):
        self.repo.fail_after_send = True
        row = self.proposals()[0]
        with self.assertRaises(m.Stop):
            m.send_once(self.repo, self.buffer, {"id": "test-channel"}, row)
        self.repo.fail_after_send = False
        m.reconcile(self.repo, self.buffer.rows, self.items)
        self.assertEqual(len(self.buffer.rows), 1)
        self.assertEqual(self.repo.ledgers()[row["slug"]]["status"], "scheduled")

    def test_sent_needs_real_url_and_recovers_publication(self):
        row = self.proposals()[0]
        m.send_once(self.repo, self.buffer, {"id": "test-channel"}, row)
        self.buffer.rows[0]["status"] = "sent"
        with self.assertRaises(m.Stop):
            m.reconcile(self.repo, self.buffer.rows, self.items)
        self.buffer.rows[0]["externalLink"] = "https://x.com/moneywelloffice/status/1234567890"
        self.buffer.rows[0]["sentAt"] = row["due_at"]
        m.reconcile(self.repo, self.buffer.rows, self.items)
        self.assertEqual(self.repo.ledgers()[row["slug"]]["status"], "published")

    def test_failed_buffer_post_stops_without_resend(self):
        row = self.proposals()[0]
        m.send_once(self.repo, self.buffer, {"id": "test-channel"}, row)
        self.buffer.rows[0]["status"] = "error"
        with self.assertRaises(m.Stop):
            m.reconcile(self.repo, self.buffer.rows, self.items)
        self.assertEqual(len(self.buffer.rows), 1)

    def test_rerun_does_not_double_reserve_or_fill_same_day(self):
        rows = self.proposals()
        for row in rows:
            m.send_once(self.repo, self.buffer, {"id": "test-channel"}, row)
        self.assertEqual(self.proposals(), [])
        self.assertEqual(len(self.buffer.rows), 3)

    def test_remote_existing_article_and_occupied_day_are_excluded(self):
        row = self.proposals()[0]
        self.buffer.rows = [{"id": "existing", "text": row["caption"], "status": "scheduled", "dueAt": row["due_at"]}]
        self.assertTrue(all(p["slug"] != row["slug"] and p["due_at"] != row["due_at"] for p in self.proposals()))

    def test_no_past_time_and_no_publishing_when_empty(self):
        rows = self.proposals(m.instant("2027-01-01T08:45:00+09:00"))
        self.assertTrue(all(m.instant(r["due_at"]) > m.instant("2027-01-01T09:00:00+09:00") for r in rows))
        self.assertEqual(m.plan(self.config, [], {}, [], NOW), [])

    def test_queue_cap_is_respected(self):
        self.buffer.rows = [{"status": "scheduled", "text": "unrelated"} for _ in range(10)]
        self.assertEqual(self.proposals(), [])

    def test_japanese_and_url_character_budget(self):
        for item in self.items:
            text = m.caption(item)
            self.assertLessEqual(m.weighted_length(text), 280)
            self.assertIn(item["url"], text)
        item = copy.deepcopy(self.items[0])
        item["title"] = "あ" * 200
        with self.assertRaises(m.Stop):
            m.caption(item)

    def test_missing_sources_draft_and_future_articles_are_excluded(self):
        post = self.repo.files["posts.json"]["posts"][0]
        post["status"] = "draft"
        self.assertNotIn(post["slug"], [x["slug"] for x in m.articles(self.repo, NOW)])
        post["status"], post["published"] = "published", "2030-01-01"
        self.assertNotIn(post["slug"], [x["slug"] for x in m.articles(self.repo, NOW)])


if __name__ == "__main__":
    unittest.main()
