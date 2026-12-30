"""Reusable fake providers (entirely fictional data) for driving CareerOS without any network.

``FakeWorld.install(monkeypatch)`` replaces ``httpx.request`` with a router that emulates the Gmail API, Microsoft
Graph, GitHub REST (+ device flow) and LinkedIn (OAuth, OpenID userinfo, /rest/posts). Every call is recorded so
tests can assert what was (not) written externally. ``install_fake_llm`` replaces ``complete_json`` everywhere.
"""
from __future__ import annotations

import base64
import json
import re
import sys
import time
from email import policy
from email.parser import BytesParser
from email.utils import formatdate
from urllib.parse import unquote, urlparse

import httpx

MODEL = {"model": "fake-model", "provider_id": "fake", "provider": "fake"}
AUTH_HOSTS = ("oauth2.googleapis.com", "login.microsoftonline.com", "www.linkedin.com", "github.com")


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _resp(method, url, status=200, body=None, headers=None):
    request = httpx.Request(method, url)
    if body is None:
        return httpx.Response(status, headers=headers, content=b"", request=request)
    return httpx.Response(status, json=body, headers=headers, request=request)


def _params(value) -> dict:
    out: dict = {}
    items = value.items() if isinstance(value, dict) else (value or [])
    for k, v in items:
        out.setdefault(k, []).append(v)
    return {k: v[0] if len(v) == 1 else v for k, v in out.items()}


class FakeWorld:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self.token_requests: list[tuple[str, dict]] = []
        # Gmail
        self.gmail: dict[str, dict] = {}
        self.gmail_sent: list[dict] = []
        self.gmail_drafts: list[dict] = []
        self._gid = 0
        # Microsoft Graph
        self.graph: dict[str, dict] = {}
        self.graph_sent: list[dict] = []
        self._mid = 0
        # GitHub
        self.gh_user = {"login": "jordan-rivera-dev", "name": "Jordan Rivera", "bio": "dev", "blog": "", "location": "Springfield",
                        "company": "", "hireable": None, "twitter_username": None, "email": None,
                        "avatar_url": "https://avatars.example/jr.png", "html_url": "https://github.com/jordan-rivera-dev",
                        "public_repos": 2, "followers": 3, "following": 1, "created_at": "2020-01-01T00:00:00Z"}
        self.gh_repos: dict[str, dict] = {}
        self.gh_files: dict[tuple[str, str], dict] = {}
        self.gh_device_approved = False
        self.gh_device_polls = 0
        self._sha = 0
        self.add_repo("jordan-rivera-dev/route-planner", "Route stuff", ["python"], "Python")
        self.add_repo("jordan-rivera-dev/acme-dashboard", "", [], "JavaScript")
        self.gh_files[("jordan-rivera-dev/route-planner", "README.md")] = {"content": "# route-planner\nOld readme.", "sha": "sha-0"}
        # LinkedIn
        self.li_posts: list[dict] = []
        self.li_scope = "openid profile email w_member_social"
        self.li_profile = {"sub": "li-sub-8842", "name": "Jordan Rivera", "given_name": "Jordan", "family_name": "Rivera",
                           "email": "jordan.rivera@acme.example", "picture": "https://media.example/jr.jpg"}

    # ---------- install ----------
    def install(self, monkeypatch) -> "FakeWorld":
        monkeypatch.setattr(httpx, "request", self.request)
        return self

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        parsed = urlparse(url)
        host, path = parsed.hostname, unquote(parsed.path)
        if host == "gmail.googleapis.com":
            return self._gmail(method, url, path, kwargs)
        if host == "graph.microsoft.com":
            return self._graph(method, url, path, kwargs)
        if host == "oauth2.googleapis.com" or host == "login.microsoftonline.com":
            return self._mail_token(method, url, host, kwargs)
        if host == "api.github.com":
            return self._github(method, url, path, kwargs)
        if host == "github.com":
            return self._github_device(method, url, path, kwargs)
        if host in ("www.linkedin.com", "api.linkedin.com"):
            return self._linkedin(method, url, path, kwargs)
        raise AssertionError(f"unexpected network call: {method} {url}")

    @property
    def writes(self) -> list[tuple[str, str, dict]]:
        """State-changing calls to provider APIs (excludes OAuth/device handshakes)."""
        return [c for c in self.calls if c[0] != "GET" and urlparse(c[1]).hostname not in AUTH_HOSTS]

    def writes_to(self, *needles: str) -> list[tuple[str, str, dict]]:
        return [c for c in self.writes if any(n in c[1] for n in needles)]

    # ---------- mail OAuth ----------
    def _mail_token(self, method, url, host, kwargs):
        data = kwargs.get("data") or {}
        self.token_requests.append((host, dict(data)))
        assert data.get("grant_type") in ("authorization_code", "refresh_token")
        if data["grant_type"] == "authorization_code":
            assert data.get("code_verifier") and data.get("code") == "fake-auth-code"
        if host == "oauth2.googleapis.com":
            scope = "https://www.googleapis.com/auth/gmail.modify"
        else:
            scope = "Mail.ReadWrite Mail.Send offline_access"
        return _resp(method, url, 200, {"access_token": f"fake-{host}-access", "refresh_token": "fake-refresh",
                                         "expires_in": 3600, "scope": scope, "token_type": "Bearer"})

    # ---------- Gmail ----------
    def add_gmail(self, sender, subject, body, to="jordan.rivera@acme.example", labels=("INBOX", "UNREAD"), date=None,
                  thread=None) -> str:
        self._gid += 1
        mid = f"gm{self._gid:04d}"
        self.gmail[mid] = {"id": mid, "threadId": thread or f"th{self._gid:04d}", "labels": list(labels), "from": sender,
                           "to": to, "subject": subject, "body": body, "date": date or formatdate(time.time() - 3600),
                           "message_id": f"<{mid}@mail.example>", "references": ""}
        return mid

    def _gmail_full(self, m):
        headers = [{"name": "From", "value": m["from"]}, {"name": "To", "value": m["to"]},
                   {"name": "Subject", "value": m["subject"]}, {"name": "Date", "value": m["date"]},
                   {"name": "Message-ID", "value": m["message_id"]}]
        if m["references"]:
            headers.append({"name": "References", "value": m["references"]})
        return {"id": m["id"], "threadId": m["threadId"], "labelIds": m["labels"], "snippet": m["body"][:100],
                "payload": {"mimeType": "multipart/alternative", "headers": headers, "parts": [
                    {"mimeType": "text/plain", "body": {"data": _b64(m["body"])}},
                    {"mimeType": "text/html", "body": {"data": _b64(f"<p>{m['body']}</p>")}}]}}

    def _gmail(self, method, url, path, kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer fake-oauth2.googleapis.com-access", "bad Gmail token"
        base = "/gmail/v1/users/me/"
        rest = path[len(base):]
        params = _params(kwargs.get("params"))
        if rest == "messages" and method == "GET":
            return _resp(method, url, 200, {"messages": [{"id": m["id"], "threadId": m["threadId"]}
                                                         for m in self._gmail_filter(params)]})
        if rest == "messages/send" and method == "POST":
            raw = kwargs["json"]["raw"]
            parsed = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
            self._gid += 1
            mid = f"sent{self._gid:04d}"
            record = {"id": mid, "to": parsed["To"], "subject": parsed["Subject"], "body": parsed.get_content().strip(),
                      "in_reply_to": parsed["In-Reply-To"], "threadId": kwargs["json"].get("threadId")}
            self.gmail_sent.append(record)
            return _resp(method, url, 200, {"id": mid, "threadId": record["threadId"] or mid, "labelIds": ["SENT"]})
        if rest == "drafts" and method == "POST":
            self.gmail_drafts.append(kwargs["json"])
            return _resp(method, url, 200, {"id": f"dr{len(self.gmail_drafts)}", "message": {"id": "dm1"}})
        m = re.fullmatch(r"messages/([^/]+)(?:/(modify|trash))?", rest)
        if m and m.group(1) in self.gmail:
            msg = self.gmail[m.group(1)]
            if method == "GET" and not m.group(2):
                return _resp(method, url, 200, self._gmail_full(msg))
            if method == "POST" and m.group(2) == "modify":
                body = kwargs["json"]
                for lab in body.get("addLabelIds", []):
                    if lab not in msg["labels"]:
                        msg["labels"].append(lab)
                msg["labels"] = [x for x in msg["labels"] if x not in body.get("removeLabelIds", [])]
                return _resp(method, url, 200, self._gmail_full(msg))
            if method == "POST" and m.group(2) == "trash":
                msg["labels"] = ["TRASH"]
                return _resp(method, url, 200, self._gmail_full(msg))
        return _resp(method, url, 404, {"error": {"message": f"fake gmail: no route {method} {rest}"}})

    def _gmail_filter(self, params):
        out = list(self.gmail.values())
        label = params.get("labelIds")
        if label:
            out = [m for m in out if label in m["labels"]]
        q = str(params.get("q") or "")
        if "-in:inbox" in q:
            out = [m for m in out if not set(m["labels"]) & {"INBOX", "SENT", "DRAFT", "TRASH"}]
        for sender in re.findall(r"from:(\S+)", q):
            out = [m for m in out if sender.lower() in m["from"].lower()]
        if "mailer-daemon" in q:
            out = [m for m in out if "mailer-daemon" in f"{m['from']} {m['subject']}".lower()]
        return out

    # ---------- Microsoft Graph ----------
    def add_graph(self, sender_name, sender_addr, subject, body, folder="inbox", read=False) -> str:
        self._mid += 1
        mid = f"AAMk{self._mid:04d}"
        self.graph[mid] = {"id": mid, "conversationId": f"conv{self._mid}", "folder": folder, "isRead": read, "flag": "notFlagged",
                           "from": {"emailAddress": {"name": sender_name, "address": sender_addr}}, "subject": subject,
                           "body": body, "receivedDateTime": "2026-12-22T09:00:00Z", "internetMessageId": f"<{mid}@graph.example>"}
        return mid

    def _graph_out(self, m):
        return {"id": m["id"], "conversationId": m["conversationId"], "from": m["from"], "toRecipients": [
            {"emailAddress": {"name": "Jordan Rivera", "address": "jordan.rivera@acme.example"}}],
                "ccRecipients": [], "subject": m["subject"], "receivedDateTime": m["receivedDateTime"], "isRead": m["isRead"],
                "bodyPreview": m["body"][:100], "body": {"contentType": "text", "content": m["body"]},
                "internetMessageId": m["internetMessageId"], "internetMessageHeaders": [],
                "webLink": f"https://outlook.example/{m['id']}"}

    def _graph(self, method, url, path, kwargs):
        assert kwargs["headers"]["Authorization"] == "Bearer fake-login.microsoftonline.com-access", "bad Graph token"
        rest = path[len("/v1.0/me/"):]
        m = re.fullmatch(r"mailFolders/(\w+)/messages", rest)
        if m and method == "GET":
            return _resp(method, url, 200, {"value": [self._graph_out(x) for x in self.graph.values() if x["folder"] == m.group(1)]})
        if rest == "messages" and method == "GET":
            return _resp(method, url, 200, {"value": [self._graph_out(x) for x in self.graph.values()]})
        if rest == "sendMail" and method == "POST":
            self.graph_sent.append(kwargs["json"]["message"])
            return _resp(method, url, 202)
        m = re.fullmatch(r"messages/([^/]+)(?:/(createReply|send|move))?", rest)
        if m and m.group(1) in self.graph:
            msg = self.graph[m.group(1)]
            op = m.group(2)
            if method == "GET" and not op:
                return _resp(method, url, 200, self._graph_out(msg))
            if method == "PATCH" and not op:
                body = kwargs["json"]
                if "isRead" in body:
                    msg["isRead"] = body["isRead"]
                if "flag" in body:
                    msg["flag"] = body["flag"]["flagStatus"]
                if "subject" in body:
                    msg["subject"] = body["subject"]
                if "body" in body:
                    msg["body"] = body["body"]["content"]
                return _resp(method, url, 200, self._graph_out(msg))
            if method == "POST" and op == "move":
                msg["folder"] = kwargs["json"]["destinationId"]
                return _resp(method, url, 201, self._graph_out(msg))
            if method == "POST" and op == "createReply":
                self._mid += 1
                did = f"AAMkDraft{self._mid:04d}"
                self.graph[did] = {**msg, "id": did, "folder": "drafts"}
                return _resp(method, url, 201, {"id": did})
            if method == "POST" and op == "send":
                self.graph_sent.append({"id": msg["id"], "subject": msg["subject"], "body": msg["body"]})
                return _resp(method, url, 202)
        return _resp(method, url, 404, {"error": {"message": f"fake graph: no route {method} {rest}"}})

    # ---------- GitHub ----------
    def add_repo(self, full, description, topics, language):
        owner, name = full.split("/")
        self.gh_repos[full] = {"name": name, "full_name": full, "description": description, "topics": list(topics),
                               "language": language, "stargazers_count": 4, "forks_count": 0, "fork": False, "private": False,
                               "archived": False, "html_url": f"https://github.com/{full}", "homepage": "",
                               "updated_at": "2026-12-01T00:00:00Z", "default_branch": "main", "owner": {"login": owner}}

    def _next_sha(self):
        self._sha += 1
        return f"sha-{self._sha:04d}"

    def _github_device(self, method, url, path, kwargs):
        data = kwargs.get("data") or {}
        self.token_requests.append(("github.com", dict(data)))
        if path == "/login/device/code":
            return _resp(method, url, 200, {"device_code": "dc-fake-1", "user_code": "WXYZ-1234",
                                             "verification_uri": "https://github.com/login/device", "expires_in": 900, "interval": 5})
        if path == "/login/oauth/access_token":
            assert data["device_code"] == "dc-fake-1"
            self.gh_device_polls += 1
            if not self.gh_device_approved:
                return _resp(method, url, 200, {"error": "authorization_pending"})
            return _resp(method, url, 200, {"access_token": "gho_fakeDeviceToken", "token_type": "bearer",
                                             "scope": "read:user,user,public_repo"})
        return _resp(method, url, 404, {})

    def _github(self, method, url, path, kwargs):
        auth = kwargs["headers"]["Authorization"]
        assert auth in ("Bearer gho_fakeDeviceToken", "Bearer ghp_fakePersonalToken"), f"bad GitHub token {auth}"
        hdr = {"x-oauth-scopes": "read:user, user, public_repo"}
        body = kwargs.get("json")
        login = self.gh_user["login"]
        if path == "/user" and method == "GET":
            return _resp(method, url, 200, self.gh_user, hdr)
        if path == "/user" and method == "PATCH":
            self.gh_user.update({k: v for k, v in body.items()})
            return _resp(method, url, 200, self.gh_user, hdr)
        if path == "/user/repos" and method == "GET":
            return _resp(method, url, 200, list(self.gh_repos.values()))
        if path == "/user/repos" and method == "POST":
            full = f"{login}/{body['name']}"
            if full in self.gh_repos:
                return _resp(method, url, 422, {"message": "name already exists"})
            self.add_repo(full, body.get("description", ""), [], None)
            if body.get("auto_init"):
                self.gh_files[(full, "README.md")] = {"content": f"# {body['name']}\n", "sha": self._next_sha()}
            return _resp(method, url, 201, self.gh_repos[full])
        m = re.fullmatch(r"/repos/([^/]+)/([^/]+)(?:/(readme|topics|contents/(.+)))?", path)
        if not m:
            return _resp(method, url, 404, {"message": "Not Found"})
        full = f"{m.group(1)}/{m.group(2)}"
        sub, file_path = m.group(3), m.group(4)
        if full not in self.gh_repos:
            return _resp(method, url, 404, {"message": "Not Found"})
        repo = self.gh_repos[full]
        if sub is None and method == "GET":
            return _resp(method, url, 200, repo)
        if sub is None and method == "PATCH":
            repo.update({k: v for k, v in body.items() if k in ("description", "homepage")})
            return _resp(method, url, 200, repo)
        if sub == "readme" and method == "GET":
            f = self.gh_files.get((full, "README.md"))
            if not f:
                return _resp(method, url, 404, {"message": "Not Found"})
            return _resp(method, url, 200, {"path": "README.md", "sha": f["sha"], "html_url": f"{repo['html_url']}/blob/main/README.md",
                                             "content": base64.b64encode(f["content"].encode()).decode()})
        if sub == "topics" and method == "PUT":
            repo["topics"] = list(body["names"])
            return _resp(method, url, 200, {"names": repo["topics"]})
        if file_path and method == "PUT":
            existing = self.gh_files.get((full, file_path))
            if existing and body.get("sha") != existing["sha"]:
                return _resp(method, url, 409, {"message": f"{file_path} does not match sha"})
            sha = self._next_sha()
            self.gh_files[(full, file_path)] = {"content": base64.b64decode(body["content"]).decode(), "sha": sha,
                                                "message": body["message"]}
            return _resp(method, url, 200, {"content": {"sha": sha, "html_url": f"{repo['html_url']}/blob/main/{file_path}"},
                                             "commit": {"sha": f"commit-{sha}", "html_url": f"{repo['html_url']}/commit/{sha}"}})
        return _resp(method, url, 404, {"message": "Not Found"})

    # ---------- LinkedIn ----------
    def _linkedin(self, method, url, path, kwargs):
        if path == "/oauth/v2/accessToken":
            data = kwargs["data"]
            self.token_requests.append(("linkedin", dict(data)))
            assert data["code"] == "fake-auth-code" and data["client_secret"]
            return _resp(method, url, 200, {"access_token": "fake-li-access", "expires_in": 5184000, "scope": self.li_scope.replace(" ", ",")})
        assert kwargs["headers"]["Authorization"] == "Bearer fake-li-access", "bad LinkedIn token"
        if path == "/v2/userinfo":
            return _resp(method, url, 200, self.li_profile)
        if path == "/rest/posts" and method == "POST":
            assert kwargs["headers"]["LinkedIn-Version"] and kwargs["headers"]["X-Restli-Protocol-Version"] == "2.0.0"
            body = kwargs["json"]
            assert body["author"] == f"urn:li:person:{self.li_profile['sub']}"
            self.li_posts.append(body)
            urn = f"urn:li:share:70000000000{len(self.li_posts)}"
            return _resp(method, url, 201, None, {"x-restli-id": urn})
        return _resp(method, url, 404, {"message": "no such fake LinkedIn route"})


# ---------- fake LLM ----------

class FakeLLM:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, db, vault, system, user, purpose):
        self.calls.append((purpose, user))
        return getattr(self, "_" + purpose, self._default)(user), dict(MODEL)

    def purposes(self) -> list[str]:
        return [p for p, _ in self.calls]

    def _default(self, user):
        return {}

    def _mail_reply(self, user):
        return {"subject": "Re: Interview invitation", "body": "Hi Morgan,\n\nThank you for the invitation. Thursday works for me.\n\nBest regards,\nJordan Rivera"}

    def _mail_compose(self, user):
        return {"subject": "Hello", "body": "Hi,\n\nA short note.\n\nJordan Rivera"}

    def _mail_triage(self, user):
        items = []
        for mid, rest in re.findall(r"- id=(\S+) \| (.*)", user):
            low = rest.lower()
            if "interview" in low:
                items.append({"id": mid, "category": "interview", "priority": "high", "action": "reply", "reason": "scheduling request"})
            elif "newsletter" in low or "digest" in low:
                items.append({"id": mid, "category": "newsletter", "priority": "low", "action": "archive", "reason": "bulk mail"})
            else:
                items.append({"id": mid, "category": "other", "priority": "normal", "action": "none", "reason": "n/a"})
        return {"items": items}

    def _github_optimize(self, user):
        return {"bio": "Backend engineer building route-planning tools.",
                "profile_readme": "# Hi, I'm Jordan Rivera\n\nBackend engineer. See route-planner.",
                "repos": [{"full_name": "jordan-rivera-dev/acme-dashboard", "description": "Dashboard for Acme logistics data.",
                           "topics": ["dashboard", "javascript", "Data Viz"]},
                          {"full_name": "someone-else/not-mine", "description": "x", "topics": ["x"]}],
                "tips": ["Pin your best repositories."]}

    def _linkedin_optimize(self, user):
        return {"headline": "Backend Engineer | Python | APIs", "about": "I build Python APIs at Acme Logistics.",
                "skills": ["Python", "Underwater Basket Weaving"],
                "experience": [{"fact_id": 1, "bullets": ["Built Python APIs for internal teams"]}], "tips": ["Add a banner."]}

    def _linkedin_post(self, user):
        return {"text": "Shipping Python APIs taught me a lot this year. #python"}

    def _outreach_draft(self, user):
        return {"subject": "Question about the Python API role", "body": "Hi Priya,\n\nI build Python APIs and would like to learn about the role.\n\nThanks,\nJordan Rivera\n\nIf this isn't relevant, just say so and I won't follow up.",
                "reasoning": "Matches the role."}

    def _outreach_reply(self, user):
        return {"intent": "scheduling", "subject": "Re: Question about the Python API role", "body": "Thanks Priya, Tuesday works.", "reasoning": "r"}

    def _copilot_chat(self, user):
        payload = json.loads(user)
        if not payload["tool_results"]:
            return {"reply": "Looking.", "tool_calls": [{"tool": "search_jobs", "args": {"q": "Python"}},
                                                         {"tool": "delete_everything", "args": {}}]}
        jobs = payload["tool_results"][0]["result"]["jobs"]
        return {"reply": f"Found {len(jobs)} Python job(s); job #{jobs[0]['id']} looks strongest.",
                "proposed_actions": [{"type": "prepare_application", "job_id": jobs[0]["id"]},
                                     {"type": "wire_money", "job_id": jobs[0]["id"]}]}


def install_fake_llm(monkeypatch) -> FakeLLM:
    import importlib
    for mod_name in ("assist", "outreach", "copilot", "ai", "research", "llm"):  # routes import some of these lazily
        importlib.import_module(f"careeros.{mod_name}")
    fake = FakeLLM()
    for name, mod in list(sys.modules.items()):
        if name.startswith("careeros") and mod is not None and hasattr(mod, "complete_json"):
            monkeypatch.setattr(mod, "complete_json", fake)
    return fake
