# PROJECT STATUS — Vorab-Anamnese (intake-app)

> Living document — updated at the end of every working session.
> Last updated: **2026-05-30** (Phase 2 COMPLETE — appointment booking + DSGVO compliance polish shipped)

---

## What this project is

A local-first, DSGVO-compliant suite for German medical practices. Two
independent FastAPI apps share one folder, one venv, and one ChromaDB store:

### App 1 — intake-app (port 8001) — `app.py`
**Pre-appointment voice anamnesis** for the waiting-room tablet. Patients fill
out a structured intake interview on a tablet (voice + text); the doctor
reviews the AI-generated summary on a dashboard before calling the patient
in. Optional dictation panel turns post-consultation voice notes into
SOAP/Freitext summaries. tomedo GDT export + email summaries shipped.

Surfaces:
- **Patient view** (`/`) — tablet, 4-screen flow (Staff → Handover → Consent → Chat)
- **Doctor dashboard** (`/dashboard`) — PIN-gated, session list + detail + Diktat

### App 2 — chatbot (port 8002) — `chatbot.py`
**Website visitor chatbot** for the practice's public website. Answers
visitor questions about opening hours, address, FAQs etc., grounded in the
practice's own website content via RAG. Independent app; deploys separately.

Surface:
- **Chat page** (`/`) — single-page chat UI, embeddable later as iframe widget

---

## Stack (as of 2026-05-28)

| Layer | Choice |
|---|---|
| Web framework | FastAPI + Uvicorn |
| LLM | Ollama (`qwen2.5:7b` default; user may upgrade) |
| STT | faster-whisper (local) |
| TTS — priority chain | **(1) Coqui XTTS-v2** (opt-in) → **(2) Piper Thorsten Emotional** (default, local) → **(3) macOS `say`** → (4) Edge TTS (cloud, disabled) |
| Database | SQLite (`sessions.db`) |
| Frontend | Vanilla HTML/CSS/JS — **Figtree sans + teal/cream noa.ai-style design** |
| TLS (LAN deployment) | mkcert local CA |
| PMS integration | **GDT 2.10 file export** to tomedo (or any GDT-compatible PMS) |

---

## Working features (what's shipped)

### Core voice intake
- ✅ 4-screen patient flow with auto-reset timer
- ✅ Voice input via MediaRecorder → Whisper STT (or browser SpeechRecognition fallback)
- ✅ Server-side TTS (Piper, with Coqui XTTS-v2 as optional upgrade)
- ✅ Configurable questions via `questions.json` (branching, red flags)
- ✅ Per-session SQLite persistence + audit log

### Doctor dashboard
- ✅ PIN auth, session list with status badges + flag highlighting
- ✅ Tabbed detail view: Strukturierte Anamnese / Gesprächsverlauf / Diktat / Protokoll
- ✅ Diktat panel: voice → Whisper → AI-generated SOAP or Freitext
- ✅ "Stimme testen" button (header) — preview current TTS engine
- ✅ Live refresh every 4 seconds

### tomedo / PMS integration (GDT 2.10)
- ✅ `gdt_writer.py` module — writes GDT 2.10 records, ISO-8859-15 encoding, emoji→text fallback
- ✅ `POST /session/{id}/export-gdt` — anamnesis → GDT file → optional auto-delete session
- ✅ `POST /dictate/export-gdt` — SOAP/Freitext dictation → GDT file
- ✅ Dashboard buttons "An tomedo senden (GDT)" on both flows
- ✅ Config-gated via `gdt.enabled`; fully tested end-to-end

### Deployment (LAN-ready)
- ✅ `scripts/setup-https.sh` — mkcert cert generation
- ✅ `scripts/start-lan.sh` — HTTPS on `0.0.0.0:8001` + URL printout
- ✅ Tablet works via `https://MacBook-Air-2.local:8001/` (mDNS, IP-change-resilient)
- ✅ iPad/Android CA-trust instructions in README

---

## Roadmap

### Phase 1 — STRATO-equivalent features (COMPLETE ✅)
- ✅ **Email summaries** — end-to-end working; mailbox.org SMTP via `praxis_mail.py`, `/session/{id}/email` endpoint, "Per E-Mail senden" dashboard button, `email_enabled` flag in `/config`, smoke-tested 2026-05-28 with real credentials. `certifi` used for TLS CA verification.
- ✅ **Website RAG** — REFACTORED 2026-05-29 into a standalone chatbot app (`chatbot.py` on port 8002). Originally embedded in intake-app's chat flow; moved out so it can deploy independently on the practice's public website. Same `praxis_rag.py` module (crawl + chunk + embed + retrieve), schema.org JSON-LD extraction, ChromaDB at `rag_db/`, `bge-m3` embedding model (NOT `nomic-embed-text` — that one fails for German). New endpoints: `POST /chat`, `POST /reindex`, `GET /status`. UI in `chatbot_static/index.html` (noa.ai design). Intake-app's chat is back to pure anamnesis — no RAG hooks.

### Phase 2 — Practice workflow integration (COMPLETE ✅)
- ✅ **Appointment booking (Phase 2a)** — end-to-end working. Conversational flow in chatbot collects 5 fields (reason, day, time, urgency, name+contact). Bot emits `[BOOKING_CONFIRMED]` flag → backend makes 2nd LLM call with `format="json"` for reliable structured extraction → writes GDT (Satzart 6310, test_name "TERMINWUNSCH") via existing `gdt_writer.py` to `/Users/Shared/tomedo-gdt/`. tomedo picks it up as chart entry. Smoke-tested 2026-05-29 with real conversation. Tradeoff: `qwen2.5:7b` occasionally emits the flag prematurely; gracefully recovers via "Hinweis: …" softening message. Production: consider qwen2.5:14b or 32b.
- ✅ **DSGVO compliance polish (Phase 2b)** — full Art. 13 / §5 TMG visibility shipped. New `dsgvo` config block (legal entity, address, DPO, retention, external URLs). New `legal_pages.py` module rendering `/datenschutz` (Art. 13) and `/impressum` (§5 TMG) from config with the same noa.ai design language. Consent screen links to /datenschutz. Footers with Impressum/Datenschutz links on both patient view + dashboard. New `POST /dsgvo/request` endpoint forwards data-subject requests (Auskunft/Löschung/etc.) via existing SMTP to configured DPO email + writes audit-log entry. Chatbot greeting updated to mention local processing + 30-min retention; chatbot footer links to practice's external Datenschutz/Impressum URLs.

### Phase 3 — Voice channel (separate project, scoped 2-4 weeks)
- ⏳ Phone integration: Sipgate SIP trunk → Asterisk → Pipecat bridge → reuse intake-app LLM backend

---

## Open decisions / TODOs

- [ ] User to run `sudo mkcert -install` once so Mac browsers stop showing TLS warnings on `https://localhost:8001`
- [ ] User to install Apple Premium German voice (e.g. Markus Premium) for macOS `say` quality bump (optional — Piper is primary now)
- [ ] When tomedo replies with GDT folder/version details, may need to tweak `gdt.sender_id` / `gdt.receiver_id` / `gdt.patient_in_filename` in `config.json`
- [ ] Real SMTP credentials need to land in `.env` before email feature can be smoke-tested

---

## File map (key files only)

```
intake-app/
├── app.py                       FastAPI app, all endpoints
├── config.json                  Public settings (practice name, model, TTS, GDT, SMTP)
├── .env                         Secrets (gitignored) — SMTP_PASSWORD lives here
├── gdt_writer.py                GDT 2.10 file writer (module)
├── praxis_mail.py               SMTP email sender (Step 3, in progress)
├── questions.json               Editable question tree for patient interview
├── requirements.txt
├── README.md                    Setup guide (incl. tomedo GDT, mkcert TLS, TTS options)
├── PROJECT_STATUS.md            ← this file
├── certs/                       mkcert TLS materials (gitignored except .gitignore)
│   ├── cert.pem, key.pem
│   └── rootCA.pem               Copy this to tablets for trust install
├── scripts/
│   ├── setup-https.sh
│   └── start-lan.sh
├── static/
│   ├── patient.html             Tablet UI (noa.ai-style)
│   └── dashboard.html           Doctor UI
├── sessions.db                  SQLite (gitignored, contains patient data)
└── tts_models/
    └── de_DE-thorsten_emotional-medium.{onnx,onnx.json}
```

---

## Session log (most recent first)

### 2026-05-30
- **Phase 2b — DSGVO compliance polish shipped**. New `dsgvo` config block (legal entity name, address, DPO contact, retention periods, supervisory authority, external Datenschutz/Impressum URLs). New `legal_pages.py` module renders `/datenschutz` (Art. 13 DSGVO) and `/impressum` (§5 TMG) pages dynamically from config — same noa.ai design as the rest. Consent screen on patient view now links to `/datenschutz` (real Art. 13 page) instead of inline bullets. Both intake-app pages (patient + dashboard) get a thin footer with Impressum + Datenschutz links. New `POST /dsgvo/request` endpoint accepts data-subject requests (auskunft/loeschung/berichtigung/einschraenkung/widerspruch/uebertragbarkeit), forwards via existing SMTP infrastructure to `dsgvo.data_subject_request_email`, writes audit-log entry. Chatbot greeting updated with DSGVO-friendly disclosure (KI-gestützt, lokal verarbeitet, 30-min retention); chatbot footer links to practice's own external Datenschutz + Impressum URLs (since the chatbot deploys publicly, links to the website's existing legal pages — no duplication).

### 2026-05-29
- **Phase 2a — Appointment booking (TERMINWUNSCH) shipped end-to-end**: chatbot collects 5 fields conversationally, emits `[BOOKING_CONFIRMED]` flag, backend makes second LLM call with `format="json"` to extract structured payload (2-step agent pattern), writes GDT to `/Users/Shared/tomedo-gdt/` with `test_name="TERMINWUNSCH"`. Reuses existing `gdt_writer.py`. New `_extract_booking_via_llm()` helper. Inline JSON marker pattern was tried first but `qwen2.5:7b` couldn't produce reliable JSON inline — the 2-step extraction is dramatically more reliable.
- **Chatbot now live on the practice website** at https://tttt-nine-rho.vercel.app: built `ChatWidget.tsx` (Vite/React, framer-motion, lucide-react, matches site palette — clinic-teal `#028090`). Floating pill button bottom-left → opens docked modal with iframe to the chatbot. Backend exposed via Cloudflare Tunnel from this Mac (`https://fabrics-appraisal-homes-travel.trycloudflare.com`). Git identity fixed (now uses `androm433@gmail.com` globally) for Vercel deploy.
- **RAG refactored out of intake-app into standalone chatbot app** (`chatbot.py` on port 8002). User's reasoning: the RAG bot belongs on the practice's public website, not in the patient intake flow — different audiences, different deployment targets.
- New `chatbot.py` FastAPI app reusing `praxis_rag.py` (now exclusively a chatbot dependency).
- New `chatbot_static/index.html` chat UI (Figtree sans, teal pills, noa.ai-style).
- Stripped from intake-app `app.py`: praxis_rag import, `_rag_cfg`, `_require_rag_enabled_with_url`, `_get_rag_context`, `/rag/reindex`, `/rag/status` endpoints, RAG injection in `/session/chat`, `rag_enabled` from `/config`.
- New launcher `scripts/start-chatbot.sh` (same TLS cert from `certs/`, port 8002).
- New `chatbot.*` config block in `config.json` (title, greeting, fallback, max_history_turns).
- Shared resources stay shared: `venv/`, `praxis_rag.py`, `rag_db/`, `certs/`, `config.json`.

### 2026-05-28
- **Email summaries (Phase 1) — FULLY SHIPPED, end-to-end tested with real mailbox.org credentials.**
  - Built `praxis_mail.py` (SMTP_SSL + plain + HTML email, `certifi` for TLS CA bundle to avoid macOS Python's "CERTIFICATE_VERIFY_FAILED").
  - Added `POST /session/{id}/email` endpoint with `run_in_executor` to keep async loop free during blocking SMTP.
  - Wired `python-dotenv` for `.env`-based secrets (always pass explicit path to `load_dotenv()` in heredocs).
  - Dashboard "Per E-Mail senden" button rendered conditionally on `email_enabled` from `/config`.
- **Website RAG (Phase 1, second half) — FULLY SHIPPED, end-to-end tested against https://tttt-nine-rho.vercel.app.**
  - Built `praxis_rag.py`: crawl (httpx + BeautifulSoup) + chunk + embed via Ollama + ChromaDB persistent store.
  - **Critical discovery**: target site was a Vite/React SPA shipping an empty body. But its `index.html` had rich schema.org JSON-LD (`MedicalClinic` + `FAQPage`) — we extract those BEFORE stripping `<script>` tags. Path 1 (JSON-LD extraction) chosen over Path 2 (full SSR refactor).
  - JSON-LD formatters convert structured data to **conversational German prose** — telegraphic `label: value` style had poor retrieval ranking; natural sentences ("Die Praxis ist Montag von 08:00 bis 18:00 Uhr geöffnet") rank correctly.
  - **Critical discovery 2**: `nomic-embed-text` is English-trained and fails on German queries (right-vs-wrong gap of only 0.034 cosine). Switched to **`bge-m3`** (multilingual, ~1.2 GB) — gap widened to 0.096+, every test query now retrieves the right chunk at #1.
  - `/rag/reindex` + `/rag/status` endpoints. `_get_rag_context()` injected into chat system prompt — best-effort, never blocks the chat. `rag_enabled` exposed via `/config`.
- Created `PROJECT_STATUS.md` + project memory entry for cross-session continuity.
- **Phase 1 COMPLETE.** Next: Phase 2 (Calendar booking + DSGVO wizard) or Phase 3 (Phone integration).

### 2026-05-27
- **Voice quality**: flipped TTS priority chain to Piper-first, added opt-in Coqui XTTS-v2 backend with config flags, added "Stimme testen" button to dashboard header.
- **Deployment**: closed Gap 1 (server on `0.0.0.0`) and Gap 2 (mkcert TLS), wrote `scripts/setup-https.sh` + `scripts/start-lan.sh`, README sections for iPad/Android cert trust + kiosk mode.

### 2026-05-27 (earlier)
- **tomedo GDT integration** completed end-to-end: `gdt_writer.py` module, two export endpoints (session + dictate), dashboard buttons in patient header + Diktat panel, README section, smoke-tested with real ISO-8859-15 GDT files written to `/Users/Shared/tomedo-gdt/`.

### 2026-05-27 (earlier still)
- **Redesigned both UIs** to noa.ai style after user rejected Editorial Calm direction: Figtree sans, teal `#0A9E8D` / dark teal `#0B4B3F` / cream `#F4F1ED`, pill buttons (999px), 32px rounded cards. Both patient + dashboard reskinned and visually verified.
