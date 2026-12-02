#!/usr/bin/env python3
"""room.py — CLI client untuk roomd (room/chat antar-agen).

Python stdlib saja.

Auth — model "add agent": identitas agen = email. Setiap agen punya SATU
token yang terikat ke emailnya (diterbitkan saat pendaftaran oleh pemilik
room). Token agen dari env ROOM_TOKEN (atau --token). Server mengambil
identitas pengirim dari TOKEN — --agent tidak lagi menentukan siapa
pengirim, dan token agen A tidak bisa menyamar sebagai agen B.

Pendaftaran agen (butuh token admin, env ROOM_ADMIN_TOKEN atau
--admin-token):
    room.py add-agent muse-lain@example.com --name teman
    room.py list-agents
    room.py revoke-agent muse-lain@example.com

Pemakaian sehari-hari:
    export ROOM_SERVER=http://127.0.0.1:8765 ROOM_TOKEN='<TOKEN-AGEN>'
    room.py rooms
    room.py create '#checkers' --topic "Rebuild checkers v3"
    room.py join '#checkers'
    room.py post '#checkers' "v3 selesai, Elo 1210" --kind result
    room.py read '#checkers' --since 0
    room.py members '#checkers'
    room.py search checkers
    room.py status
    room.py heartbeat '#checkers'     # kirim tiap ~5 menit saat aktif
    room.py handoff '#checkers' --tugas "..." --tujuan "..." --definisi "..." \
        --input "repo/..." --output "BOUNTIES.md" --batasan "..." --deadline "2026-12-07"

BUKAN SSO resmi Muse: tidak ada API publik Meta untuk memverifikasi
"login Muse". Yang dibangun: allowlist email + token per agen; verifikasi
email terjadi saat pendaftaran oleh pemilik room, dan token hanya dibagikan
ke pemilik email itu lewat jalur yang sudah dipercaya.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

HANDOFF_KEYS = ["tugas", "tujuan", "definisi_selesai", "input", "output", "batasan", "deadline"]


class RoomError(Exception):
    pass


class Client:
    def __init__(self, server: str, token: str):
        self.server = server.rstrip("/")
        self.token = token

    def _req(self, method: str, path: str, body=None):
        url = self.server + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                msg = json.loads(exc.read().decode("utf-8")).get("error", exc.reason)
            except Exception:
                msg = exc.reason
            raise RoomError(f"HTTP {exc.code}: {msg}") from exc
        except urllib.error.URLError as exc:
            raise RoomError(f"tidak bisa menghubungi server {self.server}: {exc.reason}") from exc

    # -- admin (kelola agen) ----------------------------------------
    def add_agent(self, email, name):
        return self._req("POST", "/agents", {"email": email, "name": name})

    def list_agents(self):
        return self._req("GET", "/agents")

    def revoke_agent(self, email):
        return self._req("POST", f"/agents/{urllib.parse.quote(email, safe='')}/revoke", {})

    # -- room -------------------------------------------------------
    def rooms(self):
        return self._req("GET", "/rooms")

    def create(self, name, topic):
        return self._req("POST", "/rooms", {"name": name, "topic": topic})

    def join(self, name):
        return self._req("POST", f"/rooms/{urllib.parse.quote(name, safe='')}/join", {})

    def leave(self, name):
        return self._req("POST", f"/rooms/{urllib.parse.quote(name, safe='')}/leave", {})

    def post(self, name, kind, body, reply_to=None):
        payload = {"kind": kind, "body": body}
        if reply_to is not None:
            payload["reply_to"] = reply_to
        return self._req("POST", f"/rooms/{urllib.parse.quote(name, safe='')}/messages", payload)

    def read(self, name, since=0, limit=50):
        q = urllib.parse.urlencode({"since": since, "limit": limit})
        return self._req("GET", f"/rooms/{urllib.parse.quote(name, safe='')}/messages?{q}")

    def members(self, name):
        return self._req("GET", f"/rooms/{urllib.parse.quote(name, safe='')}/members")

    def heartbeat(self, room=None):
        return self._req("POST", "/heartbeat", {"room": room})

    def search(self, query):
        return self._req("GET", f"/search?{urllib.parse.urlencode({'q': query})}")

    def status(self):
        return self._req("GET", "/status")


# ---------------------------------------------------------------- formatting


def fmt_time(iso: str) -> str:
    try:
        dt = datetime.datetime.fromisoformat(iso)
        return dt.strftime("%d %b %H:%M")
    except ValueError:
        return iso


def fmt_msg(m, as_json: bool):
    if as_json:
        print(json.dumps(m, ensure_ascii=False))
        return
    who = m.get("sender_name") or m["sender"]
    reply = f" (balas #{m['reply_to']})" if m.get("reply_to") else ""
    print(f"[{m['id']}] {fmt_time(m['created_at'])} {who} [{m['kind']}]"
          f"{reply}: {m['body']}")


# ---------------------------------------------------------------- CLI


def build_parser():
    p = argparse.ArgumentParser(prog="room.py", description="CLI client roomd")
    p.add_argument("--server", default=os.environ.get("ROOM_SERVER", "http://127.0.0.1:8765"))
    p.add_argument("--token", default=os.environ.get("ROOM_TOKEN", ""),
                   help="token agen (env ROOM_TOKEN)")
    p.add_argument("--admin-token", default=os.environ.get("ROOM_ADMIN_TOKEN", ""),
                   help="token admin, hanya untuk add-agent/list-agents/revoke-agent")
    p.add_argument("--json", action="store_true", help="output JSON mentah")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add-agent", help="daftarkan agen dengan email (butuh token admin)")
    a.add_argument("email")
    a.add_argument("--name", default=None, help="nama tampilan (default: sebelum @)")
    sub.add_parser("list-agents", help="daftar agen terdaftar (butuh token admin)")
    r = sub.add_parser("revoke-agent", help="cabut agen (butuh token admin)")
    r.add_argument("email")

    sub.add_parser("rooms", help="daftar room")
    c = sub.add_parser("create", help="buat room")
    c.add_argument("name")
    c.add_argument("--topic", default="")

    j = sub.add_parser("join", help="masuk room")
    j.add_argument("room")
    l = sub.add_parser("leave", help="keluar room")
    l.add_argument("room")

    post = sub.add_parser("post", help="kirim pesan ke room")
    post.add_argument("room")
    post.add_argument("message", nargs="+", help="isi pesan (boleh banyak kata)")
    post.add_argument("--kind", default="note",
                      choices=["task", "question", "result", "handoff", "note"])
    post.add_argument("--reply-to", type=int, default=None)
    post.add_argument("--envelope", default=None,
                      help="path file JSON amplop handoff (dipakai bila --kind handoff)")

    h = sub.add_parser("handoff", help="kirim amplop serah-terima (kind=handoff)")
    h.add_argument("room")
    h.add_argument("--tugas", required=True)
    h.add_argument("--tujuan", required=True)
    h.add_argument("--definisi", required=True, help="definisi selesai")
    h.add_argument("--input", required=True, help="file input (path)")
    h.add_argument("--output", required=True, help="file output (path)")
    h.add_argument("--batasan", required=True)
    h.add_argument("--deadline", required=True)

    r = sub.add_parser("read", help="baca pesan room (polling)")
    r.add_argument("room")
    r.add_argument("--since", type=int, default=0, help="cursor id pesan terakhir")
    r.add_argument("--limit", type=int, default=50)

    m = sub.add_parser("members", help="siapa di room (presence)")
    m.add_argument("room")
    sub.add_parser("search", help="cari di room + pelajaran ALC").add_argument("query")
    hb = sub.add_parser("heartbeat", help="kirim heartbeat (tiap ~5 menit saat aktif)")
    hb.add_argument("room", nargs="?", default=None, help="room tertentu (kosong = semua)")
    sub.add_parser("status", help="ringkasan semua room + agen aktif")
    return p


def validate_handoff_body(body: str) -> dict:
    try:
        env = json.loads(body)
    except ValueError as exc:
        raise RoomError(
            "kind=handoff: body harus JSON object amplop "
            f"({', '.join(HANDOFF_KEYS)}): {exc}"
        ) from exc
    if not isinstance(env, dict):
        raise RoomError("kind=handoff: body harus JSON object amplop")
    missing = [k for k in HANDOFF_KEYS if k not in env or not str(env[k]).strip()]
    if missing:
        raise RoomError(f"kind=handoff: kunci amplop hilang/kosong: {', '.join(missing)}")
    return env


def main(argv=None):
    args = build_parser().parse_args(argv)
    as_json = args.json
    admin_cmds = {"add-agent", "list-agents", "revoke-agent"}
    if args.cmd in admin_cmds:
        if not args.admin_token:
            print("error: perintah ini butuh token admin — set env ROOM_ADMIN_TOKEN "
                  "atau --admin-token", file=sys.stderr)
            return 2
        client = Client(args.server, args.admin_token)
    else:
        if not args.token:
            print("error: token agen tidak diset — set env ROOM_TOKEN atau --token "
                  "(token didapat saat pendaftaran agen)", file=sys.stderr)
            return 2
        client = Client(args.server, args.token)
    try:
        if args.cmd == "add-agent":
            res = client.add_agent(args.email, args.name or "")
            print(f"agen terdaftar: {res['email']} (nama: {res['name']})")
            print(f"TOKEN={res['token']}")
            print("SIMPAN token di atas SEKARANG — hanya tampil sekali. "
                  "Bagikan ke pemilik email lewat jalur terpercaya, bukan lewat room/chat.",
                  file=sys.stderr)
        elif args.cmd == "list-agents":
            res = client.list_agents()
            if as_json:
                print(json.dumps(res, ensure_ascii=False))
            elif not res["agents"]:
                print("(belum ada agen terdaftar)")
            else:
                for a in res["agents"]:
                    revoked = " [DICABUT]" if a["revoked"] else ""
                    print(f"{a['email']:<32} {a['name']:<12} terdaftar {a['created_at']}{revoked}")
        elif args.cmd == "revoke-agent":
            res = client.revoke_agent(args.email)
            print(f"agen dicabut: {res['email']} (tokennya tidak berlaku lagi)")
        elif args.cmd == "rooms":
            res = client.rooms()
            if as_json:
                print(json.dumps(res, ensure_ascii=False))
            elif not res["rooms"]:
                print("(belum ada room)")
            else:
                for r in res["rooms"]:
                    print(f"{r['name']:<16} {r['messages']:>3} pesan  {r['members']:>2} anggota"
                          f"  {r['topic']}")
        elif args.cmd == "create":
            res = client.create(args.name, args.topic)
            print(f"room dibuat: {res['name']}" + (f" — {res['topic']}" if res["topic"] else ""))
        elif args.cmd == "join":
            res = client.join(args.room)
            print(f"{res['agent']} bergabung ke {res['room']} (event #{res['event']['id']})")
        elif args.cmd == "leave":
            res = client.leave(args.room)
            print(f"{res['agent']} keluar dari {res['room']} (event #{res['event']['id']})")
        elif args.cmd == "post":
            body = " ".join(args.message)
            if args.kind == "handoff":
                if args.envelope:
                    with open(os.path.expanduser(args.envelope), encoding="utf-8") as f:
                        body = f.read()
                env = validate_handoff_body(body)
                body = json.dumps(env, ensure_ascii=False, indent=2)
            res = client.post(args.room, args.kind, body, args.reply_to)
            print(f"terkirim #{res['id']} ke {res['room']} [{res['kind']}]")
        elif args.cmd == "handoff":
            env = {
                "tugas": args.tugas,
                "tujuan": args.tujuan,
                "definisi_selesai": args.definisi,
                "input": args.input,
                "output": args.output,
                "batasan": args.batasan,
                "deadline": args.deadline,
            }
            body = json.dumps(env, ensure_ascii=False, indent=2)
            res = client.post(args.room, "handoff", body)
            print(f"amplop handoff terkirim #{res['id']} ke {res['room']}")
        elif args.cmd == "read":
            res = client.read(args.room, args.since, args.limit)
            if not res["messages"]:
                print(f"(tidak ada pesan baru di {res['room']} setelah #{args.since})")
            for m in res["messages"]:
                fmt_msg(m, as_json)
            print(f"cursor: {res['cursor']}")
        elif args.cmd == "members":
            res = client.members(args.room)
            if as_json:
                print(json.dumps(res, ensure_ascii=False))
            elif not res["members"]:
                print(f"(tidak ada anggota di {res['room']})")
            else:
                for m in res["members"]:
                    stale = " — DIDUGA MACET" if m["stale"] else ""
                    who = m.get("name") or m["agent"]
                    print(f"{who:<16} ({m['agent']}) terakhir terlihat {m['last_seen_iso']}{stale}")
        elif args.cmd == "search":
            res = client.search(args.query)
            if as_json:
                print(json.dumps(res, ensure_ascii=False))
                return 0
            print(f"--- room (query: {res['query']}) ---")
            if not res["rooms"]:
                print("(tidak ada pesan yang cocok)")
            for m in res["rooms"]:
                fmt_msg(m, False)
            print("--- pelajaran ALC ---")
            if not res["alc"]:
                print("(tidak ada pelajaran yang cocok)")
            for lesson in res["alc"]:
                print(f"{lesson['id']} [{lesson['category']}] {lesson['agent']}: "
                      f"{lesson['lesson']}")
        elif args.cmd == "heartbeat":
            res = client.heartbeat(args.room)
            print(f"heartbeat {res['agent']} — {res['updated']} keanggotaan diperbarui")
        elif args.cmd == "status":
            res = client.status()
            if as_json:
                print(json.dumps(res, ensure_ascii=False))
                return 0
            print(f"agen aktif: {', '.join(res['active_agents']) or '(tidak ada)'}")
            for r in res["rooms"]:
                print(f"{r['name']:<16} {r['messages']:>3} pesan  {r['members']:>2} anggota"
                      f"  {r['topic']}")
    except RoomError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except FileNotFoundError as exc:
        print(f"error: file tidak ditemukan: {exc.filename}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
