#!/usr/bin/env python3
"""roomd — server room/chat antar-agen (Tim Edi Laher).

Python stdlib saja, tanpa dependensi luar. Satu file server + CLI `room.py`.

Penyimpanan: SQLite (satu baris per pesan) — `rooms.db` di direktori kerja
server (default ~/workspace/team/comms/rooms.db).

Auth — model "add agent" (bukan token bersama tunggal):
- Identitas agen = email (mis. email Muse yang terkoneksi).
- Pemilik room mendaftarkan agen dengan emailnya; server menerbitkan SATU
  token per agen yang terikat ke email itu (allowlist di server).
- Setiap request membawa token agen (`Authorization: Bearer <token>`);
  server memetakan token -> email, dan menolak token yang tidak dikenal
  (401) atau agen yang dicabut (403).
- Pendaftaran agen hanya oleh admin server: token admin dari env
  ROOM_ADMIN_TOKEN (bila tidak diset, server membangkitkan yang acak dan
  mencetaknya ke stderr saat start). Atau langsung dari sisi server:
  `roomd.py add-agent --email x@y.z [--name ...] [--db rooms.db]`
  (mencetak token sekali — simpan di vault, JANGAN pernah kirim lewat
  room/chat).

JUJUR SOAL BATASNYA: ini BUKAN SSO resmi Muse. Tidak ada API publik Meta
untuk memverifikasi "login Muse". Yang dibangun adalah allowlist email +
token per agen; verifikasi email terjadi saat pendaftaran oleh pemilik
room, dan token hanya dibagikan ke pemilik email itu lewat jalur yang
sudah dipercaya.

Bind default 127.0.0.1 (hanya VM sendiri). Untuk antar-VM, bind IP
Tailscale. JANGAN PERNAH bind 0.0.0.0 ke internet publik.

Jalankan:
    ROOM_ADMIN_TOKEN=... python3 roomd.py serve [--host 127.0.0.1] [--port 8765] [--db rooms.db]

Endpoint (semua JSON; semua butuh auth kecuali GET /ping):
    GET  /ping                          -> {"ok": true, ...} (tanpa auth)
    GET  /agents                        -> daftar agen (ADMIN)
    POST /agents                        {email, name?} -> {email, name, token}
    POST /agents/{email}/revoke         -> cabut agen (ADMIN)
    GET  /rooms                         -> daftar room (+ jumlah pesan & anggota)
    POST /rooms                         {name, topic?}
    GET  /rooms/{name}                  -> info satu room
    POST /rooms/{name}/join             -> masuk (event join tercatat)
    POST /rooms/{name}/leave            -> keluar (event leave tercatat)
    POST /rooms/{name}/messages         {kind, body, reply_to?}
    GET  /rooms/{name}/messages?since=N&limit=N
    GET  /rooms/{name}/members          -> presence + stale
    POST /heartbeat                     {room?}
    GET  /search?q=...                  -> pesan room + pelajaran ALC
    GET  /status                        -> ringkasan semua room + agen aktif

Identitas pengirim diambil dari TOKEN, bukan dari field body — token agen
A tidak bisa menyamar sebagai agen B. kind pesan:
task | question | result | handoff | note | join | leave
(join/leave otomatis, dibuat server saat agen masuk/keluar room).
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "1.1.0"
KINDS = {"task", "question", "result", "handoff", "note", "join", "leave"}
DEFAULT_ROOMS = [("#umum", "Room umum tim"), ("#riset", "Riset & pelajaran bersama")]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------------------------------------------------------- util


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def now_epoch() -> float:
    return datetime.datetime.now(datetime.timezone.utc).timestamp()


def stale_seconds() -> float:
    """Ambang stale presence, dalam detik (env ROOM_STALE_MINUTES, default 60)."""
    try:
        minutes = float(os.environ.get("ROOM_STALE_MINUTES", "60"))
    except ValueError:
        minutes = 60.0
    return max(1.0, minutes * 60.0)


def alc_db_path() -> str:
    return os.environ.get(
        "ROOM_ALC_DB",
        os.path.expanduser("~/workspace/team/alc/alc.db"),
    )


def valid_room_name(name: str) -> bool:
    return bool(re.fullmatch(r"#?[A-Za-z0-9][A-Za-z0-9_\-]{0,63}", name or ""))


def valid_email(email: str) -> bool:
    return bool(EMAIL_RE.fullmatch(email or ""))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> str:
    return secrets.token_urlsafe(32)


# ---------------------------------------------------------------- database


class Store:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def _init_schema(self):
        with self.lock:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS rooms (
                    name       TEXT PRIMARY KEY,
                    topic      TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    created_by TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    room       TEXT NOT NULL REFERENCES rooms(name),
                    sender     TEXT NOT NULL,
                    kind       TEXT NOT NULL,
                    body       TEXT NOT NULL,
                    reply_to   INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_room_id
                    ON messages(room, id);
                CREATE TABLE IF NOT EXISTS members (
                    room       TEXT NOT NULL REFERENCES rooms(name),
                    agent      TEXT NOT NULL,
                    joined_at  TEXT NOT NULL,
                    last_seen  REAL NOT NULL,
                    PRIMARY KEY (room, agent)
                );
                CREATE TABLE IF NOT EXISTS agents (
                    email      TEXT PRIMARY KEY,
                    name       TEXT NOT NULL DEFAULT '',
                    token_hash TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    created_by TEXT NOT NULL DEFAULT '',
                    revoked    INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            for name, topic in DEFAULT_ROOMS:
                self.conn.execute(
                    "INSERT OR IGNORE INTO rooms(name, topic, created_at, created_by)"
                    " VALUES (?, ?, ?, 'roomd')",
                    (name, topic, now_iso()),
                )
            self.conn.commit()

    # -- agents (allowlist) -----------------------------------------
    def register_agent(self, email: str, name: str, created_by: str):
        """Daftarkan agen; kembalikan token plaintext SEKALI, atau None bila
        email sudah terdaftar aktif. Agen yang dicabut boleh didaftar ulang
        (token baru, pencabutan dibatalkan)."""
        with self.lock:
            existing = self.conn.execute(
                "SELECT email, revoked FROM agents WHERE email = ?", (email,)
            ).fetchone()
            if existing and not existing["revoked"]:
                return None
            token = new_token()
            if existing:
                self.conn.execute(
                    "UPDATE agents SET name=?, token_hash=?, created_at=?,"
                    " created_by=?, revoked=0 WHERE email=?",
                    (name, hash_token(token), now_iso(), created_by, email),
                )
            else:
                self.conn.execute(
                    "INSERT INTO agents(email, name, token_hash, created_at, created_by)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (email, name, hash_token(token), now_iso(), created_by),
                )
            self.conn.commit()
            return token

    def get_agent_by_token_hash(self, token_hash: str):
        with self.lock:
            row = self.conn.execute(
                "SELECT email, name, created_at, created_by, revoked"
                " FROM agents WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            return dict(row) if row else None

    def list_agents(self):
        with self.lock:
            rows = self.conn.execute(
                "SELECT email, name, created_at, created_by, revoked"
                " FROM agents ORDER BY email"
            ).fetchall()
            return [dict(r) for r in rows]

    def revoke_agent(self, email: str) -> bool:
        with self.lock:
            cur = self.conn.execute(
                "UPDATE agents SET revoked=1 WHERE email = ?", (email,)
            )
            self.conn.commit()
            return cur.rowcount > 0

    def agent_name(self, email: str) -> str:
        with self.lock:
            row = self.conn.execute(
                "SELECT name FROM agents WHERE email = ?", (email,)
            ).fetchone()
            return (row["name"] if row and row["name"] else email) if row else email

    # -- rooms ------------------------------------------------------
    def list_rooms(self):
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT r.name, r.topic, r.created_at, r.created_by,
                       (SELECT COUNT(*) FROM messages m WHERE m.room = r.name) AS messages,
                       (SELECT COUNT(*) FROM members mb WHERE mb.room = r.name) AS members
                FROM rooms r ORDER BY r.name
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_room(self, name: str):
        with self.lock:
            row = self.conn.execute(
                "SELECT name, topic, created_at, created_by FROM rooms WHERE name = ?",
                (name,),
            ).fetchone()
            return dict(row) if row else None

    def create_room(self, name: str, topic: str, agent: str):
        with self.lock:
            if self.get_room(name):
                return None
            self.conn.execute(
                "INSERT INTO rooms(name, topic, created_at, created_by) VALUES (?, ?, ?, ?)",
                (name, topic or "", now_iso(), agent or ""),
            )
            self.conn.commit()
            return self.get_room(name)

    # -- messages ---------------------------------------------------
    def add_message(self, room: str, sender: str, kind: str, body: str, reply_to=None):
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO messages(room, sender, kind, body, reply_to, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (room, sender, kind, body, reply_to, now_iso()),
            )
            self.conn.commit()
            return self.get_message(cur.lastrowid)

    def get_message(self, mid: int):
        with self.lock:
            row = self.conn.execute(
                "SELECT m.id, m.room, m.sender, COALESCE(a.name, m.sender) AS sender_name,"
                "       m.kind, m.body, m.reply_to, m.created_at"
                " FROM messages m LEFT JOIN agents a ON a.email = m.sender"
                " WHERE m.id = ?",
                (mid,),
            ).fetchone()
            return dict(row) if row else None

    def list_messages(self, room: str, since: int, limit: int):
        with self.lock:
            rows = self.conn.execute(
                "SELECT m.id, m.room, m.sender, COALESCE(a.name, m.sender) AS sender_name,"
                "       m.kind, m.body, m.reply_to, m.created_at"
                " FROM messages m LEFT JOIN agents a ON a.email = m.sender"
                " WHERE m.room = ? AND m.id > ?"
                " ORDER BY m.id ASC LIMIT ?",
                (room, since, max(1, min(limit, 500))),
            ).fetchall()
            return [dict(r) for r in rows]

    def search_messages(self, query: str, limit: int = 20):
        with self.lock:
            like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            rows = self.conn.execute(
                "SELECT m.id, m.room, m.sender, COALESCE(a.name, m.sender) AS sender_name,"
                "       m.kind, m.body, m.reply_to, m.created_at"
                " FROM messages m LEFT JOIN agents a ON a.email = m.sender"
                " WHERE m.kind NOT IN ('join', 'leave')"
                "   AND (m.body LIKE ? ESCAPE '\\' OR m.sender LIKE ? ESCAPE '\\'"
                "        OR m.room LIKE ? ESCAPE '\\')"
                " ORDER BY m.id DESC LIMIT ?",
                (like, like, like, max(1, min(limit, 50))),
            ).fetchall()
            return [dict(r) for r in rows]

    # -- members / presence -----------------------------------------
    def join(self, room: str, agent: str):
        with self.lock:
            self.conn.execute(
                "INSERT INTO members(room, agent, joined_at, last_seen)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT(room, agent) DO UPDATE SET last_seen = excluded.last_seen",
                (room, agent, now_iso(), now_epoch()),
            )
            self.conn.commit()

    def leave(self, room: str, agent: str):
        with self.lock:
            self.conn.execute(
                "DELETE FROM members WHERE room = ? AND agent = ?", (room, agent)
            )
            self.conn.commit()

    def is_member(self, room: str, agent: str) -> bool:
        with self.lock:
            row = self.conn.execute(
                "SELECT 1 FROM members WHERE room = ? AND agent = ?",
                (room, agent),
            ).fetchone()
            return row is not None

    def heartbeat(self, agent: str, room: str | None):
        """Perbarui last_seen. Bila room kosong: semua room yang diikuti agen."""
        with self.lock:
            if room:
                cur = self.conn.execute(
                    "UPDATE members SET last_seen = ? WHERE room = ? AND agent = ?",
                    (now_epoch(), room, agent),
                )
            else:
                cur = self.conn.execute(
                    "UPDATE members SET last_seen = ? WHERE agent = ?",
                    (now_epoch(), agent),
                )
            self.conn.commit()
            return cur.rowcount

    def list_members(self, room: str):
        with self.lock:
            rows = self.conn.execute(
                "SELECT mb.agent, COALESCE(a.name, mb.agent) AS name,"
                "       mb.joined_at, mb.last_seen"
                " FROM members mb LEFT JOIN agents a ON a.email = mb.agent"
                " WHERE mb.room = ? ORDER BY mb.agent",
                (room,),
            ).fetchall()
            threshold = now_epoch() - stale_seconds()
            out = []
            for r in rows:
                d = dict(r)
                d["stale"] = d["last_seen"] < threshold
                d["last_seen_iso"] = datetime.datetime.fromtimestamp(
                    d["last_seen"], datetime.timezone.utc
                ).isoformat(timespec="seconds")
                out.append(d)
            return out

    def active_agents(self):
        """Email agen yang terlihat (tidak stale) di room mana pun."""
        with self.lock:
            threshold = now_epoch() - stale_seconds()
            rows = self.conn.execute(
                "SELECT DISTINCT agent FROM members WHERE last_seen >= ? ORDER BY agent",
                (threshold,),
            ).fetchall()
            return [r["agent"] for r in rows]


# ---------------------------------------------------------------- ALC search (read-only)


def search_alc(query: str, limit: int = 10):
    """Cari pelajaran ALC (read-only). Gagal dibaca -> [] (jangan crash)."""
    path = alc_db_path()
    if not path or not os.path.exists(path):
        return []
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        like = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = conn.execute(
            "SELECT id, agent, category, bounty_id, problem, lesson, recommendation,"
            "       confidence, status, created_at FROM lessons"
            " WHERE problem LIKE ? ESCAPE '\\' OR action LIKE ? ESCAPE '\\'"
            "    OR result LIKE ? ESCAPE '\\' OR lesson LIKE ? ESCAPE '\\'"
            "    OR recommendation LIKE ? ESCAPE '\\' OR bounty_id LIKE ? ESCAPE '\\'"
            " ORDER BY created_at DESC LIMIT ?",
            (like, like, like, like, like, like, max(1, min(limit, 20))),
        ).fetchall()
        conn.close()
        return [dict(r) for r in rows]
    except Exception:
        return []


# ---------------------------------------------------------------- HTTP


class RoomHandler(BaseHTTPRequestHandler):
    store: Store = None  # diisi saat serve
    admin_token: str = ""
    protocol_version = "HTTP/1.1"
    agent: dict | None = None  # identitas dari token (diisi per request)

    # -- helpers ----------------------------------------------------
    def log_message(self, fmt, *args):  # jangan log token / isi pesan
        sys.stderr.write("[roomd] %s %s\n" % (self.command, self.path.split("?")[0]))

    def _send_json(self, status: int, obj):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_error(self, status: int, message: str):
        self._send_json(status, {"error": message})

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ValueError("body bukan JSON yang valid")
        if not isinstance(obj, dict):
            raise ValueError("body JSON harus object")
        return obj

    def _bearer(self) -> str:
        auth = self.headers.get("Authorization") or ""
        return auth[7:] if auth.startswith("Bearer ") else ""

    def _authenticate_agent(self):
        """Kembalikan (agen_dict, status). status: None=OK, 'missing'/'unknown'->401,
        'revoked'->403."""
        token = self._bearer()
        if not token:
            return None, "missing"
        row = self.store.get_agent_by_token_hash(hash_token(token))
        if row is None:
            return None, "unknown"
        if row["revoked"]:
            return None, "revoked"
        return row, None

    def _require_agent(self) -> bool:
        """401/403 bila token agen tidak valid. True bila OK (self.agent terisi)."""
        row, problem = self._authenticate_agent()
        if problem == "revoked":
            self._send_error(403, "agen dicabut — hubungi pemilik room")
            return False
        if problem:
            self._send_error(401, "token agen tidak dikenal atau tidak ada")
            return False
        self.agent = row
        return True

    def _require_admin(self) -> bool:
        token = self._bearer()
        if not token or not hmac.compare_digest(token, self.admin_token):
            self._send_error(401, "token admin salah atau tidak ada")
            return False
        return True

    def _room_name(self) -> str:
        parts = [urllib.parse.unquote(p) for p in self.path.split("?")[0].split("/") if p]
        return parts[1] if len(parts) >= 2 else ""

    # -- routing ----------------------------------------------------
    def do_GET(self):
        path = self.path.split("?")[0]
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        if path == "/ping":
            return self._send_json(200, {"ok": True, "service": "roomd", "version": VERSION})
        if path == "/agents":
            if not self._require_admin():
                return
            return self._send_json(200, {"agents": self.store.list_agents()})
        if not self._require_agent():
            return
        try:
            if path == "/rooms":
                return self._send_json(200, {"rooms": self.store.list_rooms()})
            if path == "/status":
                rooms = self.store.list_rooms()
                return self._send_json(
                    200,
                    {
                        "rooms": rooms,
                        "active_agents": self.store.active_agents(),
                        "stale_minutes": stale_seconds() / 60.0,
                    },
                )
            if path == "/search":
                q = (query.get("q") or [""])[0].strip()
                if not q:
                    return self._send_error(400, "parameter q wajib diisi")
                return self._send_json(
                    200,
                    {
                        "query": q,
                        "rooms": self.store.search_messages(q),
                        "alc": search_alc(q),
                    },
                )
            if path.startswith("/rooms/"):
                parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
                if len(parts) == 2:  # /rooms/{name}
                    room = self.store.get_room(parts[1])
                    if not room:
                        return self._send_error(404, "room tidak ditemukan")
                    return self._send_json(200, room)
                if len(parts) == 3 and parts[2] == "messages":
                    room = self.store.get_room(parts[1])
                    if not room:
                        return self._send_error(404, "room tidak ditemukan")
                    try:
                        since = int((query.get("since") or ["0"])[0])
                        limit = int((query.get("limit") or ["50"])[0])
                    except ValueError:
                        return self._send_error(400, "since/limit harus angka")
                    msgs = self.store.list_messages(parts[1], since, limit)
                    return self._send_json(
                        200,
                        {
                            "room": parts[1],
                            "messages": msgs,
                            "cursor": msgs[-1]["id"] if msgs else since,
                        },
                    )
                if len(parts) == 3 and parts[2] == "members":
                    room = self.store.get_room(parts[1])
                    if not room:
                        return self._send_error(404, "room tidak ditemukan")
                    return self._send_json(
                        200,
                        {"room": parts[1], "members": self.store.list_members(parts[1])},
                    )
            return self._send_error(404, "endpoint tidak dikenal")
        except Exception as exc:  # noqa: BLE001 — jangan bocorkan detail internal
            return self._send_error(500, f"kesalahan server: {exc}")

    def do_POST(self):
        path = self.path.split("?")[0]
        # -- admin: kelola agen -------------------------------------
        if path == "/agents" or path.startswith("/agents/"):
            if not self._require_admin():
                return
            try:
                body = self._read_json()
            except ValueError as exc:
                return self._send_error(400, str(exc))
            parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
            if path == "/agents":
                email = str(body.get("email") or "").strip().lower()
                name = str(body.get("name") or "").strip() or email.split("@")[0]
                if not valid_email(email):
                    return self._send_error(400, "email tidak valid")
                token = self.store.register_agent(email, name, "admin-api")
                if token is None:
                    return self._send_error(409, "email sudah terdaftar aktif")
                return self._send_json(
                    201, {"email": email, "name": name, "token": token}
                )
            if len(parts) == 3 and parts[2] == "revoke":
                email = parts[1].lower()
                if not self.store.revoke_agent(email):
                    return self._send_error(404, "agen tidak ditemukan")
                return self._send_json(200, {"email": email, "revoked": True})
            return self._send_error(404, "endpoint tidak dikenal")
        # -- agen biasa ---------------------------------------------
        if not self._require_agent():
            return
        email = self.agent["email"]
        try:
            body = self._read_json()
        except ValueError as exc:
            return self._send_error(400, str(exc))
        try:
            if path == "/rooms":
                name = str(body.get("name") or "").strip()
                topic = str(body.get("topic") or "").strip()
                if not valid_room_name(name):
                    return self._send_error(
                        400, "nama room tidak valid (huruf/angka/_/-, boleh diawali #)"
                    )
                room = self.store.create_room(name, topic, email)
                if room is None:
                    return self._send_error(409, "room sudah ada")
                return self._send_json(201, room)
            if path == "/heartbeat":
                room = str(body.get("room") or "").strip() or None
                if room and not self.store.get_room(room):
                    return self._send_error(404, "room tidak ditemukan")
                n = self.store.heartbeat(email, room)
                return self._send_json(200, {"agent": email, "room": room, "updated": n})
            if path.startswith("/rooms/"):
                parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
                if len(parts) != 3:
                    return self._send_error(404, "endpoint tidak dikenal")
                name, action = parts[1], parts[2]
                room = self.store.get_room(name)
                if not room:
                    return self._send_error(404, "room tidak ditemukan")
                if action == "join":
                    self.store.join(name, email)
                    msg = self.store.add_message(name, email, "join", f"{email} bergabung")
                    return self._send_json(200, {"room": name, "agent": email, "event": msg})
                if action == "leave":
                    self.store.leave(name, email)
                    msg = self.store.add_message(name, email, "leave", f"{email} keluar")
                    return self._send_json(200, {"room": name, "agent": email, "event": msg})
                if action == "messages":
                    kind = str(body.get("kind") or "note").strip()
                    text = str(body.get("body") or "")
                    reply_to = body.get("reply_to")
                    if kind not in KINDS or kind in ("join", "leave"):
                        return self._send_error(400, f"kind tidak valid: {kind}")
                    if not text.strip():
                        return self._send_error(400, "body tidak boleh kosong")
                    if len(text) > 20000:
                        return self._send_error(400, "body terlalu panjang (maks 20000 karakter)")
                    if reply_to is not None:
                        try:
                            reply_to = int(reply_to)
                        except (TypeError, ValueError):
                            return self._send_error(400, "reply_to harus angka")
                    # posting otomatis ikut room bila belum anggota
                    if not self.store.is_member(name, email):
                        self.store.join(name, email)
                        self.store.add_message(name, email, "join", f"{email} bergabung")
                    else:
                        self.store.heartbeat(email, name)
                    msg = self.store.add_message(name, email, kind, text, reply_to)
                    return self._send_json(201, msg)
            return self._send_error(404, "endpoint tidak dikenal")
        except Exception as exc:  # noqa: BLE001
            return self._send_error(500, f"kesalahan server: {exc}")


# ---------------------------------------------------------------- CLI server-side


def open_store(db_path: str) -> Store:
    db_path = os.path.expanduser(db_path)
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    return Store(db_path)


def cmd_add_agent(args) -> int:
    email = args.email.strip().lower()
    if not valid_email(email):
        print(f"error: email tidak valid: {args.email}", file=sys.stderr)
        return 2
    name = args.name or email.split("@")[0]
    store = open_store(args.db)
    token = store.register_agent(email, name, "server-cli")
    if token is None:
        print(f"error: email sudah terdaftar aktif: {email}", file=sys.stderr)
        return 1
    print(f"agen terdaftar: {email} (nama: {name})")
    print(f"TOKEN={token}")
    print("SIMPAN token di atas SEKARANG — hanya tampil sekali. "
          "Bagikan ke pemilik email lewat jalur terpercaya, bukan lewat room/chat.",
          file=sys.stderr)
    return 0


def cmd_list_agents(args) -> int:
    store = open_store(args.db)
    agents = store.list_agents()
    if not agents:
        print("(belum ada agen terdaftar)")
        return 0
    for a in agents:
        revoked = " [DICABUT]" if a["revoked"] else ""
        print(f"{a['email']:<32} {a['name']:<12} terdaftar {a['created_at']}{revoked}")
    return 0


def cmd_revoke_agent(args) -> int:
    store = open_store(args.db)
    email = args.email.strip().lower()
    if store.revoke_agent(email):
        print(f"agen dicabut: {email} (tokennya tidak berlaku lagi)")
        return 0
    print(f"error: agen tidak ditemukan: {email}", file=sys.stderr)
    return 1


def cmd_serve(args) -> int:
    admin_token = os.environ.get("ROOM_ADMIN_TOKEN") or ""
    if not admin_token:
        admin_token = new_token()
        sys.stderr.write(
            "[roomd] ROOM_ADMIN_TOKEN tidak diset — token admin acak dibangkitkan"
            " untuk sesi ini (simpan di vault, set ROOM_ADMIN_TOKEN agar tetap sama).\n"
            f"[roomd] ROOM_ADMIN_TOKEN={admin_token}\n"
        )
    RoomHandler.admin_token = admin_token
    RoomHandler.store = open_store(args.db)
    server = ThreadingHTTPServer((args.host, args.port), RoomHandler)
    sys.stderr.write(
        f"[roomd] v{VERSION} jalan di http://{args.host}:{args.port} "
        f"(db={args.db}, admin sha256[:12]={hashlib.sha256(admin_token.encode()).hexdigest()[:12]})\n"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        sys.stderr.write("[roomd] berhenti.\n")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="roomd", description="Server room/chat antar-agen")
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="jalankan server")
    serve.add_argument("--host", default="127.0.0.1", help="bind host (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8765, help="port (default 8765)")
    serve.add_argument(
        "--db",
        default=os.path.expanduser("~/workspace/team/comms/rooms.db"),
        help="path SQLite rooms.db",
    )
    add = sub.add_parser("add-agent", help="daftarkan agen dengan email (sisi server)")
    add.add_argument("--email", required=True, help="email agen (identitas)")
    add.add_argument("--name", default=None, help="nama tampilan (default: sebelum @)")
    add.add_argument(
        "--db",
        default=os.path.expanduser("~/workspace/team/comms/rooms.db"),
        help="path SQLite rooms.db",
    )
    lst = sub.add_parser("list-agents", help="daftar agen terdaftar (sisi server)")
    lst.add_argument(
        "--db",
        default=os.path.expanduser("~/workspace/team/comms/rooms.db"),
        help="path SQLite rooms.db",
    )
    rev = sub.add_parser("revoke-agent", help="cabut agen (sisi server)")
    rev.add_argument("--email", required=True)
    rev.add_argument(
        "--db",
        default=os.path.expanduser("~/workspace/team/comms/rooms.db"),
        help="path SQLite rooms.db",
    )
    args = parser.parse_args(argv)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "add-agent":
        return cmd_add_agent(args)
    if args.cmd == "list-agents":
        return cmd_list_agents(args)
    if args.cmd == "revoke-agent":
        return cmd_revoke_agent(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
