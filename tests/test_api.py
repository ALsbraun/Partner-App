import base64
import json
import os
import tempfile

import pytest

from app.server import create_app

H = {"X-Requested-With": "fetch"}
ADMIN = {"Authorization": "Basic " + base64.b64encode(b"admin:secret-pw").decode(), **H}


@pytest.fixture()
def env(monkeypatch):
    d = tempfile.mkdtemp()
    monkeypatch.setenv("DATA_DIR", d)
    app = create_app({"COOKIE_SECURE": False, "ADMIN_PASSWORD": "secret-pw", "TOKEN_EXPIRES": "2099-12-31", "TESTING": True})
    return app


@pytest.fixture()
def client(env):
    return env.test_client()


def add_guest(client, name="Anna Example", company="Example AG", **kw):
    r = client.post("/admin/api/guests", json={"name": name, "company": company, **kw}, headers=ADMIN)
    assert r.status_code == 200
    gs = client.get("/admin/api/guests", headers=ADMIN).get_json()
    return next(g for g in gs if g["name"] == name)


def login(app, guest):
    c = app.test_client()
    r = c.get("/a/" + guest["token"])
    assert r.status_code == 302
    return c


def test_no_access_without_link(client):
    assert client.get("/api/bootstrap").status_code == 401
    r = client.get("/")
    assert b"personal link" in r.data
    assert client.get("/a/doesnotexist").status_code == 403


def test_admin_requires_password(client):
    assert client.get("/admin").status_code == 401
    assert client.get("/admin/api/guests").status_code == 401
    bad = {"Authorization": "Basic " + base64.b64encode(b"admin:wrong").decode()}
    assert client.get("/admin/api/guests", headers=bad).status_code == 401
    assert client.get("/admin", headers=ADMIN).status_code == 200


def test_admin_disabled_without_password(monkeypatch):
    monkeypatch.setenv("DATA_DIR", tempfile.mkdtemp())
    app = create_app({"COOKIE_SECURE": False, "ADMIN_PASSWORD": ""})
    assert app.test_client().get("/admin", headers=ADMIN).status_code == 404


def test_csrf_header_required(client):
    r = client.post("/admin/api/guests", json={"name": "X"}, headers={"Authorization": ADMIN["Authorization"]})
    assert r.status_code == 400


def test_guest_flow(env, client):
    g = add_guest(client)
    c = login(env, g)
    b = c.get("/api/bootstrap").get_json()
    assert b["me"]["name"] == "Anna Example"
    assert any(x["type"] == "group" for x in b["content"]["agenda"])
    # Auswahl
    r = c.put("/api/selection", json={"group": "topic", "options": ["t1", "t3", "t4"]}, headers=H)
    assert r.status_code == 200
    assert c.put("/api/selection", json={"group": "topic", "options": ["t1", "t2", "t3", "t4"]}, headers=H).status_code == 400
    assert c.put("/api/selection", json={"group": "topic", "options": ["zzz"]}, headers=H).status_code == 400
    assert c.put("/api/selection", json={"group": "nope", "options": []}, headers=H).status_code == 400
    assert sorted(c.get("/api/bootstrap").get_json()["selections"]["topic"]) == ["t1", "t3", "t4"]
    # Chat
    assert c.post("/api/chat", json={"text": "Where is the shuttle?"}, headers=H).status_code == 200
    assert c.post("/api/chat", json={"text": "   "}, headers=H).status_code == 400
    th = client.get("/admin/api/chat", headers=ADMIN).get_json()
    assert th[0]["unread"] == 1
    assert client.post(f"/admin/api/chat/{th[0]['id']}", json={"text": "At the bus terminal."}, headers=ADMIN).status_code == 200
    chat = c.get("/api/live").get_json()["chat"]
    assert [m["from_team"] for m in chat] == [0, 1]
    # Fragen
    assert c.post("/api/questions", json={"session_id": "a2", "text": "Slides available?", "anonymous": True}, headers=H).status_code == 200
    assert c.post("/api/questions", json={"session_id": "bad", "text": "x"}, headers=H).status_code == 400
    # Verzeichnis nur fuer eingetragene
    assert c.get("/api/directory").get_json() == []
    assert c.put("/api/me", json={"listed": True}, headers=H).status_code == 200
    assert c.get("/api/directory").get_json()[0]["name"] == "Anna Example"
    # Feedback
    assert c.post("/api/feedback", json={"stars": 5, "text": "great"}, headers=H).status_code == 200
    assert c.post("/api/feedback", json={"stars": 9}, headers=H).status_code == 400


def test_anonymous_question_hidden_from_others(env, client):
    a = login(env, add_guest(client, "Anna", "A AG"))
    b = login(env, add_guest(client, "Ben", "B AG"))
    a.post("/api/questions", json={"session_id": "a2", "text": "Q1", "anonymous": True}, headers=H)
    a.post("/api/questions", json={"session_id": "a2", "text": "Q2", "anonymous": False}, headers=H)
    qs = {q["txt"]: q for q in b.get("/api/live").get_json()["questions"]}
    assert qs["Q1"]["who"] == "Anonymous"
    assert qs["Q2"]["who"] == "A AG"
    # Votes toggeln
    qid = qs["Q2"]["id"]
    b.post(f"/api/questions/{qid}/vote", headers=H)
    q2 = next(q for q in a.get("/api/live").get_json()["questions"] if q["txt"] == "Q2")
    assert q2["v"] == 1
    b.post(f"/api/questions/{qid}/vote", headers=H)
    q2 = next(q for q in a.get("/api/live").get_json()["questions"] if q["txt"] == "Q2")
    assert q2["v"] == 0
    # Moderation: ausgeblendet
    client.post(f"/admin/api/questions/{qid}/hide", json={"hidden": True}, headers=ADMIN)
    assert all(q["txt"] != "Q2" for q in b.get("/api/live").get_json()["questions"])


def test_chat_isolated_between_guests(env, client):
    a = login(env, add_guest(client, "Anna"))
    b = login(env, add_guest(client, "Ben"))
    a.post("/api/chat", json={"text": "secret of anna"}, headers=H)
    assert b.get("/api/live").get_json()["chat"] == []


def test_import_and_export(client):
    csv_text = "Name;Company;Role;Email;Internal;Listed\nAnna A;A AG;CEO;a@a.ch;no;yes\nBen B;B AG;Dev;b@b.ch;yes;no\n"
    r = client.post("/admin/api/guests/import", data=csv_text, headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.get_json() == {"added": 2, "updated": 0}
    r = client.post("/admin/api/guests/import", data=csv_text, headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.get_json() == {"added": 0, "updated": 2}
    out = client.get("/admin/guests.csv", headers=ADMIN).data.decode()
    assert "/a/" in out and "Anna A" in out


def test_csv_formula_injection_escaped(client):
    add_guest(client, "=cmd|' /C calc'!A0")
    out = client.get("/admin/guests.csv", headers=ADMIN).data.decode()
    assert "'=cmd" in out


def test_qr_and_badges(client):
    g = add_guest(client)
    r = client.get(f"/admin/qr/{g['token']}.svg", headers=ADMIN)
    assert r.status_code == 200 and b"<svg" in r.data
    assert client.get("/admin/badges", headers=ADMIN).status_code == 200
    assert client.get("/admin/qr/unknown.svg", headers=ADMIN).status_code == 404


def test_content_edit_and_validation(env, client):
    g = add_guest(client)
    c = login(env, g)
    content = json.loads(client.get("/admin/api/content", headers=ADMIN).data)
    content["weather"] = [{"day": 1, "rows": [{"p": "Stoos", "w": "Midday", "t": "-2", "c": "Cloudy", "wind": "5"}]}]
    r = client.put("/admin/api/content", data=json.dumps(content), headers={**ADMIN, "Content-Type": "text/plain"})
    assert r.status_code == 200
    assert c.get("/api/content").get_json()["content"]["weather"][0]["day"] == 1
    bad = client.put("/admin/api/content", data="{}", headers={**ADMIN, "Content-Type": "text/plain"})
    assert bad.status_code == 400
    bad = client.put("/admin/api/content", data="not json", headers={**ADMIN, "Content-Type": "text/plain"})
    assert bad.status_code == 400


def test_announcements(env, client):
    c = login(env, add_guest(client))
    client.post("/admin/api/announcements", json={"text": "Shuttle leaves early"}, headers=ADMIN)
    assert c.get("/api/live").get_json()["announcements"][0]["text"] == "Shuttle leaves early"


def test_selection_overview(env, client):
    a = login(env, add_guest(client, "Anna", "A AG"))
    a.put("/api/selection", json={"group": "bo1", "options": ["o1"]}, headers=H)
    sel = client.get("/admin/api/selections", headers=ADMIN).get_json()
    bo1 = next(x for x in sel if x["group"] == "bo1")
    assert next(o for o in bo1["options"] if o["id"] == "o1")["names"] == ["Anna (A AG)"]


def test_purge(env, client):
    c = login(env, add_guest(client))
    c.post("/api/chat", json={"text": "hi"}, headers=H)
    assert client.post("/admin/api/purge", json={"confirm": "no"}, headers=ADMIN).status_code == 400
    assert client.post("/admin/api/purge", json={"confirm": "DELETE"}, headers=ADMIN).status_code == 200
    assert client.get("/admin/api/guests", headers=ADMIN).get_json() == []
    assert c.get("/api/bootstrap").status_code == 401


def test_token_expiry(monkeypatch):
    monkeypatch.setenv("DATA_DIR", tempfile.mkdtemp())
    app = create_app({"COOKIE_SECURE": False, "ADMIN_PASSWORD": "secret-pw", "TOKEN_EXPIRES": "2000-01-01"})
    c = app.test_client()
    c.post("/admin/api/guests", json={"name": "A"}, headers=ADMIN)
    tok = c.get("/admin/api/guests", headers=ADMIN).get_json()[0]["token"]
    r = c.get("/a/" + tok)
    assert r.status_code == 200 and b"personal link" in r.data


def test_security_headers(env, client):
    c = login(env, add_guest(client))
    r = c.get("/")
    csp = r.headers["Content-Security-Policy"]
    assert "sha256-" in csp and "frame-ancestors 'none'" in csp
    assert r.headers["Cache-Control"] == "no-store"


def test_health(client):
    assert client.get("/healthz").data == b"ok"


def test_many_valid_logins_from_one_ip_are_fine(env, client):
    tokens = [add_guest(client, f"G{i}")["token"] for i in range(70)]
    c = env.test_client()
    assert all(c.get("/a/" + t).status_code == 302 for t in tokens)


def test_bad_tokens_are_rate_limited(client):
    codes = [client.get("/a/bad%d" % i).status_code for i in range(65)]
    assert codes[0] == 403 and codes[-1] == 429


def test_feedback_csv(env, client):
    c = login(env, add_guest(client))
    c.post("/api/feedback", json={"stars": 4, "text": "=1+1"}, headers=H)
    out = client.get("/admin/feedback.csv", headers=ADMIN).data.decode()
    assert "'=1+1" in out
