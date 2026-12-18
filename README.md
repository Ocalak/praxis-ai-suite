# Praxis-AI-Suite

> Local-first AI application prototype for medical-practice workflows.
> Two FastAPI applications: a voice intake interface and a website chatbot.
> Ollama, faster-whisper and ChromaDB support local inference and retrieval; optional external services require separate review.

**Project focus:** retrieval-augmented generation, voice interfaces and structured workflow integration.

---

## Why this exists

Modern German practices want the conveniences of AI (voice intake, chatbot,
appointment booking) without sending Gesundheitsdaten to OpenAI, Google, or
similar US providers. This suite shows what a complete local-only stack
looks like — Whisper for speech-to-text, Ollama (qwen2.5:7b) for chat,
bge-m3 for embeddings, Piper or XTTS-v2 for speech-out, ChromaDB for RAG,
GDT 2.10 for tomedo integration, SMTP for email.

The codebase is built around two real surfaces:

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                         │
│   ┌─── intake-app  (port 8001)  ───┐    ┌─── chatbot  (port 8002)  ──┐  │
│   │  Waiting-room tablet            │    │  Public-website chatbot    │  │
│   │  Patient anamnesis interview    │    │  Visitor Q&A grounded in   │  │
│   │  → SOAP/Freitext-Diktat        │    │     the practice website    │  │
│   │  → GDT chart entry to tomedo   │    │  → Termin-Booking → GDT     │  │
│   │  → Email summary               │    │  → Same Ollama / ChromaDB   │  │
│   └────────────────┬───────────────┘    └──────────────┬─────────────┘  │
│                    │                                   │                │
│                    └───────────┬───────────────────────┘                │
│                                ▼                                        │
│                       ┌─────────────────┐                               │
│                       │  Ollama (local) │  qwen2.5:7b chat              │
│                       │  + bge-m3       │  + multilingual embedding     │
│                       │  + faster-      │  + STT (Whisper large-v3)     │
│                       │     whisper     │                               │
│                       │  + Piper TTS    │  + neural German voice        │
│                       └─────────────────┘                               │
└─────────────────────────────────────────────────────────────────────────┘
```

**Two apps, one machine, one venv, one ChromaDB.** Each ships independently
when needed.

---

## What's shipped (feature inventory)

### intake-app (waiting-room tablet)
- ✅ 4-screen patient flow (Staff data → Handover → Consent → Voice chat)
- ✅ Voice input via MediaRecorder → local Whisper STT
- ✅ Configurable question tree (`questions.json`) with red-flag detection
- ✅ Doctor dashboard (PIN-gated) — live session list, transcript, structured
   summary, audit log
- ✅ **Diktat panel**: doctor's voice → Whisper → SOAP/Freitext summary via LLM
- ✅ **tomedo GDT 2.10 export** — anamnesis or dictation lands as a chart
   entry (`Satzart 6310`) in `/Users/Shared/tomedo-gdt/`
- ✅ **Email summary** via SMTP to the practice mailbox (mailbox.org tested)
- ✅ Auto-delete sessions after configured TTL (DSGVO Art. 17)

### chatbot (public-website)
- ✅ Visitor-facing chat UI (Figtree sans, teal/cream — design matches
   [noa.ai](https://noa.ai/))
- ✅ **Website RAG** — crawls the practice website, extracts schema.org
   JSON-LD (MedicalClinic + FAQPage) as conversational German prose, embeds
   with bge-m3, retrieves top-3 chunks per question. Patient questions
   about hours, address, contact, FAQs get grounded answers.
- ✅ **Appointment booking** (`TERMINWUNSCH`) — conversational flow collects
   reason / day / time / urgency / name+contact, emits `[BOOKING_CONFIRMED]`
   flag, backend makes a second LLM call with `format="json"` to extract
   structured payload reliably, writes GDT chart entry for tomedo
- ✅ Short-term session memory for conversational continuity (auto-evict
   after 30 min, configurable)
- ✅ **Embeddable as widget** — see [`docs/embed.md`](#deployment-into-a-practice-website)

### Privacy-related features
- ✅ `/datenschutz` — Art. 13 DSGVO Datenschutzerklärung rendered from
   `dsgvo` config block (no hardcoded legal text)
- ✅ `/impressum` — §5 TMG Impressum, same approach
- ✅ `POST /dsgvo/request` — accepts Auskunft / Löschung / Berichtigung /
   Einschränkung / Widerspruch / Datenübertragbarkeit, forwards via SMTP
   to the configured DPO, writes audit-log entry
- ✅ Audit log (DSGVO Art. 30) of every session view/export/delete
- ✅ Local inference options for chat, STT, TTS and embeddings; Edge TTS is an optional cloud service
- ✅ HTTPS via mkcert (so iPad/tablet browsers grant microphone access)

---

## Stack

| Layer | Choice |
|---|---|
| Web | FastAPI + Uvicorn |
| LLM | Ollama (`qwen2.5:7b` default; `qwen2.5:14b`+ recommended for production booking flows) |
| STT | faster-whisper (`large-v3` on Apple Silicon) |
| TTS chain | Coqui XTTS-v2 (opt-in) → Piper Thorsten-Emotional (default) → macOS `say` → Edge (cloud, opt-in) |
| Embeddings | bge-m3 (multilingual, ~1.2 GB) — **not** nomic-embed-text (fails for German) |
| Vector DB | ChromaDB (persistent, on-disk) |
| Database | SQLite (`sessions.db`) for sessions + audit log |
| PMS integration | GDT 2.10 file export → tomedo (or any GDT-capable PMS) |
| Email | SMTP_SSL + certifi (production-tested with mailbox.org) |
| TLS | mkcert local CA (required for browser mic access on the LAN) |
| UI | Vanilla HTML/CSS/JS — Figtree sans, teal `#0A9E8D` / cream `#F4F1ED` |

---

## Quick start

### Prerequisites
- macOS (Apple Silicon recommended) — Linux also works
- Python 3.10+
- Homebrew with `ollama` + `mkcert`
- A working internet connection for first-time model pulls

### Setup

```bash
# 1. Get Ollama + the models we use
brew install ollama
ollama pull qwen2.5:7b
ollama pull bge-m3                 # multilingual embeddings (~1.2 GB)

# 2. Clone + venv
git clone https://github.com/Ocalak/praxis-ai-suite.git
cd praxis-ai-suite
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 3. Bring up your local config
cp config.example.json config.json
cp .env.example .env
# → edit both files with your practice's real values

# 4. (Tablet deployment only) generate TLS cert
brew install mkcert
bash scripts/setup-https.sh
sudo mkcert -install                # one-time, makes Mac trust the CA

# 5. Start either or both apps
bash scripts/start-lan.sh           # intake-app on https://localhost:8001
bash scripts/start-chatbot.sh       # chatbot   on https://localhost:8002
```

Open `https://localhost:8001/dashboard` (PIN from `config.json`) to see
the doctor view, or `https://localhost:8002/` to talk to the chatbot.

---

## Configuration

Everything practice-specific lives in `config.json`. Sections (each opt-in
via `enabled: true`):

| Section | What it controls |
|---|---|
| top-level | practice name, dashboard PIN, session TTL |
| `gdt` | tomedo GDT export folder + sender/receiver IDs + encoding |
| `smtp` | email provider for summaries + DSGVO requests |
| `rag` | website URL to crawl, embedding model, chunk size, top-k |
| `chatbot` | UI title, greeting, max conversation history |
| `appointments` | booking enable, GDT test_name, disabled-mode fallback |
| `dsgvo` | legal entity, DPO contact, retention, supervisory authority |
| `coqui_*` | opt-in XTTS-v2 voice cloning |
| `macos_voice` / `edge_voice` | TTS fallback chain |

Secrets (just `SMTP_PASSWORD` right now) live in `.env`, loaded via
`python-dotenv`.

---

## Deployment into a practice website

The chatbot can be embedded into a website. The following is a development example for synthetic data only. Do not expose a live practice system via a quick tunnel; review authentication, TLS and data handling before deployment:

1. **Expose the chatbot publicly via Cloudflare Tunnel** (free, ~10 min):
   ```bash
   brew install cloudflared
   cloudflared tunnel --url https://localhost:8002 --no-tls-verify
   # → public URL: https://something-words.trycloudflare.com
   ```
2. **Add a small chat widget to the website** — see the React example in
   `docs/ChatWidget.tsx`. The widget is a teal floating button that opens
   a docked iframe to the Cloudflare URL.
3. **For production**: replace the quick tunnel with a named tunnel (stable
   URL) or move the backend to a German VPS (Hetzner, ~€20/mo).

---

## tomedo / GDT integration

Both anamnesis and appointment booking write GDT 2.10 files into a folder
that tomedo watches. tomedo picks them up as chart entries automatically,
attributing them to the currently-open patient chart.

See full setup notes in [`docs/tomedo.md`](#).

---

## Privacy and deployment considerations

- STT, LLM and embeddings can run locally; local TTS options are available. Optional Edge TTS, email and other integrations require a review of external data flows.
- **Article 13 information** at `/datenschutz`, rendered from config.
- **Article 30 audit trail** in the `audit_log` table (configurable retention).
- **Data subject rights operational**: `POST /dsgvo/request` forwards
  Auskunft/Löschung/etc. requests to the configured DPO.
- **Consent before any processing**: visible checkbox + link to full
  Datenschutzerklärung on the patient view consent screen.
- **Configurable retention**: `dsgvo.retention_session_hours` (default 24h)
  and `dsgvo.retention_audit_days` (default 90d).
- Review outbound email, optional cloud TTS, website crawling, model downloads and any public exposure.

The listed features are not a certification of GDPR compliance or clinical readiness. Use synthetic data for demonstrations; obtain an appropriate security, privacy and clinical workflow review before using real patient data.

---

## Roadmap

- ✅ **Phase 1 — STRATO-equivalent features**: email summaries + website RAG
- ✅ **Phase 2 — Practice workflow**: appointment booking + DSGVO polish
- 🔄 **Phase 3 — Phone integration**: SIP trunk (Sipgate / Easybell) →
   Asterisk → Pipecat bridge → reuse the same LLM backend (planned,
   separate project)

---

## Repository layout

```
praxis-ai-suite/
├── app.py                       intake-app FastAPI entry
├── chatbot.py                   chatbot FastAPI entry
├── praxis_rag.py                crawl + chunk + embed + retrieve
├── praxis_mail.py               SMTP email summary writer
├── gdt_writer.py                GDT 2.10 file writer
├── legal_pages.py               Art. 13 + §5 TMG renderer
├── config.example.json          copy → config.json, fill in
├── .env.example                 copy → .env, add SMTP_PASSWORD
├── questions.json               editable question tree for anamnesis
├── requirements.txt
├── static/                      intake-app HTML (patient + dashboard)
├── chatbot_static/              chatbot HTML
├── scripts/
│   ├── setup-https.sh           mkcert cert generation
│   ├── start-lan.sh             intake-app on 8001 (HTTPS, LAN)
│   └── start-chatbot.sh         chatbot on 8002 (HTTPS, LAN)
├── DSGVO.md                     practice-facing DSGVO checklist
└── PROJECT_STATUS.md            living changelog
```

---

## License

MIT — see [LICENSE](LICENSE)

---

## Author

**Öcal Kaptan** — [ocalkaptan.de](https://ocalkaptan.de) ·
[GitHub](https://github.com/Ocalak)
