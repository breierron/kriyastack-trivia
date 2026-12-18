"""Read public ceremony records and render a report without executing source text."""

import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import URLError
from urllib.request import (
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
)

REPO = "breierron/kriyastack-trivia"
GITHUB = f"https://github.com/{REPO}"
WIKI = f"{GITHUB}/wiki"
API = f"https://api.github.com/repos/{REPO}"
INDEXES = F"{WIKI}/Standups", f"{WIKI}/Ceremonies"
PAGE = re.compile(
    re.escape(WIKI)
    + r"/((?:Standup|Retrospective|Reflection|Learning-Pass|Decision)-"
    + r"(\d{4}-\d{2}-\d{2})(?:-[A-Za-z0-9-]{1,72})?)"
)
WORK = re.compile(
    re.escape(GITHUB) + r"/(issues|pull)/([1-9]\d{0,8})(?:#issuecomment-([1-9]\d{0,17}))?"
)
API_WORK = re.compile(
    re.escape(API) + r"/(?:(?:issues|pulls)/[1-9]\d{0,8}|issues/comments/[1-9]\d{0,17})"
)
HEADER = "Manan: the light header, showing three observations joined into one reflection."
BYTE_LIMIT = 4 * 1024 * 1024
LINK_LIMIT = 48


class EvidenceError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Do not contact a new destination, even if the original URL was public.
        return None


def read_public(url):
    if url not in INDEXES and not (PAGE.fullmatch(url) or API_WORK.fullmatch(url)):
        raise EvidenceError("unsupported source URL")
    opener = build_opener(ProxyHandler({}), NoRedirect())
    request = Request(url, headers={"User-Agent": "lab-and-logic-manan/1"})
    with opener.open(request, timeout=4) as response:
        if response.geturl() != url:
            raise EvidenceError("unexpected source destination")
        expected = "application/json" if API_WORK.fullmatch(url) else "text/html"
        if response.headers.get_content_type() != expected:
            raise EvidenceError("unexpected source format")
        data = response.read(BYTE_LIMIT + 1)
    if len(data) > BYTE_LIMIT:
        raise EvidenceError("source is too large")
    return data.decode("utf-8")


class WikiBody(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.depth = 0
        self.found = False
        self.links = []
        self.items = []
        self.item = None
        self.ordered = 0
        self.heading = None
        self.in_sources = False
        self.feed(html)
        if not self.found or self.depth:
            raise EvidenceError("expected public Wiki body was not found")

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif attrs.get("id") == "wiki-body":
                self.depth = 1
                self.found = True
        if not self.depth:
            return
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.heading = []
        if tag == "ol":
            self.ordered += 1
        if tag == "li":
            self.item = (self.ordered > 0, self.in_sources, [], [])
        if tag == "a" and attrs.get("href"):
            link = attrs["href"]
            if link.startswith("/") and not link.startswith("//"):
                link = "https://github.com" + link
            self.links.append(link)
            if self.item is not None:
                self.item[3].append(link)

    def handle_data(self, data):
        if self.depth and self.item is not None:
            self.item[2].append(data)
        if self.depth and self.heading is not None:
            self.heading.append(data)

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == "div":
            self.depth -= 1
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"} and self.heading is not None:
            self.in_sources = "".join(self.heading).strip() == "Sources"
            self.heading = None
        elif tag == "ol":
            self.ordered -= 1
        elif tag == "li" and self.item is not None:
            ordered, in_sources, text, links = self.item
            self.items.append((ordered, in_sources, "".join(text).strip(), links))
            self.item = None


def previous_week(today):
    monday = today - timedelta(days=today.weekday())
    return monday - timedelta(days=7), monday


def linked_work(links):
    return {match.groups() for url in links if (match := WORK.fullmatch(url))}


def blocker_source(text, links, sources):
    heading, _, detail = text.partition(":")
    if heading not in {"Open work and blockers", "Blocked"}:
        return None
    detail = detail.strip()
    source = re.search(r"\(Source ([1-9]\d{0,2})\)\s*$", detail, re.I)
    if source:
        position = int(source[1]) - 1
        if position >= len(sources):
            return None
        links = [*links, *sources[position]]
        detail = detail[:source.start()].strip()
    if (
        not re.match(
            r"^(?:(?:[A-Za-z0-9 #'-]+\s)?(?:is blocked|stopped before)|"
            r"blocked (?:by|on)|waiting (?:for|on))\b",
            detail,
            re.I,
        )
        or len(re.findall(r"[.!?](?:\s|$)|;", detail)) > (1 if detail.endswith(".") else 0)
        or re.search(r"\b(?:not|no longer|unblocked|resolved|might|could|or)\b", detail, re.I)
    ):
        return None
    matches = linked_work(links)
    if len(matches) == 1:
        record = next(iter(matches))
        if record[0] == "issues":
            return record
    return None


def collect(start, end, fetch=read_public):
    entries = {}
    for index in INDEXES:
        for link in WikiBody(fetch(index)).links:
            match = PAGE.fullmatch(link)
            if match:
                try:
                    day = date.fromisoformat(match[2])
                except ValueError:
                    continue
                if start <= day < end:
                    entries[link] = day
    if len(entries) > LINK_LIMIT:
        raise EvidenceError("too many ceremony records")

    sightings = defaultdict(dict)
    work = set()
    reviewed = 0
    for url, day in sorted(entries.items()):
        page = WikiBody(fetch(url))
        if not any(
            re.fullmatch(rf"Snapshot:\s*{day}T\d{{2}}:\d{{2}}:\d{{2}}Z", text)
            for ordered, _, text, _ in page.items if not ordered
        ):
            continue
        reviewed += 1
        work.update(linked_work(page.links))
        sources = [links for ordered, in_sources, _, links in page.items if ordered and in_sources]
        for ordered, _, text, links in page.items:
            if not ordered and (source := blocker_source(text, links, sources)):
                sightings[source].setdefault(day, url)
    if len(work) > LINK_LIMIT:
        raise EvidenceError("too many linked work items")

    verified = {}
    for kind, number, comment in sorted(work, key=lambda item: (*item[:2], item[2] or "")):
        endpoint = "issues" if kind == "issues" else "pulls"
        key = kind, number
        if key in verified:
            continue
        record = json.loads(fetch(f"{API}/{endpoint}/{number}"))
        if (
            record.get("html_url") != f"{GITHUB}/{kind}/{number}"
            or record.get("number") != int(number)
            or (kind == "issues" and "pull_request" in record)
            or record.get("state") not in {"open", "closed"}
        ):
            raise EvidenceError("linked work could not be verified")
        verified[key] = record["state"]

    by_issue = defaultdict(dict)
    for (kind, number, comment), days in sightings.items():
        if comment:
            record = json.loads(fetch(f"{API}/issues/comments/{comment}"))
            parent = f"{GITHUB}/{kind}/{number}"
            if (
                record.get("id") != int(comment)
                or record.get("html_url") != f"{parent}#issuecomment-{comment}"
                or record.get("issue_url") != f"{API}/issues/{number}"
            ):
                raise EvidenceError("linked comment could not be verified")
        for day, url in days.items():
            by_issue[number].setdefault(day, url)
    return reviewed, by_issue, verified


def reflection(start, end, fetch=read_public, label=None):
    title = f"### {label}" if label else "### Previous reporting week"
    lines = [title, "", f"**Window (UTC):** {start} through {end - timedelta(days=1)}.", ""]
    try:
        reviewed, sightings, verified = collect(start, end, fetch)
    except (EvidenceError, URLError, OSError, ValueError, AttributeError):
        return "\n".join(lines + ["**Insufficient evidence:** public inputs could not be verified."])
    repeated = [
        (number, days)
        for number, days in sightings.items()
        if len(days) >= 2 and verified.get(("issues", number)) == "open"
    ]
    if not repeated:
        return "\n".join(lines + [
            "**Insufficient evidence:** no verified open issue appeared in the blocker sections "
            "of ceremony records on two distinct dates in this window.",
            "",
            f"Reviewed dated pages: {reviewed}. Verified linked Issues/PRs: {len(verified)}.",
        ])

    number, days = min(repeated, key=lambda item: (-len(item[1]), int(item[0])))
    evidence = ", ".join(f"[{day}]({url})" for day, url in sorted(days.items()))
    return "\n".join(lines + [
        f"**Observation:** [Issue #{number}]({GITHUB}/issues/{number}) is open and "
        f"was cited in blocker sections on {evidence}.",
        "",
        "**Possible explanation:** The dependency may still be unresolved; repeated reporting "
        "alone does not establish the cause.",
        "",
        "**One change worth trying:** In the next standup, record the specific evidence "
        "that would clear this blocker, then check it at the following standup.",
    ])


def trial_summary():
    from trial import run

    return run()


def main():
    mode = os.environ.get("MANAN_EVIDENCE", "fixtures")
    if mode not in {"fixtures", "public"}:
        raise SystemExit("unsupported Manan mode")
    start, end = previous_week(datetime.now(timezone.utc).date())
    content = trial_summary() if mode == "fixtures" else reflection(start, end)
    header = f"![{HEADER}]({GITHUB}/raw/main/assets/headers/manan-wiki-light.svg)"
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as summary:
        summary.write(f"## Manan reflection\n\n{header}\n\n{content}\n")


if __name__ == "__main__":
    main()
