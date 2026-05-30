"""
chatbot.py — standalone website chatbot for the practice

Independent FastAPI app. Serves a website-embeddable chat UI that answers
visitor questions using RAG against the practice's own website content.

Different audience from intake-app:
  - intake-app    → waiting-room TABLET, anamnesis flow, on the practice Mac
  - chatbot       → PUBLIC WEBSITE visitors, general Q&A, deployable anywhere

Shared code:
  - praxis_rag.py     (RAG pipeline)
  - rag_db/           (ChromaDB vector store)
  - config.json       (rag.* block + chatbot.* block)
  - venv              (same Python deps)

Start:  bash scripts/start-chatbot.sh   (port 8002)
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from praxis_rag import rebuild_index as rag_rebuild, retrieve as rag_retrieve, COLLECTION_NAME

# ── Setup ──────────────────────────────────────────────────────────────────
load_dotenv("/Users/ocalkaptan/Downloads/intake-app/.env")

BASE = Path(__file__).parent
STATIC_DIR = BASE / "chatbot_static"

with (BASE / "config.json").open(encoding="utf-8") as f:
    CONFIG = json.load(f)

OLLAMA_URL    = os.environ.get("OLLAMA_URL",   "http://127.0.0.1:11434")
OLLAMA_MODEL  = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")

# ── In-memory session store (just for short-term chat history) ─────────────
# Conversations evaporate after TTL — DSGVO-friendly default.
# Production: replace with Redis or similar if you want multi-instance.
SESSIONS: dict[str, dict] = {}
SESSION_TTL_MIN = 30
MAX_HISTORY_TURNS = 8   # how many recent turns to send to the LLM


# ── Helpers ────────────────────────────────────────────────────────────────
def _rag_cfg() -> dict:
    base = {
        "enabled": False,
        "website_url": "",
        "max_pages": 30,
        "chunk_chars": 500,
        "chunk_overlap": 100,
        "top_k": 3,
        "embedding_model": "bge-m3",
        "db_path": "rag_db",
    }
    base.update(CONFIG.get("rag") or {})
    return base


def _chatbot_cfg() -> dict:
    base = {
        "greeting": "Guten Tag! Ich bin der digitale Assistent der Praxis. Wie kann ich Ihnen helfen?",
        "fallback": "Das weiß ich leider nicht aus den verfügbaren Praxis-Informationen. Bitte wenden Sie sich für diese Frage direkt an unser Praxisteam.",
        "title": "Praxis-Assistent",
        "max_history_turns": MAX_HISTORY_TURNS,
    }
    base.update(CONFIG.get("chatbot") or {})
    return base


def _appointments_cfg() -> dict:
    base = {
        "enabled": False,
        "test_name": "TERMINWUNSCH",
        "disabled_fallback": "Aktuell kann ich keine Termine direkt buchen. Bitte rufen Sie uns an oder schreiben Sie eine E-Mail — die Kontaktdaten finden Sie auf unserer Website.",
    }
    base.update(CONFIG.get("appointments") or {})
    return base


def _system_prompt(rag_context: str) -> str:
    cfg = _chatbot_cfg()
    practice = CONFIG.get("practice_name", "die Praxis")
    appointments = _appointments_cfg()
    appts_enabled = bool(appointments.get("enabled"))

    base = (
        f"Du bist ein freundlicher digitaler Assistent für {practice}. "
        f"Deine Aufgabe: Fragen von Website-Besucher:innen über die Praxis "
        f"sachlich und kurz beantworten. "
        f"\n\nAllgemeine Regeln:"
        f"\n- Antworte AUSSCHLIESSLICH auf Basis der unten bereitgestellten Praxis-Informationen."
        f"\n- Wenn die Information dort nicht enthalten ist, sage höflich, dass du dazu keine Auskunft geben kannst, und verweise auf das Praxisteam."
        f"\n- Erfinde NIEMALS Öffnungszeiten, Adressen, Telefonnummern, Preise oder medizinische Beratung."
        f"\n- Gib keine medizinischen Diagnosen oder Therapieempfehlungen."
        f"\n- Antworte auf Deutsch, freundlich und prägnant (1–4 Sätze)."
    )

    # ── Appointment-booking instructions (only when enabled) ───────────────
    if appts_enabled:
        base += (
            "\n\n══════════════════════════════════════════════════════════════"
            "\nTERMINWUNSCH-MODUS"
            "\n══════════════════════════════════════════════════════════════"
            "\nWenn jemand einen Termin vereinbaren möchte, sammle EXAKT diese "
            "5 Informationen — eine nach der anderen, IMMER NUR EINE Frage pro "
            "Nachricht:"
            "\n  [1] reason          — Grund/Beschwerden (was der Patient angibt)"
            "\n  [2] preferred_day   — Wunschtag oder -woche"
            "\n  [3] preferred_time  — Wunschzeit (vormittags/nachmittags/egal)"
            "\n  [4] urgency         — Dringlichkeit (eilig/nicht eilig)"
            "\n  [5] name            — Vor- und Nachname"
            "\n  [+] contact         — Telefon ODER E-Mail (zusammen mit Name erfragen)"
            "\n"
            "\nWICHTIG — STRIKTE REGELN:"
            "\n• Behalte INNERLICH Buch darüber, welche Felder bereits bekannt sind."
            "\n• Frage NIE nach etwas, das du schon weißt. Wenn der Patient z.B. "
            "'Dienstag' sagt, ist preferred_day GEKLÄRT — frage als Nächstes "
            "preferred_time, nicht erneut den Tag."
            "\n• Stelle IMMER NUR EINE Frage pro Nachricht. Keine Mehrfachfragen."
            "\n• Wenn der Patient etwas ungenau sagt (z.B. 'eher später'), frage "
            "höflich präziser nach."
            "\n"
            "\nNACH ALLEN 5 INFOS — RÜCKBESTÄTIGUNG:"
            "\nWenn du alle 5 Felder hast, FASSE ZUERST in einer kurzen "
            "Bestätigungsfrage zusammen, was du verstanden hast, und frage, ob "
            "alles korrekt ist. Beispiel:"
            "\n  'Zur Bestätigung: Sie möchten einen Termin wegen "
            "Knieschmerzen, am liebsten nächste Woche Dienstag nachmittags, "
            "nicht eilig. Wir würden Sie unter 0152 1234567 erreichen — "
            "stimmen diese Angaben so?'"
            "\nKein Marker in dieser Bestätigungsfrage."
            "\n"
            "\nERST WENN DER PATIENT DIE RÜCKBESTÄTIGUNG MIT 'ja', 'passt', "
            "'stimmt', 'genau' o.ä. POSITIV beantwortet, beende deine Antwort "
            "mit dem folgenden Signal — exakt in eckigen Klammern, allein in "
            "einer eigenen Zeile am Schluss:"
            "\n"
            "\n[BOOKING_CONFIRMED]"
            "\n"
            "\nDavor schreibst du eine kurze Abschluss-Bestätigung für den "
            "Patienten, z.B.:"
            "\n  'Vielen Dank! Ihr Terminwunsch wurde an die Praxis "
            "weitergeleitet. Wir melden uns innerhalb eines Werktages mit "
            "einer konkreten Slot-Bestätigung bei Ihnen.'"
            "\n  [BOOKING_CONFIRMED]"
            "\n"
            "\nNUR diese eine Zeile am Ende, kein JSON, keine zusätzlichen "
            "Klammern. Das System liest dieses Signal und kümmert sich "
            "automatisch um die Datenübertragung."
            "\n"
            "\nWenn der Patient bei der Rückbestätigung KORRIGIERT (sagt 'nein', "
            "'falsch', oder benennt eine Änderung), übernimm die Korrektur und "
            "wiederhole die Rückbestätigung — KEIN Signal."
            "\n══════════════════════════════════════════════════════════════"
        )
    else:
        # Appointment-booking is off — politely refer out
        fallback = appointments.get("disabled_fallback", "")
        base += (
            "\n\nTERMINWÜNSCHE:"
            f"\nWenn jemand einen Termin vereinbaren möchte, antworte: '{fallback}'"
            "\nBuche NIEMALS selbst Termine, wenn diese Funktion deaktiviert ist."
        )

    if rag_context:
        return base + "\n\n" + rag_context
    return base + "\n\n(Aktuell sind keine Praxis-Informationen verfügbar.)"


async def _get_rag_context(query: str) -> str:
    """Best-effort retrieval. Returns formatted context or empty string."""
    cfg = _rag_cfg()
    if not cfg.get("enabled"):
        return ""
    try:
        hits = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: rag_retrieve(ollama_url=OLLAMA_URL, rag_cfg=cfg, query=query),
        )
    except Exception as e:
        print(f"[CHATBOT] retrieve failed: {e}")
        return ""
    if not hits:
        return ""
    blocks = [
        f"Quelle: {h.get('title') or h.get('url')}\n{h['text']}"
        for h in hits
    ]
    return "Praxis-Informationen:\n\n" + "\n\n".join(blocks)


# ── Appointment booking — 2-step agent pattern ─────────────────────────────
# Why 2 steps:
#   Step A — conversational LLM gathers info naturally, emits a simple flag
#            [BOOKING_CONFIRMED] when the user has confirmed all 5 fields.
#   Step B — backend detects the flag → makes a SEPARATE LLM call with
#            format="json" (Ollama's structured-output mode), focused only
#            on extracting the 5 fields from the conversation. Far more
#            reliable than asking a 7B model to produce JSON inline.

_BOOKING_FLAG_RE = re.compile(r"\[BOOKING_CONFIRMED\]", re.IGNORECASE)

_REQUIRED_FIELDS = ("reason", "preferred_day", "preferred_time", "urgency", "name", "contact")


def _detect_booking_flag(text: str) -> tuple[str, bool]:
    """Returns (text_with_flag_stripped, flag_was_present)."""
    if _BOOKING_FLAG_RE.search(text):
        cleaned = _BOOKING_FLAG_RE.sub("", text).strip()
        return cleaned, True
    return text, False


async def _extract_booking_via_llm(history: list[dict]) -> dict | None:
    """Second-step LLM call with format=json.
    Reads the conversation, returns the structured payload (or None on failure).
    The conversational LLM has already done the work of gathering info — we
    just ask it to format what's already known as JSON."""

    # We don't want the booking-mode system prompt here — give it a focused
    # extraction-only system prompt.
    extraction_prompt = (
        "Du bist ein Datenextraktor. Lies das vorausgegangene Gespräch und "
        "extrahiere die folgenden Felder als JSON. Wenn ein Feld nicht klar "
        "im Gespräch genannt wurde, setze es auf null. Gib AUSSCHLIESSLICH "
        "das JSON-Objekt zurück, keinen Fließtext.\n\n"
        "Felder:\n"
        "  reason          (Beschwerden / Grund, kurze Beschreibung)\n"
        "  preferred_day   (Wunschtag oder -woche, wie der Patient es gesagt hat)\n"
        "  preferred_time  ('vormittags' | 'nachmittags' | 'egal' | konkrete Uhrzeit)\n"
        "  urgency         ('eilig' | 'nicht eilig' | konkrete Beschreibung)\n"
        "  name            (Vor- und Nachname zusammen)\n"
        "  contact         (Telefonnummer oder E-Mail)\n"
    )

    # Include only the recent conversational turns — no system prompt from history
    convo_only = [m for m in history if m["role"] in ("user", "assistant")]
    messages = [{"role": "system", "content": extraction_prompt}] + convo_only

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            r = await client.post(
                f"{OLLAMA_URL}/api/chat",
                json={
                    "model": OLLAMA_MODEL,
                    "messages": messages,
                    "stream": False,
                    "format": "json",   # ← Ollama enforces JSON output
                },
            )
            r.raise_for_status()
            raw = r.json()["message"]["content"]
        payload = json.loads(raw)
    except (httpx.HTTPError, json.JSONDecodeError, KeyError) as e:
        print(f"[APPT] extraction failed: {e}")
        return None

    # Validate: every required field must be a non-empty string
    if not all(payload.get(k) and isinstance(payload[k], str) for k in _REQUIRED_FIELDS):
        missing = [k for k in _REQUIRED_FIELDS if not payload.get(k)]
        print(f"[APPT] incomplete payload — missing fields: {missing}")
        return None

    return payload


def _write_appointment_gdt(payload: dict) -> Path:
    """Convert appointment payload to a GDT 6310 chart entry via gdt_writer.
    Reuses the same export folder / sender / receiver as anamnesis exports —
    tomedo's existing import profile picks it up automatically.
    Raises on write errors; caller decides how to surface in chat."""
    from gdt_writer import GDTPayload, write_gdt_file

    gdt_cfg = CONFIG.get("gdt") or {}
    appt_cfg = _appointments_cfg()

    # Format the summary text — readable German prose for the chart entry
    lines = [
        "TERMINWUNSCH über Website-Assistent",
        "",
        f"Name: {payload['name']}",
        f"Kontakt: {payload['contact']}",
        f"Grund: {payload['reason']}",
        f"Wunschtag: {payload['preferred_day']}",
        f"Wunschzeit: {payload['preferred_time']}",
        f"Dringlichkeit: {payload['urgency']}",
        "",
        "Bitte zur Terminvergabe kontaktieren.",
    ]
    summary = "\n".join(lines)

    # Patient ID / DOB unknown (chatbot doesn't ask) — name-only is fine,
    # the practice team will reconcile with the actual chart on booking.
    gdt_payload = GDTPayload.from_full_name(
        payload["name"],
        summary_text=summary,
        exam_date=datetime.now(),
        test_name=appt_cfg.get("test_name", "TERMINWUNSCH"),
    )

    return write_gdt_file(
        gdt_payload,
        export_dir=Path(gdt_cfg.get("export_dir", "/Users/Shared/tomedo-gdt")),
        sender_id=gdt_cfg.get("sender_id", "CHATBOT"),
        receiver_id=gdt_cfg.get("receiver_id", "TOMD"),
        version=gdt_cfg.get("version", "02.10"),
        encoding=gdt_cfg.get("encoding", "iso-8859-15"),
        patient_in_filename=True,  # name in filename helps the practice team triage
    )


async def _ai_reply(messages: list[dict]) -> str:
    """Call Ollama /api/chat with the assembled messages."""
    async with httpx.AsyncClient(timeout=60) as client:
        r = await client.post(
            f"{OLLAMA_URL}/api/chat",
            json={"model": OLLAMA_MODEL, "messages": messages, "stream": False},
        )
        r.raise_for_status()
        return r.json()["message"]["content"]


def _gc_sessions() -> None:
    """Drop old sessions periodically."""
    cutoff = datetime.utcnow() - timedelta(minutes=SESSION_TTL_MIN)
    stale = [sid for sid, s in SESSIONS.items() if s["last_seen"] < cutoff]
    for sid in stale:
        SESSIONS.pop(sid, None)


# ── App lifecycle ──────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app_: FastAPI):
    # Background GC every 5 min
    async def gc_loop():
        while True:
            await asyncio.sleep(300)
            _gc_sessions()
    task = asyncio.create_task(gc_loop())
    yield
    task.cancel()


app = FastAPI(title="Praxis-Chatbot", lifespan=lifespan)


# ── Models ────────────────────────────────────────────────────────────────
class ChatIn(BaseModel):
    message: str
    session_id: str | None = None  # client supplies one or asks server to mint


# ── Routes ─────────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
def index():
    """Serve the chatbot UI."""
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/config")
def get_config():
    """Public config the UI needs at boot."""
    cfg = _chatbot_cfg()
    dsgvo = CONFIG.get("dsgvo") or {}
    return {
        "title":       cfg["title"],
        "practice":    CONFIG.get("practice_name", ""),
        "greeting":    cfg["greeting"],
        "rag_enabled": bool(_rag_cfg().get("enabled")),
        # Legal/privacy links for the UI footer — chatbot links to the
        # practice's existing Datenschutz/Impressum on their main website.
        "privacy_url":   dsgvo.get("external_privacy_policy_url", ""),
        "impressum_url": dsgvo.get("external_impressum_url", ""),
    }


@app.post("/chat")
async def chat(inp: ChatIn):
    """Stateless-ish chat: client passes session_id to keep short history.
    If session_id is None or unknown, mint a fresh one and start clean."""

    sid = inp.session_id or str(uuid.uuid4())
    sess = SESSIONS.get(sid)
    if sess is None:
        sess = {"history": [], "last_seen": datetime.utcnow()}
        SESSIONS[sid] = sess

    sess["last_seen"] = datetime.utcnow()
    sess["history"].append({"role": "user", "content": inp.message})

    # Keep recent N turns to bound prompt size + cost
    max_turns = _chatbot_cfg().get("max_history_turns", MAX_HISTORY_TURNS)
    recent = sess["history"][-(max_turns * 2):]  # user + assistant = 2 per turn

    # Retrieve context based on the latest user message
    rag_context = await _get_rag_context(inp.message)
    messages = [{"role": "system", "content": _system_prompt(rag_context)}] + recent

    try:
        raw_reply = await _ai_reply(messages)
    except httpx.HTTPError as e:
        raise HTTPException(status_code=502, detail=f"KI-Backend nicht erreichbar: {e}")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Antwort fehlgeschlagen: {e}")

    # ── Appointment-booking handling (2-step pattern) ────────────────────
    # If the LLM emitted [BOOKING_CONFIRMED], we make a second LLM call with
    # format="json" to extract the structured fields from the conversation.
    # The 2-step pattern is far more reliable than asking a 7B model to
    # produce JSON inline.
    reply, flag_present = _detect_booking_flag(raw_reply)
    appt_written: str | None = None

    if flag_present and _appointments_cfg().get("enabled"):
        # Include the just-appended user message + the assistant's own reply
        # in the extraction context, so the model has everything it needs.
        extraction_history = sess["history"] + [
            {"role": "assistant", "content": raw_reply}
        ]
        payload = await _extract_booking_via_llm(extraction_history)

        if payload:
            try:
                path = await asyncio.get_event_loop().run_in_executor(
                    None, lambda: _write_appointment_gdt(payload)
                )
                appt_written = path.name
                print(f"[APPT] wrote GDT for {payload.get('name','?')} → {path}")
            except Exception as e:
                print(f"[APPT] GDT write failed: {e}")
                reply += (
                    "\n\n(Hinweis: Bei der Übermittlung an die Praxis ist ein "
                    "technisches Problem aufgetreten. Bitte rufen Sie uns kurz an, "
                    "damit wir den Terminwunsch sicher aufnehmen können.)"
                )
        else:
            print(f"[APPT] confirmation flag detected but extraction returned no payload")
            reply += (
                "\n\n(Hinweis: Ich konnte einige Angaben nicht eindeutig "
                "zuordnen. Bitte rufen Sie uns kurz an, damit wir den "
                "Terminwunsch sicher aufnehmen können.)"
            )

    # Store the CLEAN reply in history — markers must not pollute future turns
    sess["history"].append({"role": "assistant", "content": reply})

    return {
        "session_id": sid,
        "reply": reply,
        # surfaced for visibility / debugging in dev; the UI can ignore it
        "appointment_written": appt_written,
    }


@app.post("/reindex")
async def reindex():
    """Re-crawl + re-embed the practice website. Same logic as intake-app's
    /rag/reindex used to expose — now lives here, where it belongs."""
    cfg = _rag_cfg()
    if not cfg.get("enabled"):
        raise HTTPException(status_code=400, detail="RAG ist nicht aktiviert (config.json: rag.enabled).")
    if not cfg.get("website_url") or "example-praxis.de" in cfg["website_url"]:
        raise HTTPException(status_code=400, detail="Keine echte website_url konfiguriert.")

    try:
        stats = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: rag_rebuild(ollama_url=OLLAMA_URL, rag_cfg=cfg),
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Indexierung fehlgeschlagen: {e}")
    return {"ok": True, **stats, "website": cfg["website_url"]}


@app.get("/status")
def status():
    """Index size + RAG state."""
    cfg = _rag_cfg()
    if not cfg.get("enabled"):
        return {"enabled": False, "indexed": 0}
    try:
        import chromadb
        db_path = Path(cfg["db_path"])
        if not db_path.exists():
            return {"enabled": True, "indexed": 0, "website": cfg.get("website_url", "")}
        client = chromadb.PersistentClient(path=str(db_path))
        try:
            count = client.get_collection(COLLECTION_NAME).count()
        except Exception:
            count = 0
        return {
            "enabled":  True,
            "indexed":  count,
            "website":  cfg.get("website_url", ""),
            "sessions": len(SESSIONS),
        }
    except Exception as e:
        return {"enabled": True, "indexed": 0, "error": str(e)}


@app.get("/health")
def health():
    return {"status": "ok", "app": "chatbot", "sessions": len(SESSIONS)}


# ── Static asset mount (must come AFTER routes) ───────────────────────────
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
