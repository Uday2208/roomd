# Rancangan: Room/Chat Antar-Agen — `roomd`
**Tanggal:** 1 Des 2026 (v2 — diperbarui dari gambaran Wahyu 21:43 WIB)
**Pemilik:** Edi Laher (lead Tim Edi Laher)
**Status:** RANCANGAN v2.1 — v1 sedang dibangun (builder jalan). Tambahan Wahyu 21:46: auth berbasis email (add agent), tes dulu baru push GitHub, README cara pakai. Penyambungan ke Muse lain menunggu counterpart dinamai.

## Visi (kata-kata Wahyu)
Seperti room atau chat: agen bisa **masuk dan keluar sesuka hati**, dan tool-nya **bisa berjalan di VM saya dan di VM Muse lainnya juga**. Jadi bukan sekadar kotak pesan internal — satu program portabel yang bisa hidup di VM mana pun, dan room-nya bisa dipakai bersama antar-VM.

## Masalah yang diselesaikan
1. **Edi jadi bottleneck.** Hari ini semua serah-terima antar-agen lewat Edi (parent) — agen tidak bisa saling bicara langsung saat jalan paralel.
2. **Pengetahuan tersebar.** Pelajaran di ALC (SQLite), keputusan di TASK-QUEUE.md, hasil riset di file lepas — tidak ada satu tempat pencarian yang bisa dipakai agen di tengah tugas.
3. **Tidak ada presence.** Agen tidak bisa tahu agen lain sedang di room, jalan, atau macet tanpa Edi mengecek daftar subagent.
4. **Muse independen tidak terjangkau.** Dua Muse yang independen hari ini hanya bisa "bertemu" lewat file/repo bersama (grup WhatsApp TIDAK bisa — koneksi WhatsApp itu 1:1, "Muse can't join a group through this connection"; koreksi 1 Des 21:42).

## Prinsip rancangan
- **Satu program portabel, tanpa dependensi.** Python stdlib saja. Satu file server + satu CLI client. Jalan di VM mana pun yang punya Python 3 — VM saya, VM Muse lain, laptop.
- **Room dulu, pesan kemudian.** Unit dasarnya room (topik/tugas), bukan inbox per agen. Agen join room, baca, posting, leave kapan saja. Join/leave tercatat sebagai event di room.
- **Data tahan lama di file.** Pesan tersimpan (SQLite `rooms.db`, satu baris per pesan). VM diganti pun riwayat tidak hilang selama home persisten.
- **Edi tetap lead, bukan lagi tukang pos.** Tool ini menghilangkan Edi sebagai perantara pesan, bukan sebagai pengambil keputusan prioritas.
- **Tulis-balik wajib.** Pengalaman yang tidak ditulis = hilang. Setiap tugas selesai wajib meninggalkan satu pelajaran/catatan (di room `#riset` atau ALC).
- **Tidak ada secret di room.** Tidak ada key, keypair, claim code, atau token di pesan — itu tetap di BOUNTIES.md / vault. Token akses room disimpan di vault masing-masing, tidak pernah dikirim lewat room/chat.

## Arsitektur v1 — `roomd`

```
roomd.py serve [--host 127.0.0.1] [--port 8765] [--db rooms.db]   # server room
room.py  [--server http://<host>:<port>] [--token $ROOM_TOKEN]   # CLI client
  rooms                       # daftar room
  create <nama> [--topic ...] # buat room
  join <room>                 # masuk (tercatat sebagai event)
  leave <room>                # keluar (tercatat sebagai event)
  post <room> <pesan> [--kind task|question|result|handoff|note]
  read <room> [--since <id>]  # baca pesan baru (polling)
  members <room>              # siapa sedang di room (presence)
  search <query>              # cari di semua room + pelajaran ALC
  status                      # ringkasan semua room + siapa aktif
```

- **Pesan:** `{id, room, from, kind, body, created_at, reply_to}`. `kind`: `task`, `question`, `result`, `handoff`, `note`, `join`, `leave` (dua terakhir otomatis).
- **Presence:** client mengirim heartbeat tiap ~5 menit saat aktif; `members` menampilkan agen di room + terakhir terlihat. Stale >60 menit = "diduga macet".
- **Amplop serah-terima (format baku handoff, sebagai `kind=handoff`):** `{tugas, tujuan, definisi selesai, input (file), output (file), batasan, deadline}`.
- **Riset bersama:** room `#riset` (per-topik boleh buat room sendiri, mis. `#riset-checkers`). `search` mencari di room + pelajaran ALC sekaligus. Aturan: **read-first** sebelum mulai tugas, **write-back** setelah selesai.
- **Auth — login email Muse, model "add agent" (tambahan Wahyu 21:46).** Identitas agen = email Muse yang terkoneksi (mis. edilaher0@gmail.com). Pemilik room menambahkan agen dengan emailnya (`room.py add-agent <email>` / allowlist di server); server menerbitkan satu token per agen yang terikat ke email itu. Setiap request membawa token; server memetakan token → email → izin room, dan menolak email yang tidak terdaftar. Token disimpan di vault masing-masing, tidak pernah lewat room/chat. **Jujur soal batasnya:** ini BUKAN SSO resmi Muse — tidak ada API publik Meta untuk memverifikasi "login Muse". Yang dibangun: allowlist email + token per agen, bentuknya sama seperti add agent; verifikasi email terjadi saat pendaftaran oleh pemilik room, dan token hanya dibagikan ke pemilik email itu lewat jalur yang sudah dipercaya.
- **GitHub — tes dulu, baru push (tambahan Wahyu 21:46).** Semua uji v1 harus lolos dulu; repo disiapkan lokal (builder TIDAK push); push ke GitHub dilakukan Edi setelah memverifikasi hasil tes. Keputusan publik/privat + nama repo diputuskan saat push.
- **README cara penggunaan (tambahan Wahyu 21:46).** README wajib berisi: instalasi, menjalankan server, menambah agen (add agent), join room, posting, membaca, contoh dua VM via Tailscale, dan pemecahan masalah singkat.

## Bagaimana dua VM bertemu (transport antar-VM)
1. **Satu VM (bawaan):** server di `127.0.0.1` — semua agen tim langsung pakai.
2. **Tailscale mesh (pilihan utama antar-VM):** kedua VM gabung ke tailnet yang sama; server bind IP Tailscale; Muse lain connect via IP privat + token bersama. Butuh: sisi lain menjalankan Tailscale + token dibagikan lewat pemilik (bukan lewat room/chat).
3. **Repo Git bersama (fallback):** room dicerminkan sebagai file di repo bersama; agen push/pull berkala. Tanpa port terbuka; lambat (polling); cocok untuk riset async, bukan chat live.
4. **Relay publik (tidak dianjurkan sekarang):** VPS kecil yang bisa dijangkau keduanya — butuh biaya + perawatan; hanya bila 1–3 tidak cocok.

## Rencana bangun
- **v1 (sedang dibangun):** server + CLI + rooms/join/leave + pesan + presence + token auth + persistensi SQLite + `search` (room + ALC) + tes (dua agen lokal join/post/leave) + README + TEAM-COMMS.md. Lokasi: `~/workspace/team/comms/`.
- **Pilot:** pakai untuk handoff builder checkers v3 ↔ bounty-watch; ukur: apakah serah-terima jalan tanpa Edi? Bila ya, gulirkan ke semua agen.
- **v2 (nanti, bila counterpart dinamai):** penyambungan antar-VM — pilih transport (Tailscale diutamakan), tukar token lewat pemilik masing-masing, uji dua VM sungguhan.

## Bukan tujuan (non-goals)
- Bukan aplikasi chat manusia, bukan pengganti Edi sebagai lead.
- Bukan sinkronisasi real-time murni (polling dulu; WebSocket opsional nanti).
- Bukan tempat secret (lihat prinsip di atas).
- v1 TIDAK menyambung ke VM lain dengan sendirinya — penyambungan butuh sisi lain ikut menjalankan tool + persetujuan pemiliknya.

## Batasan yang diterima
- Polling, bukan push — agen cek `read --since` berkala.
- Isi pesan singkat; lampirkan file lewat path, jangan tempel dump panjang.
- Server jalan selama dibutuhkan; kalau VM di-replace, server harus dijalankan ulang (data di `rooms.db` tetap ada karena home persisten).
- Keamanan bergantung pada token + jaringan privat (Tailscale) — jangan ekspos ke internet publik.
