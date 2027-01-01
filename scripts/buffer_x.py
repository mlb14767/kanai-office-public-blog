#!/usr/bin/env python3
"""Schedule public blog announcements through Buffer; never retry an uncertain send.

Credentials are read only from environment variables. No paid AI or X API is used.
The GitHub dispatch record is durably created BEFORE any Buffer mutation.
"""
import argparse
import base64
import copy
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

REPOSITORY = "mlb14767/kanai-office-public-blog"
SITE = "https://moneywell-kanai-office-ueda.jp"
CONFIG = "automation/x-buffer.json"
JST = ZoneInfo("Asia/Tokyo")
POST_FIELDS = "id text status dueAt sentAt externalLink channelId schedulingType"


class Stop(RuntimeError):
    """A safe, non-secret diagnostic for the Actions summary."""


def instant(value):
    result = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise Stop("Timezone is missing")
    return result


def iso(value):
    return value.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def request(url, token, method="GET", payload=None, allow_404=False):
    headers = {"Authorization": "Bearer " + token,
               "User-Agent": "kanai-office-blog-buffer/1", "Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        if allow_404 and error.code == 404:
            return None
        # Never print response bodies, headers or credentials.
        raise Stop(f"{urllib.parse.urlsplit(url).hostname}: HTTP {error.code}; no automatic retry") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        raise Stop(f"{urllib.parse.urlsplit(url).hostname}: response unknown; no automatic retry") from None


class GitHub:
    def __init__(self, token):
        self.token = token
        self.base = f"https://api.github.com/repos/{REPOSITORY}/contents/"

    def read(self, path):
        row = request(self.base + path + "?ref=main", self.token, allow_404=True)
        if row is None:
            return None, None
        return json.loads(base64.b64decode(row["content"])), row["sha"]

    def ledgers(self):
        rows = request(self.base + "dispatch?ref=main", self.token, allow_404=True) or []
        result = {}
        for row in rows:
            if row["name"].endswith("-x.json"):
                value, _ = self.read(row["path"])
                result[value["slug"]] = value
        return result

    def write(self, path, value, expected_sha=None):
        payload = {
            "message": "Record X delivery: " + value["slug"], "branch": "main",
            "content": base64.b64encode((json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()).decode()
        }
        if expected_sha is not None:
            payload["sha"] = expected_sha
        request(self.base + path, self.token, "PUT", payload)
        actual, sha = self.read(path)
        if actual != value:
            raise Stop("Dispatch write could not be verified; no Buffer request sent")
        return sha


class Local:
    def __init__(self, root):
        self.root = Path(root)

    def read(self, path):
        p = self.root / path
        return (json.loads(p.read_text()), None) if p.exists() else (None, None)

    def ledgers(self):
        return {v["slug"]: v for p in (self.root / "dispatch").glob("*-x.json")
                for v in [json.loads(p.read_text())]}


class Buffer:
    def __init__(self, token):
        self.token = token
        self.calls = 0

    def query(self, query):
        self.calls += 1
        if self.calls > 14:
            raise Stop("Buffer request budget reached; stopped within free usage budget")
        data = request("https://api.buffer.com", self.token, "POST", {"query": query})
        if data.get("errors") or not data.get("data"):
            raise Stop("Buffer GraphQL error; check API permissions/schema. No automatic retry")
        return data["data"]

    def connect(self, handle):
        orgs = self.query("query { account { organizations { id limits { scheduledPosts channels } } } }")["account"]["organizations"]
        matches = []
        for org in orgs:
            query = "query { channels(input: {organizationId: %s}) {id name service externalLink isDisconnected isLocked isQueuePaused} }" % json.dumps(org["id"])
            for ch in self.query(query)["channels"]:
                if ch["service"] == "twitter" and ch["name"].lstrip("@").lower() == handle:
                    ch["organizationId"] = org["id"]
                    ch["limits"] = org["limits"]
                    matches.append(ch)
        if len(matches) != 1:
            raise Stop("Exactly one connected X @moneywelloffice channel is required")
        ch = matches[0]
        if ch["isDisconnected"] or ch["isLocked"] or ch["isQueuePaused"]:
            raise Stop("Buffer X channel is disconnected, locked or paused")
        print("Buffer limits: " + json.dumps(ch["limits"]))
        return ch

    def posts(self, channel):
        result, after = [], None
        for _ in range(9):
            tail = "" if after is None else ", after: " + json.dumps(after)
            query = ("query { posts(first:100%s,input:{organizationId:%s,filter:{channelIds:[%s]}}) "
                     "{edges{node{%s}} pageInfo{hasNextPage endCursor}} }") % (
                         tail, json.dumps(channel["organizationId"]), json.dumps(channel["id"]), POST_FIELDS)
            page = self.query(query)["posts"]
            result.extend(edge["node"] for edge in (page["edges"] or []))
            if not page["pageInfo"]["hasNextPage"]:
                return result
            after = page["pageInfo"]["endCursor"]
        raise Stop("Buffer history is too large to verify within the free request budget")

    def create(self, channel, text, due_at):
        query = ("mutation { createPost(input:{channelId:%s,text:%s,schedulingType:automatic,"
                 "mode:customScheduled,dueAt:%s}) {__typename ... on PostActionSuccess {post{%s}} "
                 "... on MutationError {message}} }") % (
                     json.dumps(channel["id"]), json.dumps(text, ensure_ascii=False), json.dumps(due_at), POST_FIELDS)
        value = self.query(query)["createPost"]
        if value.get("__typename") != "PostActionSuccess" or not value.get("post"):
            raise Stop("Buffer declined the reservation; pending record retained for inspection")
        return value["post"]


def weighted_length(text):
    """Conservative X bound: non-ASCII=2, URLs=23; may overcount, never undercount."""
    text = unicodedata.normalize("NFC", text)
    parts = re.split(r"(https://[^\s]+)", text)
    return sum(23 if s.startswith("https://") else sum(1 if ord(c) < 128 else 2 for c in s) for s in parts)


def caption(article):
    base = "【金井事務所ブログ】\n" + article["title"]
    tail = "\n" + article["url"] + "\n出典・詳細は記事内へ"
    if weighted_length(base + tail) > 280:
        raise Stop("Article title is too long for X: " + article["slug"])
    # Include only a complete sentence, rather than truncating a legal qualification.
    sentence = re.split(r"(?<=。)", article.get("summary", ""))[0]
    if sentence and weighted_length(base + "\n" + sentence + tail) <= 280:
        base += "\n" + sentence
    return base + tail


def articles(repo, now):
    modern, _ = repo.read("posts.json")
    legacy, _ = repo.read("legacy-posts.json")
    if not modern or modern.get("schemaVersion") != 1 or not isinstance(legacy, list):
        raise Stop("Blog data schema is invalid")
    result, seen = [], set()
    for old, rows in [(True, legacy), (False, modern["posts"])]:
        for raw in rows:
            item = copy.deepcopy(raw)
            slug = item["slug"]
            if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
                raise Stop("Unsafe article slug")
            if slug in seen:
                raise Stop("Duplicate article slug: " + slug)
            seen.add(slug)
            if not old and item.get("status") != "published":
                continue
            if dt.date.fromisoformat(item["published"]) > now.astimezone(JST).date():
                continue
            if not old and not item.get("sources"):
                continue
            if any(c in item["title"] for c in ["\x00", "\r", "\n"]) or re.search(r"https?://|@", item["title"] + item.get("summary", "")):
                raise Stop("Unexpected URL/mention/control character in article text: " + slug)
            item["url"] = SITE + (f"/blog/{slug}/" if old else f"/blog/article/?slug={slug}")
            result.append(item)
    return result


def match_post(article, text, post):
    if post["text"] == text:
        return True
    # Keep the original article URL intact: no link shortener configured in Buffer.
    links = re.findall(r"https://[^\s]+", post["text"])
    return article["url"] in links


def validate_config(config):
    if (config.get("schemaVersion") != 1 or config.get("timezone") != "Asia/Tokyo"
            or config.get("hour") != 9 or config.get("handle") != "moneywelloffice"
            or config.get("queue_days") != 3):
        raise Stop("Unexpected configuration; review before publishing")


def plan(config, items, ledgers, remote, now):
    validate_config(config)
    now = now.astimezone(JST)
    reserved = {r["slug"]: r for r in config.get("reserved_posts", []) if instant(r["due_at"]) > now}
    priority = config.get("priority_slugs", [])
    rank = {slug: i for i, slug in enumerate(priority)}
    candidates = []
    for index, item in enumerate(items):
        slug = item["slug"]
        if slug in config["blocked_slugs"] or slug in ledgers:
            continue  # Every existing state is a lock, including failed/unknown.
        text = reserved[slug]["text"] if slug in reserved else caption(item)
        if any(match_post(item, text, p) for p in remote):
            continue
        candidates.append((rank.get(slug, len(rank)), item["published"], index, item, text))
    candidates.sort(key=lambda row: row[:3])
    occupied = set()
    for p in list(ledgers.values()) + remote:
        for key in ("due_at", "dueAt", "sentAt"):
            if p.get(key):
                occupied.add(instant(p[key]).astimezone(JST).date())
    queued = sum(p.get("status") not in ("sent", "error", "draft") for p in remote)
    capacity = max(0, 10 - queued)
    output = []
    for day in range(4):
        due = (now + dt.timedelta(days=day)).replace(hour=9, minute=0, second=0, microsecond=0)
        if due <= now + dt.timedelta(minutes=30):
            continue
        if due.date() in occupied:
            continue
        if due > (now + dt.timedelta(days=3)).replace(hour=9, minute=0, second=0, microsecond=0):
            continue
        fixed = [r for r in reserved.values() if instant(r["due_at"]).astimezone(JST).date() == due.date()]
        available = [c for c in candidates if (c[3]["slug"] == fixed[0]["slug"] if fixed else c[3]["slug"] not in reserved)]
        if not available:
            continue
        selected = available[0]
        candidates.remove(selected)
        if len(output) >= min(capacity, config["queue_days"]):
            break
        item, text = selected[3:]
        if weighted_length(text) > 280:
            raise Stop("Approved text exceeds X character limit")
        output.append({"slug": item["slug"], "article_url": item["url"], "caption": text, "due_at": iso(due)})
    return output


def record_for(post, previous):
    if post.get("schedulingType") != "automatic":
        raise Stop("Unexpected reminder-based Buffer post; inspect manually")
    if post["status"] == "sent":
        if not re.fullmatch(r"https://(?:x|twitter)\.com/(?:moneywelloffice|2137021927323799553|i|i/web)/status/\d+", post.get("externalLink") or ""):
            raise Stop("Buffer says sent, but the public X URL is unverified")
        status = "published"
    elif post["status"] == "scheduled":
        status = "scheduled"
    else:
        raise Stop("Buffer post needs inspection: " + post["status"] + "; no resend")
    row = {**previous, "status": status, "buffer_post_id": post["id"]}
    if post.get("externalLink"):
        row["url"] = post["externalLink"]
    if post.get("sentAt"):
        row["sent_at"] = post["sentAt"]
    return row


def reconcile(repo, remote, items):
    known = {a["slug"]: a for a in items}
    for slug, row in repo.ledgers().items():
        if row.get("provider") != "buffer" or row["status"] == "published":
            continue
        matches = [p for p in remote if p["id"] == row.get("buffer_post_id")
                   or (slug in known and match_post(known[slug], row["caption"], p))]
        if len(matches) != 1:
            raise Stop("Unresolved dispatch record: " + slug + "; no resend")
        actual = record_for(matches[0], row)
        if actual != row:
            path = f"dispatch/{slug}-x.json"
            current, sha = repo.read(path)
            if current != row:
                raise Stop("Concurrent dispatch update; stopped")
            repo.write(path, actual, sha)
        print(f"{slug}: {actual['status']} {actual.get('url', '')}")


def send_once(repo, buffer, channel, entry):
    path = "dispatch/" + entry["slug"] + "-x.json"
    current, _ = repo.read(path)
    if current is not None:
        raise Stop("Dispatch already exists: " + entry["slug"])
    pending = {**entry, "platform": "x", "provider": "buffer", "status": "pending"}
    sha = repo.write(path, pending)  # atomic create; a concurrent writer cannot win twice
    # Any failure after this point deliberately leaves a durable pending lock.
    post = buffer.create(channel, entry["caption"], entry["due_at"])
    if post.get("text") != entry["caption"] or post.get("channelId") != channel["id"] or instant(post["dueAt"]) != instant(entry["due_at"]):
        raise Stop("Buffer reservation differs from requested content/channel/time; inspect pending")
    row = record_for(post, pending)
    repo.write(path, row, sha)
    print(entry["slug"] + ": reserved for " + instant(entry["due_at"]).astimezone(JST).isoformat())


def run(mode, repo, buffer, now):
    config, _ = repo.read(CONFIG)
    validate_config(config)
    items = articles(repo, now)
    remote, channel = [], None
    if mode != "plan":
        channel = buffer.connect(config["handle"])
        remote = buffer.posts(channel)
        print("Buffer connection verified: X @moneywelloffice")
        print("Buffer existing posts: " + json.dumps([
            {k: p.get(k) for k in ("id", "status", "dueAt", "externalLink")}
            for p in remote], ensure_ascii=False))
    if mode == "sync":
        if not config["enabled"] or not config["legacy_x_writers_paused"]:
            raise Stop("Cutover is not enabled; old X writers must be paused first")
        reconcile(repo, remote, items)
    proposals = plan(config, items, repo.ledgers(), remote, now)
    print(json.dumps({"mode": mode, "publishing_enabled": config["enabled"], "planned": proposals}, ensure_ascii=False, indent=2))
    if mode == "sync":
        for proposal in proposals:
            latest, _ = repo.read(CONFIG)
            if latest != config:
                raise Stop("Configuration changed during run; stopped")
            # Confirm the article remains published and unchanged before reserving.
            current_items = {x["slug"]: x for x in articles(repo, now)}
            original = next(x for x in items if x["slug"] == proposal["slug"])
            if current_items.get(proposal["slug"]) != original:
                raise Stop("Article changed during run; retry on next scheduled run")
            send_once(repo, buffer, channel, proposal)
    return proposals


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["plan", "check", "sync"])
    parser.add_argument("--root", default=".")
    args = parser.parse_args()
    if args.mode == "plan":
        repo, buffer = Local(args.root), None
    else:
        if not os.environ.get("BUFFER_API_KEY") or not os.environ.get("GH_TOKEN"):
            raise Stop("BUFFER_API_KEY or GitHub Actions token is not configured")
        repo, buffer = GitHub(os.environ["GH_TOKEN"]), Buffer(os.environ["BUFFER_API_KEY"])
    run(args.mode, repo, buffer, dt.datetime.now(dt.timezone.utc))


if __name__ == "__main__":
    try:
        main()
    except Stop as error:
        print("STOP: " + str(error), file=sys.stderr)
        sys.exit(1)
