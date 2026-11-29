"""In-memory stand-in for the GitHub Issues REST API used by the sink tests. No network.

Shapes follow the GitHub REST docs read on 2026-11-29 (issues, comments, labels; Link-header
pagination). Failures can be injected per call: `fail(method, path_regex, response_or_exc)`
replaces the next matching call. A call that is "applied then failed" (the write happens but
the client sees an error) is `fail(..., apply_first=True)`.
"""

from __future__ import annotations

import json
import re
from urllib.parse import parse_qs, urlparse

from requests.structures import CaseInsensitiveDict

API = "https://api.github.com"


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code = status
        self.headers = CaseInsensitiveDict({"Content-Type": "application/json", **(headers or {})})
        self.content = b"" if body is None and status == 204 else json.dumps(body).encode()


class FakeGitHub:
    def __init__(self, repo="owner/sandbox", per_page_override=None):
        self.repo = repo
        self.base = f"{API}/repos/{repo}"
        self.issues: dict[int, dict] = {}
        self.comments: dict[int, list[dict]] = {}
        self.labels: dict[str, dict] = {}
        self.next_number = 1
        self.next_comment = 1000
        self.calls: list[tuple[str, str]] = []
        self.failures: list[tuple[str, re.Pattern, object, bool]] = []
        self.headers: dict = {}
        self.trust_env = True
        self.per_page_override = per_page_override
        self.login = "svc-bot"  # the account behind the token

    # ---- test helpers ---------------------------------------------------------------------
    def fail(self, method, path_regex, outcome, apply_first=False):
        self.failures.append((method, re.compile(path_regex), outcome, apply_first))

    def add_issue(self, title, body, labels, state="open"):
        n = self.next_number
        self.next_number += 1
        self.issues[n] = {
            "number": n,
            "title": title,
            "body": body,
            "labels": [{"name": x} for x in labels],
            "state": state,
            "created_at": "2026-11-29T00:00:00Z",
            "user": {"login": self.login},
        }
        self.comments[n] = []
        for name in labels:
            self.labels.setdefault(name, {"name": name})
        return n

    def writes(self):
        return [c for c in self.calls if c[0] != "GET"]

    # ---- requests.Session interface -------------------------------------------------------
    def get(self, url, params=None, timeout=None, allow_redirects=True):
        return self._handle("GET", url, params or {}, None)

    def request(self, method, url, json=None, timeout=None, allow_redirects=True):
        return self._handle(method, url, {}, json)

    def _handle(self, method, url, params, body):
        parsed = urlparse(url)
        path = parsed.path.replace(f"/repos/{self.repo}", "", 1)
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        query.update({k: str(v) for k, v in params.items()})
        self.calls.append((method, path))
        for i, (m, rx, outcome, apply_first) in enumerate(self.failures):
            if m == method and rx.fullmatch(path):
                del self.failures[i]
                if apply_first:
                    self._route(method, path, query, body)
                if isinstance(outcome, BaseException):
                    raise outcome
                return outcome
        return self._route(method, path, query, body)

    def _route(self, method, path, query, body):
        if method == "GET" and path == "/labels":
            return self._page(list(self.labels.values()), path, query)
        if method == "POST" and path == "/labels":
            if body["name"] in self.labels:
                return Resp(422, {"message": "Validation Failed"})
            self.labels[body["name"]] = {"name": body["name"]}
            return Resp(201, {"name": body["name"]})
        if method == "GET" and path == "/issues":
            wanted = query.get("labels")
            items = [
                i
                for i in sorted(self.issues.values(), key=lambda x: x["number"])
                if not wanted or wanted in [x["name"] for x in i["labels"]]
            ]
            return self._page(items, path, query)
        if method == "POST" and path == "/issues":
            n = self.add_issue(body["title"], body["body"], body["labels"])
            return Resp(201, dict(self.issues[n]))
        m = re.fullmatch(r"/issues/(\d+)", path)
        if m:
            n = int(m.group(1))
            if n not in self.issues:
                return Resp(404, {"message": "Not Found"})
            if method == "GET":
                return Resp(200, dict(self.issues[n]))
            if method == "PATCH":
                self.issues[n]["body"] = body["body"]
                self.issues[n]["labels"] = [{"name": x} for x in body["labels"]]
                return Resp(200, dict(self.issues[n]))
        m = re.fullmatch(r"/issues/(\d+)/comments", path)
        if m:
            n = int(m.group(1))
            if method == "GET":
                return self._page(self.comments[n], path, query)
            if method == "POST":
                ts = "2026-11-29T00:00:00Z"
                c = {
                    "id": self.next_comment,
                    "body": body["body"],
                    "user": {"login": self.login},
                    "created_at": ts,
                    "updated_at": ts,
                }
                self.next_comment += 1
                self.comments[n].append(c)
                return Resp(201, c)
        m = re.fullmatch(r"/issues/(\d+)/lock", path)
        if m and method == "PUT":
            self.issues[int(m.group(1))]["locked"] = True
            return Resp(204)
        return Resp(404, {"message": "Not Found"})

    def _page(self, items, path, query):
        per = self.per_page_override or int(query.get("per_page", 30))
        page = int(query.get("page", 1))
        chunk = items[(page - 1) * per : page * per]
        headers = {}
        if page * per < len(items):
            nq = {**query, "page": str(page + 1)}
            q = "&".join(f"{k}={v}" for k, v in nq.items())
            headers["Link"] = f'<{self.base}{path}?{q}>; rel="next"'
        return Resp(200, chunk, headers)
