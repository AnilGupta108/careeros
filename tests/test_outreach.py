import pytest
from fastapi.testclient import TestClient

from careeros import outreach
from careeros import tenancy
from careeros.api.app import create_app
from careeros.config import Config
from careeros.db import Database
from careeros.mail import MailError

PW = "correct horse battery"
MODEL = {"model": "m", "provider_id": "primary"}


class FakeMail:
    def __init__(self):
        self.sent, self.inbox = [], []

    def send(self, provider, user_id, to, subject, body, cc=None, reply_to_id=None):
        self.sent.append({"to": to, "subject": subject, "reply_to_id": reply_to_id})
        return {"id": f"sent-{len(self.sent)}", "sent": True}

    def messages(self, provider, user_id, folder="inbox", query="", limit=20, page_token=None):
        return {"messages": self.inbox, "next": None}

    def message(self, provider, user_id, message_id):
        return {"id": message_id, "sender": "Rita <rita@acme.test>", "subject": "Re: Hello", "body_text": "Sure, call me."}


@pytest.fixture()
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    uid = d.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('owner','x','admin','x')")
    with tenancy.as_owner(uid):
        yield d


@pytest.fixture(autouse=True)
def fake_llm(monkeypatch):
    def fake(db, vault, system, user, purpose):
        if purpose == "outreach_reply":
            return {"intent": "scheduling", "subject": "Re: Hello", "body": "Thanks Rita, happy to talk.", "reasoning": "r"}, MODEL
        return {"subject": "Hello from a candidate", "body": "Hi Rita,\nI would like to learn about the role.\nThanks", "reasoning": "fits"}, MODEL
    monkeypatch.setattr(outreach, "complete_json", fake)


@pytest.fixture()
def client(tmp_path):
    cfg = Config(home=tmp_path, host="127.0.0.1", port=0)
    with TestClient(create_app(cfg, start_worker=False), base_url="http://testserver") as c:
        c.post("/api/setup", json={"username": "admin", "password": PW})
        r = c.post("/api/login", json={"username": "admin", "password": PW})
        c.headers["X-CSRF-Token"] = r.json()["csrf"]
        with tenancy.as_owner(r.json()["user"]["id"]):
            yield c


def queued(db, email="rita@acme.test", **extra):
    contact = outreach.create_contact(db, {"name": "Rita", "email": email, "company": "Acme", **extra})
    seq = outreach.list_sequences(db)[0]
    return contact, seq, outreach.start_sequence(db, None, contact["id"], seq["id"], None, "gmail")


def test_send_requires_confirm_and_schedules_followup(client):
    c = client.post("/api/contacts", json={"name": "Rita", "email": "Rita@Acme.test", "company": "Acme"}).json()
    assert client.post("/api/contacts", json={"name": "Dup", "email": "rita@acme.test"}).status_code == 409
    seq = client.get("/api/sequences").json()["sequences"][0]
    assert [s["delay_days"] for s in seq["steps"]] == [0, 4, 7]
    item = client.post("/api/outreach/start", json={"contact_id": c["id"], "sequence_id": seq["id"], "provider": "gmail"}).json()
    assert item["status"] == "awaiting_approval" and item["sent_at"] is None
    assert client.post(f"/api/outreach/{item['id']}/send", json={}).status_code == 400
    stats = client.get("/api/outreach/stats").json()
    assert stats["awaiting_approval"] == 1 and stats["daily_cap"] == 20
    assert client.get(f"/api/outreach/{item['id']}/send").status_code == 405


def test_confirmed_send_sets_next_due_date(db):
    contact, seq, item = queued(db)
    mail = FakeMail()
    sent = outreach.send_outreach(db, mail, 1, item["id"], "tester")
    assert sent["status"] == "sent" and mail.sent[0]["to"] == ["rita@acme.test"]
    due = outreach.parse_iso(sent["due_at"]) - outreach.parse_iso(sent["sent_at"])
    assert 3.9 < due.total_seconds() / 86400 < 4.1
    with pytest.raises(outreach.OutreachBlocked):  # cannot be sent twice
        outreach.send_outreach(db, mail, 1, item["id"], "tester")
    # follow-up becomes due -> drafted for approval, still not sent
    db.execute("UPDATE outreach SET due_at='2000-01-01T00:00:00Z' WHERE id=?", (item["id"],))
    out = outreach.draft_due_followups(db, None)
    assert len(out["drafted"]) == 1 and len(mail.sent) == 1
    step1 = outreach.list_outreach(db, status="awaiting_approval")[0]
    assert step1["step_index"] == 1 and outreach.followups_due(db) == 0
    follow = outreach.send_outreach(db, mail, 1, step1["id"], "tester")
    assert mail.sent[1]["reply_to_id"] == "sent-1" and follow["due_at"]


def test_do_not_contact_is_honoured(db):
    contact, seq, item = queued(db)
    outreach.update_contact(db, contact["id"], {"do_not_contact": True})
    assert outreach.list_outreach(db)[0]["status"] == "stopped"
    with pytest.raises(outreach.OutreachBlocked):
        outreach.start_sequence(db, None, contact["id"], seq["id"], None, "gmail")
    job = db.execute("INSERT INTO jobs (provider, tenant, external_id, title, company, content_hash, first_seen_at, last_seen_at) "
                     "VALUES ('x','x','1','Dev','Acme','h','t','t')")
    out = outreach.run_agent(db, None, job, "gmail")
    assert out["drafts"] == [] and out["notes"]


def test_daily_cap_blocks_sends(db):
    mail = FakeMail()
    _, _, a = queued(db)
    _, _, b = queued(db, email="sam@acme.test")
    outreach.set_daily_cap(db, 1, "t")
    outreach.send_outreach(db, mail, 1, a["id"], "t")
    with pytest.raises(outreach.OutreachBlocked, match="cap"):
        outreach.send_outreach(db, mail, 1, b["id"], "t")
    assert len(mail.sent) == 1


def test_pattern_email_refused_unless_accepted(db):
    mail = FakeMail()
    _, _, item = queued(db, email_status="pattern", email_source="enrich")
    with pytest.raises(outreach.OutreachBlocked, match="pattern"):
        outreach.send_outreach(db, mail, 1, item["id"], "t")
    outreach.send_outreach(db, mail, 1, item["id"], "t", accept_unverified=True)
    assert len(mail.sent) == 1


def test_reply_stops_sequence_and_opt_out_flags_contact(db):
    mail = FakeMail()
    contact, seq, item = queued(db)
    outreach.send_outreach(db, mail, 1, item["id"], "t")
    mail.inbox = [{"id": "m1", "sender": "Rita <rita@acme.test>", "subject": "Re: Hello", "snippet": "Thanks, please unsubscribe me",
                   "received_at": ""}]
    out = outreach.check_replies(db, mail, 1)
    assert out["replied"] == [contact["id"]]
    row = outreach.list_outreach(db)[0]
    assert row["status"] == "replied" and row["due_at"] is None
    assert outreach.get_contact(db, contact["id"])["do_not_contact"] == 1
    assert outreach.draft_due_followups(db, None)["drafted"] == []


def test_bounce_marks_bounced_and_blocks_address(db):
    mail = FakeMail()
    contact, _, item = queued(db)
    outreach.send_outreach(db, mail, 1, item["id"], "t")
    mail.inbox = [{"id": "b1", "sender": "Mail Delivery <mailer-daemon@x.test>", "subject": "Undeliverable: Hello",
                   "snippet": "Your message to rita@acme.test could not be delivered", "received_at": ""}]
    assert outreach.check_replies(db, mail, 1)["bounced"] == [contact["id"]]
    assert outreach.get_contact(db, contact["id"])["email_status"] == "bounced"


def test_reply_draft_and_pipeline_event(db):
    mail = FakeMail()
    job = db.execute("INSERT INTO jobs (provider, tenant, external_id, title, company, content_hash, first_seen_at, last_seen_at) "
                     "VALUES ('x','x','1','Dev','Acme','h','t','t')")
    db.execute("INSERT INTO applications (owner_id, job_id, state, created_at, updated_at) VALUES (current_owner(), ?, 'SHORTLISTED', 't', 't')", (job,))
    contact = outreach.create_contact(db, {"name": "Rita", "email": "rita@acme.test", "company": "Acme"})
    item = outreach.start_sequence(db, None, contact["id"], outreach.list_sequences(db)[0]["id"], job, "gmail")
    outreach.send_outreach(db, mail, 1, item["id"], "t")
    assert db.one("SELECT COUNT(*) n FROM application_events WHERE note LIKE 'Outreach%'")["n"] == 1
    assert db.one("SELECT state FROM applications")["state"] == "SHORTLISTED"
    draft = outreach.reply_draft(db, None, mail, 1, item["id"], "m1")
    assert draft["intent"] == "scheduling" and draft["to"] == ["rita@acme.test"]


def test_csv_import_dedupes_and_placeholder_blocks_send(db):
    out = outreach.import_csv(db, "Name,Email,Company\nAnn,ann@x.test,X\nAnn Again,ANN@x.test,X\nBad,not-an-email,X\n")
    assert out["created"] == 1 and out["skipped_duplicates"] == 1 and len(out["errors"]) == 1
    _, _, item = queued(db)
    outreach.update_draft(db, item["id"], None, "Hi [your availability]")
    with pytest.raises(outreach.OutreachBlocked, match="placeholders"):
        outreach.send_outreach(db, FakeMail(), 1, item["id"], "t")


def _second_user(db):
    return db.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('other','x','operator','x')")


def test_two_users_do_not_share_contacts_sequences_or_outreach(db):
    mine = tenancy.owner()
    contact, seq, item = queued(db)
    outreach.set_daily_cap(db, 3, "t")
    other = _second_user(db)
    with tenancy.as_owner(other):
        assert outreach.list_contacts(db)["total"] == 0
        assert outreach.list_outreach(db) == []
        assert outreach.stats(db)["counts"] == {} and outreach.daily_cap(db) == outreach.DEFAULT_DAILY_CAP
        with pytest.raises(LookupError):
            outreach.get_contact(db, contact["id"])
        with pytest.raises(LookupError):
            outreach.get_sequence(db, seq["id"])
        with pytest.raises(LookupError):
            outreach.stop_outreach(db, item["id"])
        with pytest.raises(LookupError):
            outreach.delete_contact(db, contact["id"])
        # the same address can exist for another user, and templates are seeded for them separately
        assert outreach.create_contact(db, {"name": "Rita", "email": "rita@acme.test"})["id"] != contact["id"]
        assert len(outreach.list_sequences(db)) == len(outreach.TEMPLATES)
    assert db.one("SELECT status FROM outreach WHERE id=?", (item["id"],))["status"] == "awaiting_approval"
    assert outreach.get_contact(db, contact["id"])["owner_id"] == mine


def test_send_refuses_another_users_mailbox_and_item(db):
    contact, seq, item = queued(db)
    other = _second_user(db)
    mail = FakeMail()
    with tenancy.as_owner(other):
        with pytest.raises(outreach.OutreachBlocked):
            outreach.send_outreach(db, mail, tenancy.owner() + 100, item["id"], "x")
        with pytest.raises(LookupError):
            outreach.send_outreach(db, mail, other, item["id"], "x")
    assert mail.sent == []


def test_scheduled_followup_check_runs_per_user(db):
    contact, seq, item = queued(db)
    mine = tenancy.owner()
    outreach.send_outreach(db, FakeMail(), mine, item["id"], "me")
    other = _second_user(db)
    seen = []

    class Spy(FakeMail):
        def messages(self, provider, user_id, **kw):
            seen.append((user_id, tenancy.owner_or_none()))
            return {"messages": [], "next": None}

    outreach.configure(Spy(), object())
    with tenancy.as_owner(None):
        out = outreach.check_followups(db, {})
    assert set(out["users"]) == {str(mine), str(other)}
    assert seen and all(uid == owner for uid, owner in seen) and {u for u, _ in seen} == {mine}
