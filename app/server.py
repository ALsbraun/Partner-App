"""Partner-Event-App: Server (Gast-API, Admin-API, statische Seiten).

Bewusst einfach gehalten: Flask + SQLite, ein Prozess, Polling statt WebSockets.
Konfiguration ausschliesslich ueber Umgebungsvariablen, siehe README.md.
"""
import base64
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import shutil
import time
from collections import defaultdict, deque
from datetime import datetime, timezone

import segno
from flask import Flask, Response, abort, jsonify, redirect, request, session

from . import db as dbm

BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
DEFAULT_CONTENT = os.path.join(os.path.dirname(BASE), "data", "content.default.json")


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- Rate limit
class Limiter:
    """Einfaches Fenster-Limit im Arbeitsspeicher (ein Prozess)."""

    def __init__(self):
        self.hits = defaultdict(deque)

    def allow(self, key, limit, window):
        t = time.monotonic()
        q = self.hits[key]
        while q and q[0] < t - window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(t)
        return True


def create_app(config=None):
    app = Flask(__name__, static_folder=None)
    data_dir = os.environ.get("DATA_DIR", "/data")
    app.config.update(
        DATA_DIR=data_dir,
        DB_PATH=os.path.join(data_dir, "event.db"),
        CONTENT_PATH=os.path.join(data_dir, "content.json"),
        BASE_URL=os.environ.get("BASE_URL", "http://localhost:8000").rstrip("/"),
        ADMIN_USER=os.environ.get("ADMIN_USER", "admin"),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD", ""),
        COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "true").lower() != "false",
        TOKEN_EXPIRES=os.environ.get("TOKEN_EXPIRES", "2027-02-28"),
        PURGE_AFTER=os.environ.get("PURGE_AFTER", ""),
        MAX_CONTENT_LENGTH=512 * 1024,
    )
    if config:
        app.config.update(config)
    os.makedirs(app.config["DATA_DIR"], exist_ok=True)

    # Geheimnis fuer das Session-Cookie: aus Umgebung oder einmalig erzeugt und in /data abgelegt
    secret = os.environ.get("SECRET_KEY", "")
    if not secret:
        p = os.path.join(app.config["DATA_DIR"], "secret_key")
        if not os.path.exists(p):
            with open(p, "w") as fh:
                fh.write(secrets.token_hex(32))
            os.chmod(p, 0o600)
        secret = open(p).read().strip()
    app.secret_key = secret
    app.config.update(
        SESSION_COOKIE_NAME="pe_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=app.config["COOKIE_SECURE"],
        PERMANENT_SESSION_LIFETIME=14 * 24 * 3600,
    )

    dbm.init_db(app.config["DB_PATH"])
    if not os.path.exists(app.config["CONTENT_PATH"]):
        shutil.copy(DEFAULT_CONTENT, app.config["CONTENT_PATH"])
    app.teardown_appcontext(dbm.close_db)
    if os.environ.get("TRUST_PROXY", "true").lower() != "false":
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    limiter = Limiter()
    get_db = dbm.get_db

    # ------------------------------------------------------------ Hilfsfunktionen
    def load_content():
        with open(app.config["CONTENT_PATH"], "rb") as fh:
            raw = fh.read()
        return json.loads(raw), hashlib.sha1(raw).hexdigest()[:12]

    def page(name):
        """Liefert eine statische HTML-Seite mit CSP, die genau ihr Inline-Script erlaubt."""
        with open(os.path.join(STATIC, name), "rb") as fh:
            body = fh.read()
        html = body.decode("utf-8")
        hashes = []
        for m in re.finditer(r"<script>(.*?)</script>", html, re.S):
            digest = hashlib.sha256(m.group(1).encode("utf-8")).digest()
            hashes.append("'sha256-" + base64.b64encode(digest).decode() + "'")
        csp = ("default-src 'none'; script-src " + (" ".join(hashes) or "'none'") +
               "; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
        resp = Response(body, mimetype="text/html")
        resp.headers["Content-Security-Policy"] = csp
        return resp

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        if request.path.startswith(("/api/", "/admin", "/a/")) or request.path == "/":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.before_request
    def csrf_and_purge():
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            # Eigener Header: laesst sich von fremden Seiten ohne CORS-Freigabe nicht setzen.
            if request.headers.get("X-Requested-With") != "fetch":
                abort(400, "missing X-Requested-With")
        maybe_purge()

    def maybe_purge():
        """Optionale automatische Loeschung nach PURGE_AFTER (YYYY-MM-DD)."""
        after = app.config["PURGE_AFTER"]
        if not after or datetime.now(timezone.utc).strftime("%Y-%m-%d") <= after:
            return
        db = get_db()
        done = db.execute("SELECT value FROM meta WHERE key='purged'").fetchone()
        if not done:
            purge_all(db)
            db.execute("INSERT OR REPLACE INTO meta VALUES('purged',?)", (now(),))
            db.commit()

    def purge_all(db):
        for t in ("votes", "questions", "selections", "chat", "feedback", "announcements", "guests"):
            db.execute(f"DELETE FROM {t}")
        db.commit()
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("VACUUM")

    def clean(value, maxlen):
        return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(value or "")).strip()[:maxlen]

    def json_body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, "JSON object expected")
        return data

    # ------------------------------------------------------------ Gast-Zugang
    def current_guest():
        gid = session.get("gid")
        if not gid:
            return None
        return get_db().execute("SELECT * FROM guests WHERE id=?", (gid,)).fetchone()

    def guest_required(fn):
        def wrapper(*a, **kw):
            g = current_guest()
            if not g:
                return jsonify(error="login_required"), 401
            return fn(g, *a, **kw)
        wrapper.__name__ = fn.__name__
        return wrapper

    @app.get("/")
    def index():
        if not current_guest():
            return page("noaccess.html")
        return page("index.html")

    @app.get("/a/<token>")
    def enter(token):
        if datetime.now(timezone.utc).strftime("%Y-%m-%d") > app.config["TOKEN_EXPIRES"]:
            return page("noaccess.html")
        g = get_db().execute("SELECT id FROM guests WHERE token=?", (token,)).fetchone()
        if not g:
            # Nur Fehlversuche zaehlen: Im Hotel-WLAN teilen sich alle Gaeste eine oeffentliche IP-Adresse.
            if not limiter.allow("badtoken:" + (request.remote_addr or "?"), 60, 600):
                abort(429)
            return page("noaccess.html"), 403
        session.clear()
        session.permanent = True
        session["gid"] = g["id"]
        return redirect("/")

    @app.get("/healthz")
    def healthz():
        get_db().execute("SELECT 1").fetchone()
        return "ok"

    # ------------------------------------------------------------ Gast-API
    def live_payload(g):
        db = get_db()
        ann = [dict(r) for r in db.execute("SELECT id,text,created FROM announcements ORDER BY id DESC LIMIT 20")]
        qs = []
        for r in db.execute(
            "SELECT q.id,q.session_id,q.text,q.anonymous,q.guest_id,q.created,g.name,g.company,"
            "(SELECT COUNT(*) FROM votes v WHERE v.question_id=q.id) AS votes,"
            "(SELECT COUNT(*) FROM votes v WHERE v.question_id=q.id AND v.guest_id=?) AS mine "
            "FROM questions q JOIN guests g ON g.id=q.guest_id WHERE q.hidden=0 ORDER BY q.id", (g["id"],)):
            own = r["guest_id"] == g["id"]
            if r["anonymous"] and not own:
                who = "Anonymous"
            else:
                who = r["company"] or r["name"]
            qs.append({"id": r["id"], "sid": r["session_id"], "txt": r["text"], "who": who,
                       "v": r["votes"] - r["mine"], "mine": bool(r["mine"]), "own": own})
        chat = [dict(r) for r in db.execute(
            "SELECT id,from_team,text,created FROM chat WHERE guest_id=? ORDER BY id", (g["id"],))]
        _, rev = load_content()
        return {"announcements": ann, "questions": qs, "chat": chat, "content_rev": rev}

    @app.get("/api/bootstrap")
    @guest_required
    def bootstrap(g):
        db = get_db()
        db.execute("UPDATE guests SET last_seen=? WHERE id=?", (now(), g["id"]))
        db.commit()
        content, rev = load_content()
        sel = {}
        for r in db.execute("SELECT grp,option_id FROM selections WHERE guest_id=?", (g["id"],)):
            sel.setdefault(r["grp"], []).append(r["option_id"])
        out = {"me": {"name": g["name"], "company": g["company"], "role": g["role"],
                      "internal": bool(g["internal"]), "listed": bool(g["listed"])},
               "content": content, "selections": sel}
        out.update(live_payload(g))
        return jsonify(out)

    @app.get("/api/live")
    @guest_required
    def live(g):
        return jsonify(live_payload(g))

    @app.get("/api/content")
    @guest_required
    def content_api(g):
        content, rev = load_content()
        return jsonify(content=content, content_rev=rev)

    @app.put("/api/selection")
    @guest_required
    def set_selection(g):
        data = json_body()
        grp = clean(data.get("group"), 40)
        opts = data.get("options")
        if not isinstance(opts, list):
            abort(400)
        content, _ = load_content()
        item = next((x for x in content["agenda"] if x.get("type") == "group" and x.get("group") == grp), None)
        if not item:
            abort(400, "unknown group")
        valid = {o["id"] for o in item["opts"]}
        opts = [clean(o, 40) for o in opts]
        if len(set(opts)) != len(opts) or any(o not in valid for o in opts) or len(opts) > int(item.get("multi", 1)):
            abort(400, "invalid options")
        db = get_db()
        db.execute("DELETE FROM selections WHERE guest_id=? AND grp=?", (g["id"], grp))
        db.executemany("INSERT INTO selections VALUES(?,?,?)", [(g["id"], grp, o) for o in opts])
        db.commit()
        return jsonify(ok=True)

    @app.post("/api/questions")
    @guest_required
    def add_question(g):
        data = json_body()
        text = clean(data.get("text"), 280)
        sid = clean(data.get("session_id"), 40)
        content, _ = load_content()
        if not text or sid not in {t[0] for t in content["talks"]}:
            abort(400)
        if not limiter.allow(f"q:{g['id']}", 10, 3600):
            return jsonify(error="rate_limited"), 429
        db = get_db()
        db.execute("INSERT INTO questions(session_id,guest_id,text,anonymous,created) VALUES(?,?,?,?,?)",
                   (sid, g["id"], text, 1 if data.get("anonymous") else 0, now()))
        db.commit()
        return jsonify(ok=True)

    @app.post("/api/questions/<int:qid>/vote")
    @guest_required
    def vote(g, qid):
        db = get_db()
        q = db.execute("SELECT id FROM questions WHERE id=? AND hidden=0", (qid,)).fetchone()
        if not q:
            abort(404)
        if db.execute("SELECT 1 FROM votes WHERE question_id=? AND guest_id=?", (qid, g["id"])).fetchone():
            db.execute("DELETE FROM votes WHERE question_id=? AND guest_id=?", (qid, g["id"]))
        else:
            db.execute("INSERT INTO votes VALUES(?,?)", (qid, g["id"]))
        db.commit()
        return jsonify(ok=True)

    @app.delete("/api/questions/<int:qid>")
    @guest_required
    def delete_own_question(g, qid):
        db = get_db()
        db.execute("DELETE FROM questions WHERE id=? AND guest_id=?", (qid, g["id"]))
        db.commit()
        return jsonify(ok=True)

    @app.post("/api/chat")
    @guest_required
    def chat_post(g):
        text = clean(json_body().get("text"), 500)
        if not text:
            abort(400)
        if not limiter.allow(f"c:{g['id']}", 20, 600):
            return jsonify(error="rate_limited"), 429
        db = get_db()
        db.execute("INSERT INTO chat(guest_id,from_team,text,created) VALUES(?,0,?,?)", (g["id"], text, now()))
        db.commit()
        return jsonify(ok=True)

    @app.get("/api/directory")
    @guest_required
    def directory(g):
        rows = get_db().execute(
            "SELECT name,company,role FROM guests WHERE listed=1 ORDER BY name COLLATE NOCASE").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.put("/api/me")
    @guest_required
    def update_me(g):
        listed = 1 if json_body().get("listed") else 0
        db = get_db()
        db.execute("UPDATE guests SET listed=? WHERE id=?", (listed, g["id"]))
        db.commit()
        return jsonify(ok=True)

    @app.post("/api/feedback")
    @guest_required
    def feedback(g):
        data = json_body()
        try:
            stars = int(data.get("stars", 0))
        except (TypeError, ValueError):
            abort(400)
        if not 0 <= stars <= 5:
            abort(400)
        db = get_db()
        db.execute("INSERT INTO feedback(guest_id,stars,text,created) VALUES(?,?,?,?)",
                   (g["id"], stars, clean(data.get("text"), 2000), now()))
        db.commit()
        return jsonify(ok=True)

    # ------------------------------------------------------------ Admin
    def admin_required(fn):
        def wrapper(*a, **kw):
            pw = app.config["ADMIN_PASSWORD"]
            if not pw:
                abort(404)
            ip = request.remote_addr or "?"
            auth = request.authorization
            ok = bool(auth) and hmac.compare_digest(auth.username or "", app.config["ADMIN_USER"]) \
                and hmac.compare_digest(auth.password or "", pw)
            if not ok:
                if not limiter.allow("adminfail:" + ip, 10, 600):
                    abort(429)
                return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Event admin"'})
            return fn(*a, **kw)
        wrapper.__name__ = fn.__name__
        return wrapper

    def csv_cell(v):
        s = "" if v is None else str(v)
        return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s

    def new_token():
        return secrets.token_urlsafe(16)

    def guest_link(token):
        return f"{app.config['BASE_URL']}/a/{token}"

    @app.get("/admin")
    @admin_required
    def admin_page():
        return page("admin.html")

    @app.get("/admin/api/overview")
    @admin_required
    def admin_overview():
        db = get_db()
        one = lambda q: db.execute(q).fetchone()[0]
        return jsonify(
            guests=one("SELECT COUNT(*) FROM guests"),
            seen=one("SELECT COUNT(*) FROM guests WHERE last_seen IS NOT NULL"),
            questions=one("SELECT COUNT(*) FROM questions"),
            unread=one("SELECT COUNT(DISTINCT guest_id) FROM chat WHERE from_team=0 AND read_by_team=0"),
            feedback=one("SELECT COUNT(*) FROM feedback"),
            purged=bool(db.execute("SELECT 1 FROM meta WHERE key='purged'").fetchone()),
            base_url=app.config["BASE_URL"], token_expires=app.config["TOKEN_EXPIRES"],
            purge_after=app.config["PURGE_AFTER"])

    @app.get("/admin/api/guests")
    @admin_required
    def admin_guests():
        rows = get_db().execute(
            "SELECT id,token,name,company,role,email,internal,listed,last_seen FROM guests "
            "ORDER BY name COLLATE NOCASE").fetchall()
        return jsonify([{**dict(r), "link": guest_link(r["token"])} for r in rows])

    @app.post("/admin/api/guests")
    @admin_required
    def admin_add_guest():
        d = json_body()
        name = clean(d.get("name"), 120)
        if not name:
            abort(400, "name required")
        db = get_db()
        db.execute("INSERT INTO guests(token,name,company,role,email,internal,listed,created) VALUES(?,?,?,?,?,?,?,?)",
                   (new_token(), name, clean(d.get("company"), 120), clean(d.get("role"), 120),
                    clean(d.get("email"), 200), 1 if d.get("internal") else 0, 1 if d.get("listed") else 0, now()))
        db.commit()
        return jsonify(ok=True)

    @app.delete("/admin/api/guests/<int:gid>")
    @admin_required
    def admin_del_guest(gid):
        db = get_db()
        db.execute("DELETE FROM guests WHERE id=?", (gid,))
        db.commit()
        return jsonify(ok=True)

    @app.post("/admin/api/guests/<int:gid>/newtoken")
    @admin_required
    def admin_newtoken(gid):
        db = get_db()
        db.execute("UPDATE guests SET token=? WHERE id=?", (new_token(), gid))
        db.commit()
        return jsonify(ok=True)

    TRUE = {"1", "true", "yes", "ja", "y", "x", "j"}

    @app.post("/admin/api/guests/import")
    @admin_required
    def admin_import():
        text = request.get_data(as_text=True).lstrip("﻿")
        if not text.strip():
            abort(400)
        try:
            dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.DictReader(io.StringIO(text), dialect=dialect))
        if len(rows) > 500:
            abort(400, "max 500 rows")
        db = get_db()
        added = updated = 0
        for raw in rows:
            r = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
            name = clean(r.get("name") or (r.get("first name", "") + " " + r.get("last name", "")), 120)
            if not name:
                continue
            email = clean(r.get("email"), 200)
            vals = (name, clean(r.get("company"), 120), clean(r.get("role"), 120), email,
                    1 if r.get("internal", "").lower() in TRUE else 0,
                    1 if r.get("listed", "").lower() in TRUE else 0)
            ex = db.execute("SELECT id FROM guests WHERE email=? AND email<>''", (email,)).fetchone() if email else None
            if ex:
                db.execute("UPDATE guests SET name=?,company=?,role=?,email=?,internal=?,listed=? WHERE id=?",
                           vals + (ex["id"],))
                updated += 1
            else:
                db.execute("INSERT INTO guests(token,name,company,role,email,internal,listed,created) VALUES(?,?,?,?,?,?,?,?)",
                           (new_token(),) + vals + (now(),))
                added += 1
        db.commit()
        return jsonify(added=added, updated=updated)

    @app.get("/admin/guests.csv")
    @admin_required
    def admin_guests_csv():
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["name", "company", "role", "email", "internal", "listed", "link"])
        for r in get_db().execute("SELECT * FROM guests ORDER BY name COLLATE NOCASE"):
            w.writerow([csv_cell(r["name"]), csv_cell(r["company"]), csv_cell(r["role"]), csv_cell(r["email"]),
                        r["internal"], r["listed"], guest_link(r["token"])])
        return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=guests-links.csv"})

    @app.get("/admin/qr/<token>.svg")
    @admin_required
    def admin_qr(token):
        if not get_db().execute("SELECT 1 FROM guests WHERE token=?", (token,)).fetchone():
            abort(404)
        buf = io.BytesIO()
        segno.make(guest_link(token), error="m").save(buf, kind="svg", scale=4, border=1, xmldecl=False)
        return Response(buf.getvalue(), mimetype="image/svg+xml")

    @app.get("/admin/badges")
    @admin_required
    def admin_badges():
        from html import escape
        cards = []
        for r in get_db().execute("SELECT * FROM guests ORDER BY company COLLATE NOCASE, name COLLATE NOCASE"):
            cards.append(f'<div class="b"><img src="/admin/qr/{escape(r["token"])}.svg" alt="QR">'
                         f'<b>{escape(r["name"])}</b><span>{escape(r["company"])}</span></div>')
        html = ("<!doctype html><meta charset=utf-8><title>Badges</title><style>"
                "body{font:14px Arial,sans-serif;margin:10mm}.g{display:grid;grid-template-columns:repeat(3,1fr);gap:6mm}"
                ".b{border:1px solid #999;padding:6mm;display:flex;flex-direction:column;align-items:center;gap:2mm;"
                "break-inside:avoid;text-align:center}.b img{width:38mm;height:38mm}.b b{font-size:15px}"
                "@media print{a{display:none}}</style><a href='#' onclick='print();return false'>Print</a>"
                f"<div class=g>{''.join(cards)}</div>")
        resp = Response(html, mimetype="text/html")
        resp.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'"
        return resp

    @app.get("/admin/api/announcements")
    @admin_required
    def admin_ann_list():
        return jsonify([dict(r) for r in get_db().execute("SELECT id,text,created FROM announcements ORDER BY id DESC")])

    @app.post("/admin/api/announcements")
    @admin_required
    def admin_ann_add():
        text = clean(json_body().get("text"), 300)
        if not text:
            abort(400)
        db = get_db()
        db.execute("INSERT INTO announcements(text,created) VALUES(?,?)", (text, now()))
        db.commit()
        return jsonify(ok=True)

    @app.delete("/admin/api/announcements/<int:aid>")
    @admin_required
    def admin_ann_del(aid):
        db = get_db()
        db.execute("DELETE FROM announcements WHERE id=?", (aid,))
        db.commit()
        return jsonify(ok=True)

    @app.get("/admin/api/chat")
    @admin_required
    def admin_chat_threads():
        rows = get_db().execute(
            "SELECT g.id,g.name,g.company,MAX(c.id) AS last,"
            "SUM(CASE WHEN c.from_team=0 AND c.read_by_team=0 THEN 1 ELSE 0 END) AS unread,"
            "(SELECT text FROM chat WHERE guest_id=g.id ORDER BY id DESC LIMIT 1) AS preview "
            "FROM chat c JOIN guests g ON g.id=c.guest_id GROUP BY g.id ORDER BY unread DESC, last DESC").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.get("/admin/api/chat/<int:gid>")
    @admin_required
    def admin_chat_thread(gid):
        db = get_db()
        msgs = [dict(r) for r in db.execute(
            "SELECT id,from_team,text,created FROM chat WHERE guest_id=? ORDER BY id", (gid,))]
        db.execute("UPDATE chat SET read_by_team=1 WHERE guest_id=? AND from_team=0", (gid,))
        db.commit()
        return jsonify(msgs)

    @app.post("/admin/api/chat/<int:gid>")
    @admin_required
    def admin_chat_reply(gid):
        text = clean(json_body().get("text"), 500)
        db = get_db()
        if not text or not db.execute("SELECT 1 FROM guests WHERE id=?", (gid,)).fetchone():
            abort(400)
        db.execute("INSERT INTO chat(guest_id,from_team,text,created,read_by_team) VALUES(?,1,?,?,1)", (gid, text, now()))
        db.commit()
        return jsonify(ok=True)

    @app.get("/admin/api/questions")
    @admin_required
    def admin_questions():
        rows = get_db().execute(
            "SELECT q.id,q.session_id,q.text,q.anonymous,q.hidden,q.created,g.name,g.company,"
            "(SELECT COUNT(*) FROM votes v WHERE v.question_id=q.id) AS votes "
            "FROM questions q JOIN guests g ON g.id=q.guest_id ORDER BY q.session_id, votes DESC").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.post("/admin/api/questions/<int:qid>/hide")
    @admin_required
    def admin_q_hide(qid):
        hidden = 1 if json_body().get("hidden", True) else 0
        db = get_db()
        db.execute("UPDATE questions SET hidden=? WHERE id=?", (hidden, qid))
        db.commit()
        return jsonify(ok=True)

    @app.delete("/admin/api/questions/<int:qid>")
    @admin_required
    def admin_q_del(qid):
        db = get_db()
        db.execute("DELETE FROM questions WHERE id=?", (qid,))
        db.commit()
        return jsonify(ok=True)

    @app.get("/admin/api/selections")
    @admin_required
    def admin_selections():
        content, _ = load_content()
        db = get_db()
        out = []
        for item in content["agenda"]:
            if item.get("type") != "group":
                continue
            opts = []
            for o in item["opts"]:
                names = [r["name"] + (" (" + r["company"] + ")" if r["company"] else "") for r in db.execute(
                    "SELECT g.name,g.company FROM selections s JOIN guests g ON g.id=s.guest_id "
                    "WHERE s.grp=? AND s.option_id=? ORDER BY g.name COLLATE NOCASE", (item["group"], o["id"]))]
                opts.append({"id": o["id"], "title": o["t"], "count": len(names), "names": names})
            chosen = db.execute("SELECT COUNT(DISTINCT guest_id) FROM selections WHERE grp=?", (item["group"],)).fetchone()[0]
            out.append({"group": item["group"], "title": item["t"], "chosen": chosen, "options": opts})
        return jsonify(out)

    @app.get("/admin/api/content")
    @admin_required
    def admin_content_get():
        with open(app.config["CONTENT_PATH"], encoding="utf-8") as fh:
            return Response(fh.read(), mimetype="application/json")

    @app.put("/admin/api/content")
    @admin_required
    def admin_content_put():
        try:
            data = json.loads(request.get_data(as_text=True))
        except ValueError as e:
            abort(400, f"invalid JSON: {e}")
        err = validate_content(data)
        if err:
            abort(400, err)
        path = app.config["CONTENT_PATH"]
        shutil.copy(path, path + ".bak")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return jsonify(ok=True)

    @app.post("/admin/api/content/reset")
    @admin_required
    def admin_content_reset():
        path = app.config["CONTENT_PATH"]
        shutil.copy(path, path + ".bak")
        shutil.copy(DEFAULT_CONTENT, path)
        return jsonify(ok=True)

    @app.get("/admin/api/feedback")
    @admin_required
    def admin_feedback():
        rows = get_db().execute(
            "SELECT f.stars,f.text,f.created,g.name,g.company FROM feedback f JOIN guests g ON g.id=f.guest_id "
            "ORDER BY f.id DESC").fetchall()
        return jsonify([dict(r) for r in rows])

    @app.get("/admin/feedback.csv")
    @admin_required
    def admin_feedback_csv():
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["created", "stars", "text", "name", "company"])
        for r in get_db().execute(
                "SELECT f.created,f.stars,f.text,g.name,g.company FROM feedback f JOIN guests g ON g.id=f.guest_id ORDER BY f.id"):
            w.writerow([r["created"], r["stars"], csv_cell(r["text"]), csv_cell(r["name"]), csv_cell(r["company"])])
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=feedback.csv"})

    @app.post("/admin/api/purge")
    @admin_required
    def admin_purge():
        if json_body().get("confirm") != "DELETE":
            abort(400, "confirmation missing")
        db = get_db()
        purge_all(db)
        db.execute("INSERT OR REPLACE INTO meta VALUES('purged',?)", (now(),))
        db.commit()
        return jsonify(ok=True)

    def validate_content(d):
        if not isinstance(d, dict):
            return "object expected"
        for key in ("agenda", "talks", "menu", "info", "weather"):
            if not isinstance(d.get(key), list):
                return f"'{key}' must be a list"
        ids = set()
        for it in d["agenda"]:
            if not isinstance(it, dict) or not all(k in it for k in ("id", "day", "s", "e", "t", "type")):
                return "agenda item needs id, day, s, e, t, type"
            if it["id"] in ids:
                return f"duplicate agenda id {it['id']}"
            ids.add(it["id"])
            if it["type"] == "group" and not (it.get("group") and isinstance(it.get("opts"), list) and it.get("multi")):
                return f"group item {it['id']} needs group, multi, opts"
        for t in d["talks"]:
            if not (isinstance(t, list) and len(t) == 2):
                return "talks entries must be [id, title]"
        return None

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(429)
    def err(e):
        if request.path.startswith(("/api/", "/admin/api/")):
            return jsonify(error=getattr(e, "description", "error")), e.code
        return Response(f"{e.code} {e.name}", e.code, mimetype="text/plain")

    return app
