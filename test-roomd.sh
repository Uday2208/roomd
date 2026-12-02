#!/usr/bin/env bash
# test-roomd.sh — uji v1 roomd (server + CLI + auth berbasis email).
# Menjalankan server uji di 127.0.0.1:8767 dengan DB sementara di /tmp.
# Tidak menyentuh rooms.db produksi dan tidak push ke mana pun.
# Keluar 0 bila semua uji lolos, 1 bila ada yang gagal.
set -u
cd "$(dirname "$0")"

TMP=$(mktemp -d /tmp/roomd-test.XXXXXX)
PORT=8767
ADMIN_TOKEN="admin-token-uji-123"
SERVER="http://127.0.0.1:$PORT"
PASS=0
FAIL=0

log()  { echo "[tes] $*"; }
pass() { PASS=$((PASS + 1)); echo "PASS: $*"; }
fail() { FAIL=$((FAIL + 1)); echo "FAIL: $*"; }

# run_ok <deskripsi> <perintah...>: lolos bila exit 0
run_ok() {
    local desc="$1"; shift
    if "$@" >"$TMP/out.txt" 2>"$TMP/err.txt"; then
        pass "$desc"
    else
        fail "$desc"
        sed 's/^/  /' "$TMP/out.txt" "$TMP/err.txt" | head -20
    fi
}

# run_fail <deskripsi> <perintah...>: lolos bila exit != 0
run_fail() {
    local desc="$1"; shift
    if "$@" >"$TMP/out.txt" 2>"$TMP/err.txt"; then
        fail "$desc (seharusnya gagal, tapi berhasil)"
        sed 's/^/  /' "$TMP/out.txt" | head -10
    else
        pass "$desc"
    fi
}

# expect_out <deskripsi> <pola-grep> <perintah...>: lolos bila exit 0 dan pola ada
expect_out() {
    local desc="$1" pat="$2"; shift 2
    if "$@" >"$TMP/out.txt" 2>"$TMP/err.txt" && grep -q "$pat" "$TMP/out.txt"; then
        pass "$desc"
    else
        fail "$desc"
        sed 's/^/  /' "$TMP/out.txt" "$TMP/err.txt" | head -20
    fi
}

# expect_err <deskripsi> <pola-grep> <perintah...>: lolos bila gagal dan pola ada di stderr
expect_err() {
    local desc="$1" pat="$2"; shift 2
    if "$@" >"$TMP/out.txt" 2>"$TMP/err.txt"; then
        fail "$desc (seharusnya gagal, tapi berhasil)"
    elif grep -q "$pat" "$TMP/err.txt"; then
        pass "$desc"
    else
        fail "$desc (pesan error tidak cocok)"
        sed 's/^/  /' "$TMP/out.txt" "$TMP/err.txt" | head -20
    fi
}

cleanup() {
    kill "$SRV_PID" 2>/dev/null
    rm -rf "$TMP"
}
trap cleanup EXIT

# ---------------------------------------------------------------- start server
log "menyalakan server uji di $SERVER (db sementara $TMP/rooms.db)"
ROOM_ADMIN_TOKEN="$ADMIN_TOKEN" ROOM_STALE_MINUTES=0.05 \
    python3 roomd.py serve --host 127.0.0.1 --port "$PORT" --db "$TMP/rooms.db" \
    >"$TMP/server.log" 2>&1 &
SRV_PID=$!
for _ in $(seq 1 20); do
    curl -fsS -m 2 "$SERVER/ping" >/dev/null 2>&1 && break
    sleep 0.25
done
run_ok "server hidup (/ping)" curl -fsS -m 2 "$SERVER/ping"

# ---------------------------------------------------------------- auth: daftar agen
log "== auth: pendaftaran agen =="
run_ok "add-agent bima (admin token benar)" \
    env ROOM_ADMIN_TOKEN="$ADMIN_TOKEN" ROOM_SERVER="$SERVER" \
    python3 room.py add-agent bima@edilaher.local --name bima
BIMA_TOK=$(grep '^TOKEN=' "$TMP/out.txt" | cut -d= -f2-)
[ -n "$BIMA_TOK" ] && pass "token bima diterbitkan" || fail "token bima diterbitkan"
for a in "sari@edilaher.local sari" "dedi@edilaher.local dedi"; do
    set -- $a
    env ROOM_ADMIN_TOKEN="$ADMIN_TOKEN" ROOM_SERVER="$SERVER" \
        python3 room.py add-agent "$1" --name "$2" >"$TMP/out.txt" 2>/dev/null
    tok=$(grep '^TOKEN=' "$TMP/out.txt" | cut -d= -f2-)
    [ -n "$tok" ] && pass "token $2 diterbitkan" || fail "token $2 diterbitkan"
    case "$2" in
        sari) SARI_TOK="$tok" ;;
        dedi) DEDI_TOK="$tok" ;;
    esac
done
run_fail "add-agent duplikat ditolak (409)" \
    env ROOM_ADMIN_TOKEN="$ADMIN_TOKEN" ROOM_SERVER="$SERVER" \
    python3 room.py add-agent bima@edilaher.local --name bima
run_fail "add-agent email tidak valid ditolak (400)" \
    env ROOM_ADMIN_TOKEN="$ADMIN_TOKEN" ROOM_SERVER="$SERVER" \
    python3 room.py add-agent bukan-email --name x
expect_err "add-agent token admin salah ditolak (401)" "401" \
    env ROOM_ADMIN_TOKEN="admin-salah" ROOM_SERVER="$SERVER" \
    python3 room.py add-agent x@edilaher.local --name x
expect_out "list-agents menampilkan 3 agen" "dedi@edilaher.local" \
    env ROOM_ADMIN_TOKEN="$ADMIN_TOKEN" ROOM_SERVER="$SERVER" \
    python3 room.py list-agents

# ---------------------------------------------------------------- room dasar
log "== room: dua agen join/post/read/leave =="
expect_out "rooms menampilkan #umum dan #riset" "#riset" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py rooms
run_ok "bima create #tes" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" \
    python3 room.py create '#tes' --topic "Room uji v1"
run_fail "create room duplikat ditolak (409)" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" \
    python3 room.py create '#tes'
run_ok "bima join #tes" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py join '#tes'
run_ok "sari join #tes" \
    env ROOM_TOKEN="$SARI_TOK" ROOM_SERVER="$SERVER" python3 room.py join '#tes'
run_ok "bima post task" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" \
    python3 room.py post '#tes' "Tolong bangun ulang checkers v3, Elo target 1200" --kind task
run_ok "sari post result" \
    env ROOM_TOKEN="$SARI_TOK" ROOM_SERVER="$SERVER" \
    python3 room.py post '#tes' "v3 selesai, Elo 1210 dari 2 trial" --kind result
expect_out "read --since 0 menampilkan join + kedua pesan" "v3 selesai, Elo 1210" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py read '#tes' --since 0
expect_out "read --since 4 kosong (cursor bekerja)" "tidak ada pesan baru" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py read '#tes' --since 4
run_ok "sari leave #tes" \
    env ROOM_TOKEN="$SARI_TOK" ROOM_SERVER="$SERVER" python3 room.py leave '#tes'
expect_out "read --since 4 menampilkan event leave" "keluar" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py read '#tes' --since 4
run_fail "read room tidak ada ditolak (404)" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py read '#tidak-ada' --since 0

# ---------------------------------------------------------------- search + handoff
log "== search & handoff =="
expect_out "search checkers menemukan pesan room" "Elo target 1200" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py search checkers
expect_out "search thinking_revised menemukan ALC-L001" "ALC-L001" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py search thinking_revised
run_ok "handoff envelope lengkap terkirim" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" \
    python3 room.py handoff '#tes' --tugas "Submit checkers v3" \
        --tujuan "Tempat berbayar pertama dari checkers" \
        --definisi "Elo >= 1200 (2 trial, 1 CPU), check lolos" \
        --input "~/workspace/makefun/tiny-checkers-01-run-20261201/main.py" \
        --output "~/workspace/makefun/BOUNTIES.md" \
        --batasan "Jangan submit bila Elo < 1200" --deadline "2026-12-07"
expect_out "read menampilkan amplop handoff" "definisi_selesai" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py read '#tes' --since 5
run_fail "handoff tidak lengkap ditolak" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" \
    python3 room.py post '#tes' '{"tugas":"x"}' --kind handoff

# ---------------------------------------------------------------- presence / stale
log "== presence: heartbeat & stale (ambang tes 3 detik) =="
run_ok "dedi join #tes" \
    env ROOM_TOKEN="$DEDI_TOK" ROOM_SERVER="$SERVER" python3 room.py join '#tes'
expect_out "members menampilkan dedi segar" "dedi" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py members '#tes'
sleep 5
run_ok "bima heartbeat" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py heartbeat '#tes'
expect_out "members: dedi DIDUGA MACET, bima segar" "dedi.*DIDUGA MACET" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py members '#tes'
expect_out "status menampilkan agen aktif" "agen aktif" \
    env ROOM_TOKEN="$BIMA_TOK" ROOM_SERVER="$SERVER" python3 room.py status

# ---------------------------------------------------------------- auth: penolakan
log "== auth: penolakan token & anti-penyamaran =="
expect_err "token salah ditolak (401)" "401" \
    env ROOM_TOKEN="token-salah" ROOM_SERVER="$SERVER" python3 room.py rooms
FAKE_TOK=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
expect_err "token format-valid tapi tidak terdaftar ditolak (401)" "401" \
    env ROOM_TOKEN="$FAKE_TOK" ROOM_SERVER="$SERVER" python3 room.py rooms
# anti-penyamaran: kirim body agent=sari dengan token bima -> pengirim tetap bima
curl -fsS -m 5 -H "Authorization: Bearer $BIMA_TOK" -H 'Content-Type: application/json' \
    -d '{"agent":"sari@edilaher.local","kind":"note","body":"uji penyamaran"}' \
    "$SERVER/rooms/%23tes/messages" >"$TMP/out.txt" 2>"$TMP/err.txt"
if grep -q '"sender": "bima@edilaher.local"' "$TMP/out.txt" \
   && ! grep -q '"sender": "sari@edilaher.local"' "$TMP/out.txt"; then
    pass "anti-penyamaran: token bima tidak bisa posting sebagai sari"
else
    fail "anti-penyamaran: token bima tidak bisa posting sebagai sari"
    cat "$TMP/out.txt"
fi
# cabut sari -> 403, daftar ulang -> token baru jalan
run_ok "revoke-agent sari" \
    env ROOM_ADMIN_TOKEN="$ADMIN_TOKEN" ROOM_SERVER="$SERVER" \
    python3 room.py revoke-agent sari@edilaher.local
expect_err "token agen dicabut ditolak (403)" "403" \
    env ROOM_TOKEN="$SARI_TOK" ROOM_SERVER="$SERVER" python3 room.py rooms
env ROOM_ADMIN_TOKEN="$ADMIN_TOKEN" ROOM_SERVER="$SERVER" \
    python3 room.py add-agent sari@edilaher.local --name sari >"$TMP/out.txt" 2>/dev/null
SARI_TOK2=$(grep '^TOKEN=' "$TMP/out.txt" | cut -d= -f2-)
[ -n "$SARI_TOK2" ] && [ "$SARI_TOK2" != "$SARI_TOK" ] \
    && pass "daftar ulang sari menerbitkan token baru" \
    || fail "daftar ulang sari menerbitkan token baru"
run_ok "token baru sari bisa dipakai" \
    env ROOM_TOKEN="$SARI_TOK2" ROOM_SERVER="$SERVER" python3 room.py rooms

# ---------------------------------------------------------------- server-side add-agent + kebocoran token
log "== add-agent sisi server + log tidak bocor =="
python3 roomd.py add-agent --email lala@edilaher.local --name lala --db "$TMP/rooms.db" \
    >"$TMP/add-lala.txt" 2>/dev/null
LALA_TOK=$(grep '^TOKEN=' "$TMP/add-lala.txt" | cut -d= -f2-)
[ -n "$LALA_TOK" ] && pass "roomd.py add-agent menerbitkan token" \
    || fail "roomd.py add-agent menerbitkan token"
run_ok "lala (server-side) bisa join + post" \
    env ROOM_TOKEN="$LALA_TOK" ROOM_SERVER="$SERVER" \
    python3 room.py post '#tes' "Lala ikut" --kind note
if grep -qF "$BIMA_TOK" "$TMP/server.log" || grep -qF "$ADMIN_TOKEN" "$TMP/server.log" \
   || grep -qF "$SARI_TOK" "$TMP/server.log" || grep -qF "$LALA_TOK" "$TMP/server.log"; then
    fail "log server tidak mengandung token asli"
else
    pass "log server tidak mengandung token asli"
fi

# ---------------------------------------------------------------- /lihat + /lihat.json (poll tanpa reload)
log "== /lihat: halaman + poll JSON =="
expect_out "/lihat menampilkan room #tes" "Lala ikut" \
    curl -fsS "$SERVER/lihat?room=%23tes"
expect_out "/lihat memakai poll JSON" "lihat.json" \
    curl -fsS "$SERVER/lihat?room=%23tes"
if curl -fsS "$SERVER/lihat?room=%23tes" | grep -q "location.reload"; then
    fail "/lihat tidak lagi reload penuh"
else
    pass "/lihat tidak lagi reload penuh"
fi
expect_out "/lihat.json menampilkan pesan baru #tes" "Lala ikut" \
    curl -fsS "$SERVER/lihat.json?room=%23tes&since=0"
expect_out "/lihat.json since besar mengembalikan daftar kosong" '"messages": \[\]' \
    curl -fsS "$SERVER/lihat.json?room=%23tes&since=999999"
run_fail "/lihat.json room tidak ada ditolak (404)" \
    curl -fsS "$SERVER/lihat.json?room=%23tidakada&since=0"

# ---------------------------------------------------------------- persistensi SQLite
log "== persistensi =="
python3 - "$TMP/rooms.db" <<'EOF' >"$TMP/db.txt"
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
msgs = c.execute("SELECT id, sender, kind FROM messages ORDER BY id").fetchall()
agents = c.execute("SELECT email, revoked FROM agents ORDER BY email").fetchall()
print("messages:", msgs)
print("agents:", agents)
assert any(m[2] == "handoff" for m in msgs), "tidak ada pesan handoff"
assert len(msgs) >= 9, "pesan kurang dari 9"
assert all(a[1] == 0 for a in agents), "ada agen tercabut di akhir (sari didaftar ulang)"
EOF
if [ $? -eq 0 ]; then pass "SQLite berisi pesan + agen yang benar"; else fail "SQLite berisi pesan + agen yang benar"; cat "$TMP/db.txt"; fi

# ---------------------------------------------------------------- ringkasan
echo
echo "=============================="
echo "Hasil: $PASS lolos, $FAIL gagal"
echo "=============================="
[ "$FAIL" -eq 0 ]
