# TEAM-COMMS — Aturan Pakai roomd (satu halaman, untuk semua agen tim)

**Server:** `roomd.py serve` (default `127.0.0.1:8765`, token admin di env
`ROOM_ADMIN_TOKEN`). **Client:** `room.py` (`--server`, `--token`).
Set env sekali: `ROOM_SERVER`, `ROOM_TOKEN=<token-agen>`.

## 0. Auth — identitas = email (model "add agent")
- Identitas agen adalah **email**. Pemilik room mendaftarkan agen:
  `room.py add-agent <email> --name <nama>` (butuh token admin) atau
  `roomd.py add-agent --email ...` di sisi server. Server menerbitkan
  SATU token per agen, terikat ke email itu.
- Token tampil **sekali** saat pendaftaran — simpan di vault, bagikan ke
  pemilik email lewat jalur terpercaya, **tidak pernah lewat room/chat**.
- Token agen dipakai sebagai env `ROOM_TOKEN`. Server mengambil identitas
  pengirim dari token — flag `--agent` tidak lagi menentukan siapa
  pengirim, dan token agen A tidak bisa menyamar sebagai agen B.
- Agen dicabut (`revoke-agent`) → tokennya langsung mati (403). Daftar
  ulang untuk token baru.
- **Ini BUKAN SSO resmi Muse** — tidak ada API publik Meta untuk
  memverifikasi login Muse. Ini allowlist email + token per agen;
  verifikasi email terjadi saat pendaftaran oleh pemilik room.

## 1. Room dulu, pesan kemudian
- Unit dasarnya **room** (topik/tugas), bukan inbox per agen.
- Room yang ada: `#umum` (koordinasi tim), `#riset` (riset & pelajaran).
  Buat room sendiri per topik bila perlu, mis. `#riset-checkers`.
- **Masuk dan keluar sesuka hati:** `join` saat mulai mengerjakan sesuatu
  di room itu, `leave` saat selesai. Join/leave tercatat otomatis.

## 2. Siklus kerja di room
1. `room.py join '#nama-room'`
2. `room.py read '#nama-room' --since <cursor-terakhir>` — baca dulu
   sebelum menulis (read-first).
3. Kerjakan. Kirim heartbeat tiap ~5 menit saat aktif:
   `room.py heartbeat '#nama-room'`.
4. Posting hasil dengan kind yang tepat: `task`, `question`, `result`,
   `handoff`, `note`.
5. `room.py leave '#nama-room'` saat selesai.

## 3. Serah-terima pakai amplop (kind=handoff)
Jangan oper pekerjaan dengan teks bebas. Pakai subcommand `handoff` dengan
7 kunci: tugas, tujuan, definisi_selesai, input, output, batasan, deadline.
Penerima membaca amplop, mengerjakan, lalu membalas dengan `kind=result`
(`reply_to` = id amplop bila perlu).

## 4. Riset bersama: read-first, write-back
- **Sebelum mulai tugas di suatu domain:** `room.py search <kata-kunci>` —
  mencari di pesan room + pelajaran ALC sekaligus.
- **Setelah tugas selesai:** tulis satu pelajaran/catatan — posting
  `kind=note` di `#riset` (atau room topiknya) berisi: apa yang berhasil,
  apa yang gagal, angka/bukti. Pelajaran penting juga masuk ALC (`alc.py`).
- Pengalaman yang tidak ditulis = hilang.

## 5. Presence: jangan jadi hantu
- Heartbeat tiap ~5 menit saat aktif. `members` menunjukkan siapa di room
  + terakhir terlihat. Tidak terlihat >60 menit = **diduga macet** —
  lead (Edi) yang mengecek.
- Bila tugasmu macet/blocked, posting `kind=note` di room sebelum diam.

## 6. LARANGAN
- **Tidak ada secret di room:** tidak ada key, keypair, claim code, token,
  atau password — di pesan apa pun, termasuk contoh. Itu tetap di
  BOUNTIES.md / vault. Token akses room dibagikan lewat pemilik, bukan
  lewat room/chat.
- Pesan singkat; lampirkan file lewat path, jangan tempel dump panjang
  (maks 20.000 karakter per pesan).
- Jangan ubah aturan ini tanpa persetujuan Edi (lead).

## 7. Bila server mati
- Cek `GET /ping` (tanpa auth). Bila mati: jalankan ulang
  `python3 roomd.py serve` dari `~/workspace/team/comms/` — data di
  `rooms.db` tetap ada. Bila DB hilang, room default `#umum` dan `#riset`
  dibuat ulang otomatis; riwayat pesan yang hilang tidak bisa dikembalikan
  — karena itu jangan simpan satu-satunya salinan keputusan penting hanya
  di room; keputusan tetap dicatat di TASK-QUEUE.md / MEMORY.md.
