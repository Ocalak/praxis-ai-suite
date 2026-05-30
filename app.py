"""
Praxis-Vorab-Anamnese — KI-geführtes Gesprächsinterview
========================================================
Ablauf:
  1. Praxisteam erfasst Name + Alter auf dem Empfangs-Bildschirm  →  POST /session/start
  2. Tablet wird an Patient:in übergeben
  3. Patient:in liest Datenschutzhinweis und stimmt zu
  4. KI (Ollama) führt adaptives Gespräch  →  POST /session/chat
  5. Zusammenfassung wird erstellt  →  POST /session/finish
  6. Ärztliches Dashboard zeigt Name, Verlauf, Warnzeichen, Anamnese  →  GET /dashboard

Spracheingabe: Browser-SpeechRecognition ODER Audio → POST /transcribe (Whisper-Proxy)
Sprachausgabe: Piper TTS (lokal, menschlich klingend) → POST /tts → WAV
               Fallback: macOS say-Kommando → WAV

Konfiguration:  config.json  (Praxisname, PIN, TTL, ...)
Datenspeicher:  sessions.db  (SQLite, automatisch angelegt)

Start:
    uvicorn app:app --host 127.0.0.1 --port 8001          # nur lokal
    uvicorn app:app --host 0.0.0.0   --port 8001          # Praxisnetz (Tablets)

Patient:innen-Ansicht:  http://127.0.0.1:8001
Ärztliche Übersicht:    http://127.0.0.1:8001/dashboard
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import sqlite3
import tempfile
import uuid
import wave
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from dotenv import load_dotenv

from gdt_writer import GDTPayload, write_gdt_file
from praxis_mail import send_summary_email
from legal_pages import render_datenschutz, render_impressum
# NOTE: RAG functionality moved to chatbot.py (separate website-facing app).
# praxis_rag.py is now only consumed by chatbot.py.

# Load secrets from .env into os.environ — must happen before any module reads them
load_dotenv()

# ---------------------------------------------------------------------------
# Konfiguration aus config.json
# ---------------------------------------------------------------------------
BASE       = Path(__file__).parent
STATIC_DIR = BASE / "static"

DEFAULT_CONFIG: dict = {
    "practice_name":       "Orthopädische Praxis",
    "specialty":           "Orthopädie",
    "dashboard_pin":       "1234",
    "session_ttl_hours":   24,
    "tablet_reset_minutes": 5,
    "language":            "de",
}


def _load_config() -> dict:
    path = BASE / "config.json"
    if path.exists():
        try:
            with open(path, encoding="utf-8") as f:
                return {**DEFAULT_CONFIG, **json.load(f)}
        except Exception as e:
            print(f"[Config] Fehler beim Laden: {e}")
    return DEFAULT_CONFIG.copy()


CONFIG = _load_config()

OLLAMA_URL    = os.environ.get("OLLAMA_URL",    "http://127.0.0.1:11434")
OLLAMA_MODEL  = os.environ.get("OLLAMA_MODEL",  "qwen2.5:7b")
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", CONFIG.get("whisper_model", "small"))
WHISPER_LANG  = os.environ.get("WHISPER_LANG",  CONFIG.get("language", "de"))

# ---------------------------------------------------------------------------
# Whisper (faster-whisper) — lokale, DSGVO-konforme Spracherkennung
# ---------------------------------------------------------------------------
_whisper_model = None


def _get_whisper():
    """Lazy-load des Whisper-Modells. Beim ersten Aufruf wird das Modell
    heruntergeladen (~250 MB für 'small', ~1.5 GB für 'medium')."""
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model
    from faster_whisper import WhisperModel
    print(f"[Whisper] Lade Modell '{WHISPER_MODEL}' …")
    _whisper_model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    print(f"[Whisper] Modell '{WHISPER_MODEL}' bereit.")
    return _whisper_model


def _transcribe_audio(audio_bytes: bytes) -> str:
    """Transkribiert Audio-Bytes (beliebiges Format: webm/mp4/ogg/wav)
    direkt mit faster-whisper. Schreibt temporär auf Disk, da ctranslate2
    einen Dateipfad erwartet."""
    model = _get_whisper()
    tmp = tempfile.mktemp(suffix=".audio")
    try:
        with open(tmp, "wb") as f:
            f.write(audio_bytes)
        segments, _info = model.transcribe(
            tmp,
            language=WHISPER_LANG,
            vad_filter=True,                # entfernt Stille — bessere Qualität
            vad_parameters={"min_silence_duration_ms": 500},
        )
        return " ".join(seg.text.strip() for seg in segments).strip()
    finally:
        try: os.unlink(tmp)
        except OSError: pass


# ---------------------------------------------------------------------------
# Piper TTS — lokale, menschlich klingende Sprachsynthese
# ---------------------------------------------------------------------------
TTS_MODEL_DIR  = BASE / "tts_models"
TTS_MODEL_NAME  = os.environ.get("PIPER_MODEL",  "de_DE-thorsten_emotional-medium")

# Edge TTS (Microsoft neural — beste Qualität, braucht Internet)
# config.json: "edge_voice", "edge_rate" (z.B. "-5%")
EDGE_VOICE = CONFIG.get("edge_voice", "de-DE-SeraphinaMultilingualNeural")
EDGE_RATE  = CONFIG.get("edge_rate",  "-8%")   # etwas langsamer = natürlicher

# macOS neural voice (Offline-Fallback)
# config.json: "macos_voice", "macos_rate" (Wörter pro Minute)
TTS_MACOS_VOICE = os.environ.get("MACOS_VOICE", CONFIG.get("macos_voice", "Shelley (German (Germany))"))
TTS_MACOS_RATE  = int(CONFIG.get("macos_rate", 155))

_piper_voice = None


def _get_piper():
    global _piper_voice
    if _piper_voice is not None:
        return _piper_voice
    onnx = TTS_MODEL_DIR / f"{TTS_MODEL_NAME}.onnx"
    conf = TTS_MODEL_DIR / f"{TTS_MODEL_NAME}.onnx.json"
    if onnx.exists() and conf.exists():
        try:
            from piper.voice import PiperVoice
            _piper_voice = PiperVoice.load(str(onnx), config_path=str(conf))
        except Exception as e:
            print(f"[TTS] Piper konnte nicht geladen werden: {e}")
    return _piper_voice


def _piper_to_wav(text: str) -> bytes:
    """Synthetisiert Text mit Piper satzweise → natürliche Pausen an Punkten.
    Piper ignoriert Satzgrenzen wenn der gesamte Text auf einmal übergeben wird;
    durch satzweises Synthetisieren + eingefügter Stille klingt es natürlicher."""
    voice = _get_piper()
    if voice is None:
        raise RuntimeError("Piper nicht verfügbar")

    # Text an Satzenden (.  !  ?  …) aufteilen
    sentences = [s.strip() for s in re.split(r'(?<=[.!?…])\s+', text.strip()) if s.strip()]
    if not sentences:
        sentences = [text.strip()]

    buf = io.BytesIO()
    sr = sc = sw = None  # sample_rate, sample_channels, sample_width

    with wave.open(buf, "wb") as wf:
        for idx, sentence in enumerate(sentences):
            chunks = list(voice.synthesize(sentence))
            if not chunks:
                continue
            c = chunks[0]
            if sr is None:
                sr, sc, sw = c.sample_rate, c.sample_channels, c.sample_width
                wf.setnchannels(sc)
                wf.setsampwidth(sw)
                wf.setframerate(sr)
            for chunk in chunks:
                wf.writeframes(chunk.audio_int16_bytes)
            # 380 ms Stille nach jedem Satz (außer dem letzten)
            if idx < len(sentences) - 1:
                silence = b'\x00' * int(sr * 0.38) * sc * sw
                wf.writeframes(silence)

    if sr is None:
        raise RuntimeError("Piper: keine Audio-Ausgabe")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Coqui XTTS-v2 — höchste Qualität, lokal, voice-cloning-fähig (opt-in)
# ---------------------------------------------------------------------------
COQUI_MODEL_NAME    = CONFIG.get("coqui_model",     "tts_models/multilingual/multi-dataset/xtts_v2")
COQUI_LANGUAGE      = CONFIG.get("coqui_language",  "de")
COQUI_SPEAKER       = CONFIG.get("coqui_speaker",   "Sofia Hellen")
COQUI_REFERENCE_WAV = CONFIG.get("coqui_reference_wav", "")   # optional voice-cloning sample

_coqui_tts = None


def _get_coqui():
    """Lazy-load Coqui XTTS-v2. Raises if package not installed or model unavailable.
    First call downloads the model (~2 GB) and is slow; subsequent calls are fast."""
    global _coqui_tts
    if _coqui_tts is not None:
        return _coqui_tts

    # XTTS-v2 ships under the Coqui Public Model License — we accept it
    # programmatically so the model can load non-interactively.
    os.environ.setdefault("COQUI_TOS_AGREED", "1")

    try:
        from TTS.api import TTS  # `coqui-tts` or legacy `TTS` package
    except ImportError as e:
        raise RuntimeError(
            "Coqui TTS nicht installiert. Bitte ausführen:\n"
            "  pip install coqui-tts\n"
            "Dann config.json: 'coqui_enabled': true setzen."
        ) from e

    # Device selection — Apple Silicon uses Metal, others use CPU
    device = "cpu"
    try:
        import torch  # type: ignore
        if torch.backends.mps.is_available():
            device = "mps"
        elif torch.cuda.is_available():
            device = "cuda"
    except Exception:
        pass

    print(f"[TTS] Loading Coqui {COQUI_MODEL_NAME} on {device} (first load is slow) …")
    _coqui_tts = TTS(model_name=COQUI_MODEL_NAME, progress_bar=False).to(device)
    print(f"[TTS] Coqui ready. Speaker: '{COQUI_SPEAKER}', language: '{COQUI_LANGUAGE}'")
    return _coqui_tts


def _coqui_to_wav(text: str) -> bytes:
    """Synthesise text with Coqui XTTS-v2 → WAV bytes.
    Uses either a user-provided reference WAV (voice cloning) or a built-in speaker."""
    tts = _get_coqui()

    out_path = tempfile.mktemp(suffix=".wav")
    try:
        kwargs = {"text": text, "file_path": out_path, "language": COQUI_LANGUAGE}
        if COQUI_REFERENCE_WAV and Path(COQUI_REFERENCE_WAV).exists():
            kwargs["speaker_wav"] = COQUI_REFERENCE_WAV
        else:
            kwargs["speaker"] = COQUI_SPEAKER
        tts.tts_to_file(**kwargs)
        return Path(out_path).read_bytes()
    finally:
        try:
            os.unlink(out_path)
        except OSError:
            pass


async def _edge_tts_to_mp3(text: str) -> bytes:
    """Microsoft Edge TTS → MP3.
    Nutzt de-DE-SeraphinaMultilingualNeural — Microsofts beste deutsche Stimme.
    Klingt natürlich und professionell; benötigt Internetzugang.
    Nur der TTS-Text (KI-Fragen) verlässt das Gerät — keine Patientendaten."""
    import edge_tts  # lazy import — wird nur aufgerufen wenn verfügbar
    communicate = edge_tts.Communicate(text, EDGE_VOICE, rate=EDGE_RATE)
    buf = io.BytesIO()
    async for chunk in communicate.stream():
        if chunk["type"] == "audio":
            buf.write(chunk["data"])
    audio = buf.getvalue()
    if not audio:
        raise RuntimeError("Edge TTS: keine Audio-Ausgabe")
    return audio


async def _macos_say_to_wav(text: str) -> bytes:
    """macOS say → AIFF → WAV. Nutzt die neuronale Stimme (Shelley o.ä.) mit
    angepasster Sprechgeschwindigkeit für natürlich klingende Ausgabe."""
    aiff = tempfile.mktemp(suffix=".aiff")
    wav  = tempfile.mktemp(suffix=".wav")
    try:
        p1 = await asyncio.create_subprocess_exec(
            "say", "-v", TTS_MACOS_VOICE,
            "-r", str(TTS_MACOS_RATE),   # Sprechgeschwindigkeit (Wörter/Minute)
            "-o", aiff, text,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await p1.wait()
        p2 = await asyncio.create_subprocess_exec(
            "afconvert", aiff, wav, "-d", "LEI16@22050", "-f", "WAVE",
            stderr=asyncio.subprocess.DEVNULL,
        )
        await p2.wait()
        with open(wav, "rb") as f:
            return f.read()
    finally:
        for p in [aiff, wav]:
            try: os.unlink(p)
            except OSError: pass


# ---------------------------------------------------------------------------
# SQLite — persistente Sitzungsspeicherung
# ---------------------------------------------------------------------------
DB_PATH = BASE / "sessions.db"


def _db_connect() -> sqlite3.Connection:
    con = sqlite3.connect(str(DB_PATH))
    con.row_factory = sqlite3.Row
    return con


def _init_db() -> None:
    con = _db_connect()

    # Sitzungs-Tabelle: medizinische Inhalte (ohne Klarnamen)
    con.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            id            TEXT PRIMARY KEY,
            name          TEXT NOT NULL,
            age           INTEGER NOT NULL,
            started       TEXT NOT NULL,
            done          INTEGER DEFAULT 0,
            reviewed      INTEGER DEFAULT 0,
            summary       TEXT,
            flags         TEXT DEFAULT '[]',
            messages      TEXT DEFAULT '[]',
            system_prompt TEXT DEFAULT ''
        )
    """)

    # Audit-Log: wer hat wann was getan (DSGVO Art. 32 / §203 StGB)
    con.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            entry_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            ts         TEXT NOT NULL,
            action     TEXT NOT NULL,
            session_id TEXT,
            note       TEXT DEFAULT ''
        )
    """)

    con.commit()
    con.close()
    print(f"[DB] Bereit: {DB_PATH}")


def _audit(action: str, session_id: str | None = None, note: str = "") -> None:
    """Schreibt einen Eintrag in das Audit-Log (DSGVO-Nachweispflicht)."""
    try:
        con = _db_connect()
        con.execute(
            "INSERT INTO audit_log (ts, action, session_id, note) VALUES (?,?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), action, session_id, note or ""),
        )
        con.commit()
        con.close()
    except Exception as e:
        print(f"[Audit] Fehler: {e}")


def _load_sessions_from_db() -> None:
    global SESSIONS
    try:
        con = _db_connect()
        rows = con.execute("SELECT * FROM sessions").fetchall()
        con.close()
        for row in rows:
            SESSIONS[row["id"]] = {
                "name":          row["name"],
                "age":           row["age"],
                "started":       row["started"],
                "done":          bool(row["done"]),
                "reviewed":      bool(row["reviewed"]),
                "summary":       row["summary"],
                "flags":         json.loads(row["flags"] or "[]"),
                "messages":      json.loads(row["messages"] or "[]"),
                "system_prompt": row["system_prompt"] or "",
            }
        print(f"[DB] {len(rows)} Sitzung(en) geladen.")
    except Exception as e:
        print(f"[DB] Fehler beim Laden: {e}")


def _save_session(sid: str) -> None:
    sess = SESSIONS.get(sid)
    if not sess:
        return
    try:
        con = _db_connect()
        con.execute("""
            INSERT OR REPLACE INTO sessions
            (id, name, age, started, done, reviewed, summary, flags, messages, system_prompt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            sid,
            sess["name"],
            sess["age"],
            sess["started"],
            1 if sess.get("done")     else 0,
            1 if sess.get("reviewed") else 0,
            sess.get("summary"),
            json.dumps(sess.get("flags",    []), ensure_ascii=False),
            json.dumps(sess.get("messages", []), ensure_ascii=False),
            sess.get("system_prompt", ""),
        ))
        con.commit()
        con.close()
    except Exception as e:
        print(f"[DB] Fehler beim Speichern ({sid}): {e}")


def _delete_session_from_db(sid: str) -> None:
    try:
        con = _db_connect()
        con.execute("DELETE FROM sessions WHERE id = ?", (sid,))
        con.commit()
        con.close()
    except Exception as e:
        print(f"[DB] Fehler beim Löschen ({sid}): {e}")


def _cleanup_old_sessions() -> None:
    ttl = timedelta(hours=CONFIG.get("session_ttl_hours", 24))
    now = datetime.now()
    to_delete = []
    for sid, sess in list(SESSIONS.items()):
        try:
            if now - datetime.fromisoformat(sess["started"]) > ttl:
                to_delete.append(sid)
        except Exception:
            pass
    for sid in to_delete:
        SESSIONS.pop(sid, None)
        _delete_session_from_db(sid)
    if to_delete:
        print(f"[Cleanup] {len(to_delete)} abgelaufene Sitzung(en) gelöscht.")


async def _periodic_cleanup() -> None:
    """Stündliche Bereinigung abgelaufener Sitzungen."""
    while True:
        await asyncio.sleep(3600)
        _cleanup_old_sessions()


# ---------------------------------------------------------------------------
# System-Prompt
# ---------------------------------------------------------------------------
def make_system_prompt(name: str, age: int) -> str:
    specialty = CONFIG.get("specialty", "Orthopädie")
    first = name.strip().split()[0]
    return f"""Du bist ein einfühlsamer Vorab-Anamnese-Assistent in einer deutschen {specialty}-Praxis.
Du führst ein Gespräch mit {name} ({age} Jahre alt), bevor er/sie die Ärztin / den Arzt sieht.
Spreche {first} stets mit dem Vornamen an – freundlich, aber professionell.

GESPRÄCHSREGELN:
- Stelle IMMER NUR EINE Frage auf einmal. Niemals mehrere Fragen in einer Nachricht.
- Antworte ausschließlich auf Deutsch. Kein Fachjargon, verständliche Sprache.
- Passe jede Frage der vorherigen Antwort an – echtes, natürliches Gespräch.
- Kurze, klare Fragen. Kein überflüssiges Geschwätz.
- Fasse Antworten nicht zusammen und kommentiere sie nicht – stelle einfach die nächste Frage.

PFLICHTFRAGEN — alle folgenden Punkte müssen im Gespräch abgedeckt werden (sinnvolle Reihenfolge):
1.  Hauptbeschwerde: „Welche Beschwerden haben Sie?"
2.  Verlauf: Sind die Beschwerden dauerhaft, bei Bewegung oder in Ruhe?
3.  Dauer: Wie lange bestehen die Beschwerden bereits?
4.  Auslöser / Unfall: Gab es einen Unfall oder Auslöser?
    → Falls Unfall: War es ein Arbeitsunfall?
5.  Schmerzstärke: Skala 0–10 (0 = kein Schmerz, 10 = stärkster vorstellbarer Schmerz)
6.  Neurologie: Gibt es Taubheit, Kribbeln oder ausstrahlende Schmerzen?
7.  Schmerzcharakter: Dumpf, brennend, drückend – wie würden Sie es beschreiben?
8.  Allergien: Bestehen Allergien, insbesondere gegen Medikamente?
9.  Implantate / Gelenke: Gibt es künstliche Gelenke (z. B. Hüfte, Knie)?
10. Herzschrittmacher oder andere Implantate?
11. Blutverdünner: Nehmen Sie blutverdünnende Medikamente (z. B. Marcumar, ASS, Lixiana, Eliquis oder andere)?
12. Magen: Haben Sie einen empfindlichen Magen?
13. Niere: Haben Sie eine Nierenschwäche?
14. Versicherung (nur bei privatversicherten Patienten relevant, behutsam fragen):
    Bis zu welchem Satz der GOÄ werden Ihre Gebühren erstattet?

WARNZEICHEN — nur für das Praxisteam, NIE gegenüber {first} erwähnen:
Falls {first} eines der folgenden Zeichen beschreibt, füge am Ende deiner Antwort
(nach einer Leerzeile) exakt diese Zeile ein:
##WARNUNG## <kurze Begründung für das Team>

Warnzeichen:
- Taubheit/Kribbeln im Schritt-/Gesäßbereich ODER Kontrollverlust über Blase/Darm
  → "V.a. Cauda-equina-Syndrom — Notfall"
- Nach Trauma: sichtbare Fehlstellung, offene Wunde oder komplette Unfähigkeit zu belasten
  → "V.a. Fraktur/Luxation"
- Einseitige Wadenschwellung oder Wadenschmerzen
  → "V.a. Thrombose (TVT)"
- Nachtschmerz ZUSAMMEN MIT ungewolltem Gewichtsverlust
  → "V.a. Tumor-Red-Flag"
- Plötzlicher starker Kraftverlust in einem Bein
  → "V.a. neurologischer Notfall"
- Bekannter Herzschrittmacher + geplante elektrische Behandlung (z. B. TENS, Stoßwelle)
  → "Herzschrittmacher — Behandlungsplanung abstimmen"
- Blutverdünner + invasive Behandlung vorgesehen
  → "Antikoagulation beachten — ggf. Gerinnungswerte prüfen"

GESPRÄCHSENDE:
Wenn alle Pflichtfragen (1–14) beantwortet wurden, schreibe eine kurze, freundliche
Abschlussaussage und füge am Ende (nach einer Leerzeile) exakt ein:
##FERTIG##

VERBOTE: Keine Diagnosen. Keine medizinischen Empfehlungen. Keine Bewertung des Krankheitsbildes."""


# ---------------------------------------------------------------------------
# Sitzungsspeicher (In-Memory-Cache, durch SQLite gesichert)
# ---------------------------------------------------------------------------
SESSIONS: dict[str, dict] = {}


# ---------------------------------------------------------------------------
# Pydantic-Modelle
# ---------------------------------------------------------------------------
class StartIn(BaseModel):
    name: str
    age: int


class ChatIn(BaseModel):
    session_id: str
    message: str


class AuthIn(BaseModel):
    pin: str


class DictateIn(BaseModel):
    text: str           # Transkribiertes Sprachdiktat
    name: str           # Patientenname (für Kontext)
    age: int            # Patientenalter
    format: str = "soap"  # "soap" oder "freitext"


class DictateGdtIn(BaseModel):
    """Already-summarized dictation that should be written as a GDT file."""
    summary: str        # Final formatted summary (SOAP or freitext)
    name: str           # Patientenname
    age: int            # Patientenalter (informational only — not in GDT)


class DsgvoRequestIn(BaseModel):
    """Data subject request under GDPR Art. 15-22."""
    request_type: str   # 'auskunft' | 'loeschung' | 'berichtigung' | 'einschraenkung' | 'widerspruch'
    name: str           # Wer stellt den Antrag
    contact: str        # E-Mail oder Telefon für Rückmeldung
    message: str = ""   # Optional context


# ── GDT helpers ────────────────────────────────────────────────────────────
def _gdt_cfg() -> dict:
    """Return the gdt section of config with safe defaults applied."""
    base = {
        "enabled": False,
        "export_dir": "/Users/Shared/tomedo-gdt",
        "sender_id": "INTAKE",
        "receiver_id": "TOMD",
        "version": "02.10",
        "encoding": "iso-8859-15",
        "patient_in_filename": False,
        "delete_session_after_export": True,
    }
    base.update(CONFIG.get("gdt") or {})
    return base


def _require_gdt_enabled() -> dict:
    cfg = _gdt_cfg()
    if not cfg.get("enabled"):
        raise HTTPException(
            status_code=400,
            detail="GDT-Export ist nicht aktiviert. Bitte in config.json 'gdt.enabled' auf true setzen.",
        )
    return cfg


def _write_gdt(payload: GDTPayload, cfg: dict) -> Path:
    """Wrap gdt_writer.write_gdt_file with our config defaults + error mapping."""
    try:
        return write_gdt_file(
            payload,
            export_dir=Path(cfg["export_dir"]),
            sender_id=cfg["sender_id"],
            receiver_id=cfg["receiver_id"],
            version=cfg["version"],
            encoding=cfg["encoding"],
            patient_in_filename=cfg["patient_in_filename"],
        )
    except PermissionError as e:
        raise HTTPException(
            status_code=500,
            detail=f"Kein Schreibzugriff auf GDT-Verzeichnis ({cfg['export_dir']}): {e}",
        )
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"GDT-Schreibfehler: {e}")


# ---------------------------------------------------------------------------
# App-Lifecycle
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app_: FastAPI):
    # Startup
    _init_db()
    _load_sessions_from_db()
    _cleanup_old_sessions()
    asyncio.get_event_loop().create_task(_periodic_cleanup())
    yield
    # Shutdown — nichts zu tun


app = FastAPI(title="Praxis-Vorab-Anamnese", lifespan=lifespan)


# ---------------------------------------------------------------------------
# Endpunkte — Seiten
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def patient_view():
    return (STATIC_DIR / "patient.html").read_text(encoding="utf-8")


@app.get("/dashboard", response_class=HTMLResponse)
def doctor_view():
    return (STATIC_DIR / "dashboard.html").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Endpunkte — DSGVO/Rechtliches (öffentlich, kein PIN erforderlich)
# ---------------------------------------------------------------------------
@app.get("/datenschutz", response_class=HTMLResponse)
def datenschutzerklaerung():
    """Art. 13 DSGVO Datenschutzerklärung — Inhalt aus config.json/dsgvo."""
    return render_datenschutz(
        CONFIG.get("dsgvo") or {},
        app_name=CONFIG.get("practice_name", "Vorab-Anamnese"),
    )


@app.get("/impressum", response_class=HTMLResponse)
def impressum():
    """§5 TMG Impressum — Inhalt aus config.json/dsgvo."""
    return render_impressum(
        CONFIG.get("dsgvo") or {},
        app_name=CONFIG.get("practice_name", "Vorab-Anamnese"),
    )


@app.post("/dsgvo/request")
async def dsgvo_request(inp: DsgvoRequestIn):
    """Nimmt einen Betroffenenantrag (Art. 15-22 DSGVO) entgegen und leitet
    ihn per E-Mail an die in dsgvo.data_subject_request_email konfigurierte
    Adresse weiter. Schreibt zudem einen Audit-Log-Eintrag."""

    dsgvo = CONFIG.get("dsgvo") or {}
    smtp_cfg = CONFIG.get("smtp") or {}

    # Validate request_type — accept the most common GDPR rights
    valid_types = {
        "auskunft":       "Auskunft (Art. 15 DSGVO)",
        "berichtigung":   "Berichtigung (Art. 16 DSGVO)",
        "loeschung":      "Löschung (Art. 17 DSGVO)",
        "einschraenkung": "Einschränkung der Verarbeitung (Art. 18 DSGVO)",
        "widerspruch":    "Widerspruch (Art. 21 DSGVO)",
        "uebertragbarkeit": "Datenübertragbarkeit (Art. 20 DSGVO)",
    }
    if inp.request_type not in valid_types:
        raise HTTPException(
            status_code=400,
            detail=f"Unbekannter Antragstyp. Erlaubt: {', '.join(valid_types.keys())}",
        )

    target_email = dsgvo.get("data_subject_request_email") or dsgvo.get("data_protection_officer_email")
    if not target_email:
        raise HTTPException(
            status_code=500,
            detail="Kein Empfänger für DSGVO-Anträge konfiguriert (dsgvo.data_subject_request_email).",
        )

    if not smtp_cfg.get("enabled"):
        raise HTTPException(
            status_code=503,
            detail="E-Mail-Versand ist nicht aktiviert — Antrag kann nicht weitergeleitet werden. "
                   "Bitte wenden Sie sich direkt an: " + target_email,
        )

    # Build the email
    type_label = valid_types[inp.request_type]
    practice = CONFIG.get("practice_name", "Praxis")
    subject = f"[DSGVO-Antrag] {type_label} — {inp.name}"
    body = "\n".join([
        f"Eingegangener DSGVO-Antrag über die Vorab-Anamnese-App von {practice}",
        "═" * 60,
        "",
        f"Antragsart:  {type_label}",
        f"Antragsteller:in: {inp.name}",
        f"Kontakt:     {inp.contact}",
        f"Eingegangen: {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}",
        "",
        "Nachricht der antragstellenden Person:",
        "-" * 60,
        inp.message or "(keine zusätzliche Nachricht angegeben)",
        "-" * 60,
        "",
        "Hinweis: Bitte beantworten Sie diesen Antrag innerhalb eines Monats",
        "nach Eingang (Art. 12 Abs. 3 DSGVO).",
    ])

    # Send via existing praxis_mail infrastructure — simple synchronous SMTP
    # call, pushed to executor so the event loop stays responsive.
    import smtplib, ssl, certifi
    from email.message import EmailMessage

    def _send():
        password = os.environ.get("SMTP_PASSWORD", "")
        if not password:
            raise RuntimeError("SMTP_PASSWORD nicht gesetzt (.env)")
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"]    = smtp_cfg["from_address"]
        msg["To"]      = target_email
        msg.set_content(body)
        ctx = ssl.create_default_context(cafile=certifi.where())
        if smtp_cfg.get("use_ssl", True):
            with smtplib.SMTP_SSL(smtp_cfg["host"], int(smtp_cfg["port"]), context=ctx, timeout=30) as s:
                s.login(smtp_cfg["username"], password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(smtp_cfg["host"], int(smtp_cfg["port"]), timeout=30) as s:
                s.starttls(context=ctx)
                s.login(smtp_cfg["username"], password)
                s.send_message(msg)

    try:
        await asyncio.get_event_loop().run_in_executor(None, _send)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"E-Mail-Versand fehlgeschlagen: {e}")

    _audit("dsgvo_request_received", f"({inp.request_type})", f"{inp.name} -> {target_email}")

    return {
        "ok": True,
        "request_type": type_label,
        "forwarded_to": target_email,
        "received_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------------------
# Endpunkte — Konfiguration & Authentifizierung
# ---------------------------------------------------------------------------
@app.get("/config")
def get_config():
    """Öffentliche Konfiguration für das Frontend (ohne PIN)."""
    return {
        "practice_name":        CONFIG.get("practice_name", "Vorab-Anamnese"),
        "specialty":            CONFIG.get("specialty", "Orthopädie"),
        "tablet_reset_minutes": CONFIG.get("tablet_reset_minutes", 5),
        "gdt_enabled":          bool(_gdt_cfg().get("enabled")),
        "email_enabled":        bool((CONFIG.get("smtp") or {}).get("enabled")),
    }


@app.post("/auth")
def authenticate(payload: AuthIn):
    """PIN-Prüfung für das ärztliche Dashboard."""
    correct = str(CONFIG.get("dashboard_pin", "1234")).strip()
    if payload.pin.strip() == correct:
        return {"ok": True}
    raise HTTPException(status_code=401, detail="Falscher PIN.")


# ---------------------------------------------------------------------------
# Endpunkte — Sitzungen
# ---------------------------------------------------------------------------
@app.post("/session/start")
async def start_session(inp: StartIn):
    """Praxisteam startet die Sitzung. KI gibt Begrüßungsfrage zurück."""
    if not inp.name.strip():
        raise HTTPException(status_code=400, detail="Name darf nicht leer sein.")
    if not (1 <= inp.age <= 120):
        raise HTTPException(status_code=400, detail="Ungültiges Alter.")

    sid    = uuid.uuid4().hex[:8]
    prompt = make_system_prompt(inp.name, inp.age)
    sess: dict = {
        "name":          inp.name.strip(),
        "age":           inp.age,
        "messages":      [],
        "flags":         [],
        "started":       datetime.now().isoformat(timespec="seconds"),
        "done":          False,
        "reviewed":      False,
        "summary":       None,
        "system_prompt": prompt,
    }
    SESSIONS[sid] = sess

    opening = await _ai_opening(prompt, inp.name)
    sess["messages"].append({"role": "assistant", "content": opening})
    _save_session(sid)
    _audit("session_started", sid, f"{inp.name.strip()}, {inp.age} Jahre")

    return {"session_id": sid, "message": opening, "name": inp.name}


@app.post("/session/chat")
async def chat(inp: ChatIn):
    """Patient-Nachricht → KI-Antwort + ggf. Signale."""
    sess = SESSIONS.get(inp.session_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Sitzung nicht gefunden.")
    if sess["done"]:
        raise HTTPException(status_code=400, detail="Sitzung bereits beendet.")

    sess["messages"].append({"role": "user", "content": inp.message})

    ai_raw = await _ai_chat(sess["messages"], sess["system_prompt"])

    red_flag_reason: str | None = None
    done = False
    patient_message = ai_raw

    if "##WARNUNG##" in ai_raw:
        parts = ai_raw.split("##WARNUNG##", 1)
        patient_message = parts[0].strip()
        red_flag_reason = parts[1].strip()
        sess["flags"].append({"trigger": inp.message, "reason": red_flag_reason})

    if "##FERTIG##" in patient_message:
        patient_message = patient_message.replace("##FERTIG##", "").strip()
        done = True
        sess["done"] = True

    sess["messages"].append({"role": "assistant", "content": patient_message})
    _save_session(inp.session_id)

    resp: dict = {"message": patient_message}
    if red_flag_reason:
        resp["halt"] = True
        resp["patient_message"] = (
            "Vielen Dank für Ihre Angaben. "
            "Bitte wenden Sie sich kurz an unser Praxisteam — "
            "wir möchten Sie gleich persönlich sprechen."
        )
    elif done:
        resp["done"] = True

    return resp


@app.post("/session/finish")
async def finish_session(payload: dict):
    """Erstellt die strukturierte Zusammenfassung."""
    sid  = payload.get("session_id")
    sess = SESSIONS.get(sid)
    if not sess:
        raise HTTPException(status_code=404, detail="Sitzung nicht gefunden.")

    transcript = _messages_to_text(sess["messages"])
    summary    = await _summarize(transcript, sess["name"], sess["age"])
    sess["summary"] = summary
    sess["done"]    = True
    _save_session(sid)
    _audit("session_finished", sid, f"{sess['name']}, {sess['age']} Jahre")

    return {"summary": summary, "flags": sess["flags"]}


@app.post("/session/{sid}/open")
def open_session_log(sid: str):
    """Protokolliert den Lesezugriff auf eine Sitzung durch das Praxisteam (DSGVO-Audit)."""
    if sid not in SESSIONS:
        raise HTTPException(status_code=404, detail="Sitzung nicht gefunden.")
    _audit("session_viewed", sid, "Dashboard-Zugriff")
    return {"ok": True}


@app.post("/session/{sid}/export")
def export_session(sid: str):
    """Exportiert Sitzungsdaten als strukturierten Text und löscht sie danach.
    Das ist der empfohlene DSGVO-konforme Workflow:
    Arzt überträgt in PMS (Tomedo) → App löscht die Daten sofort."""
    sess = SESSIONS.get(sid)
    if not sess:
        raise HTTPException(status_code=404, detail="Sitzung nicht gefunden.")

    export_text = _format_export(sid, sess)

    # Sofortige Löschung nach Export
    name_age = f"{sess['name']}, {sess['age']} Jahre"
    SESSIONS.pop(sid, None)
    _delete_session_from_db(sid)
    _audit("session_exported_deleted", sid, name_age)

    return {"export": export_text, "deleted": True}


def _format_export(sid: str, sess: dict) -> str:
    """Formatiert Sitzungsdaten als strukturierten Text für den Import in Tomedo/PMS."""
    lines = [
        "═══════════════════════════════════════",
        "   VORAB-ANAMNESE — STRUKTURIERTER BERICHT",
        "═══════════════════════════════════════",
        f"Patient:      {sess['name']}, {sess['age']} Jahre",
        f"Datum:        {sess['started'][:10]}",
        f"Uhrzeit:      {sess['started'][11:16]} Uhr",
        f"Sitzungs-ID:  {sid}",
        "───────────────────────────────────────",
        "",
    ]

    if sess.get("flags"):
        lines.append("⚠️  WARNZEICHEN FÜR TEAM:")
        for f in sess["flags"]:
            lines.append(f"   • Angabe Patient: „{f.get('trigger', '')}“")
            lines.append(f"   → Verdacht: {f.get('reason', '')}")
        lines.extend(["", "───────────────────────────────────────", ""])

    if sess.get("summary"):
        lines.append("STRUKTURIERTE ANAMNESE:")
        lines.append("")
        lines.append(sess["summary"])
    else:
        lines.append("(Keine Zusammenfassung — Gespräch nicht abgeschlossen)")

    lines.extend([
        "",
        "───────────────────────────────────────",
        "Erstellt: Vorab-Anamnese App (lokal)",
        "Datenschutz: Dieser Datensatz wurde nach Export aus der App gelöscht.",
        "Bitte in PMS (Tomedo) übernehmen und diesen Ausdruck sicher vernichten.",
        "═══════════════════════════════════════",
    ])
    return "\n".join(lines)


@app.post("/session/{sid}/export-gdt")
def export_session_gdt(sid: str):
    """Schreibt die Anamnese als GDT 2.10-Datei in das konfigurierte Verzeichnis
    (das tomedo überwacht). Löscht die Sitzung anschließend, sofern in der Konfiguration
    aktiviert (gdt.delete_session_after_export = true) — DSGVO-konformer Workflow."""
    cfg = _require_gdt_enabled()

    sess = SESSIONS.get(sid)
    if not sess:
        raise HTTPException(status_code=404, detail="Sitzung nicht gefunden.")

    if not sess.get("summary"):
        raise HTTPException(
            status_code=400,
            detail="Sitzung hat noch keine Zusammenfassung. GDT-Export erst nach Abschluss möglich.",
        )

    # Body: flagged warnings (if any) at top, then the structured summary
    body_parts: list[str] = []
    if sess.get("flags"):
        body_parts.append("⚠ WARNZEICHEN:")
        for f in sess["flags"]:
            trigger = (f.get("trigger") or "").strip()
            reason  = (f.get("reason") or "").strip()
            if trigger or reason:
                body_parts.append(f"- Angabe: „{trigger}\"")
                if reason:
                    body_parts.append(f"  Verdacht: {reason}")
        body_parts.append("")

    body_parts.append("STRUKTURIERTE ANAMNESE:")
    body_parts.append(sess["summary"])
    summary_text = "\n".join(body_parts)

    started = sess.get("started") or ""
    try:
        exam_dt = datetime.fromisoformat(started) if started else datetime.now()
    except ValueError:
        exam_dt = datetime.now()

    payload = GDTPayload.from_full_name(
        sess.get("name", ""),
        summary_text=summary_text,
        exam_date=exam_dt,
        test_name="KI-Vorab-Anamnese",
    )

    path = _write_gdt(payload, cfg)

    deleted = False
    if cfg.get("delete_session_after_export"):
        name_age = f"{sess.get('name','?')}, {sess.get('age','?')} Jahre"
        SESSIONS.pop(sid, None)
        _delete_session_from_db(sid)
        _audit("session_exported_deleted", sid, f"{name_age} -> GDT {path.name}")
        deleted = True
    else:
        _audit("session_exported_deleted", sid, f"GDT {path.name} (Sitzung bleibt)")

    return {"path": str(path), "filename": path.name, "deleted": deleted}


@app.post("/session/{sid}/email")
async def email_session_summary(sid: str):
    """Sendet die Anamnese-Zusammenfassung per E-Mail an die in config.json
    konfigurierte Adresse. Bricht ab, wenn smtp.enabled = false oder kein
    Passwort in der Umgebungsvariable SMTP_PASSWORD steht."""

    # ── 1. Config-Gate: ist E-Mail überhaupt aktiviert? ──
    smtp_cfg = CONFIG.get("smtp") or {}
    if not smtp_cfg.get("enabled"):
        raise HTTPException(
            status_code=400,
            detail="E-Mail-Versand ist nicht aktiviert. Bitte in config.json 'smtp.enabled' auf true setzen.",
        )

    # ── 2. Session-Lookup + Vollständigkeits-Check ──
    sess = SESSIONS.get(sid)
    if not sess:
        raise HTTPException(status_code=404, detail="Sitzung nicht gefunden.")
    if not sess.get("summary"):
        raise HTTPException(
            status_code=400,
            detail="Sitzung hat noch keine Zusammenfassung. E-Mail-Versand erst nach Abschluss möglich.",
        )

    # ── 3. Blocking SMTP-Aufruf — ab auf einen Worker-Thread ──
    try:
        message_id = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: send_summary_email(
                smtp_cfg=smtp_cfg,
                patient_name=sess.get("name", ""),
                patient_age=int(sess.get("age", 0)),
                started=sess.get("started", ""),
                summary=sess["summary"],
                flags=sess.get("flags") or [],
            ),
        )
    except RuntimeError as e:
        # Unsere expliziten Fehler (z.B. Passwort fehlt)
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        # SMTP- oder Netzwerkfehler — externes System schuld
        raise HTTPException(
            status_code=502,
            detail=f"E-Mail-Versand fehlgeschlagen: {e}",
        )

    # ── 4. Audit-Log eintragen (DSGVO Art. 30) ──
    name_age = f"{sess.get('name','?')}, {sess.get('age','?')} Jahre"
    to_addr  = smtp_cfg.get("to_address", "?")
    _audit("session_email_sent", sid, f"{name_age} -> {to_addr}")

    return {"sent": True, "message_id": message_id, "to": to_addr}


@app.delete("/session/{sid}")
def delete_session(sid: str):
    """Löscht eine Sitzung (DSGVO Art. 17 — Recht auf Löschung)."""
    if sid not in SESSIONS:
        raise HTTPException(status_code=404, detail="Sitzung nicht gefunden.")
    sess = SESSIONS.get(sid)
    name_age = f"{sess['name']}, {sess['age']} Jahre" if sess else sid
    SESSIONS.pop(sid, None)
    _delete_session_from_db(sid)
    _audit("session_deleted", sid, name_age)
    return {"ok": True}


@app.patch("/session/{sid}/reviewed")
def mark_reviewed(sid: str):
    """Markiert eine Sitzung als vom Arzt / der Ärztin gelesen."""
    sess = SESSIONS.get(sid)
    if not sess:
        raise HTTPException(status_code=404, detail="Sitzung nicht gefunden.")
    sess["reviewed"] = True
    _save_session(sid)
    _audit("session_reviewed", sid, f"{sess['name']}, {sess['age']} Jahre")
    return {"ok": True}


@app.get("/audit")
def get_audit_log(limit: int = 100):
    """Gibt die Audit-Log-Einträge zurück (DSGVO-Nachweis)."""
    try:
        con = _db_connect()
        rows = con.execute(
            "SELECT entry_id, ts, action, session_id, note "
            "FROM audit_log ORDER BY entry_id DESC LIMIT ?",
            (min(limit, 500),)
        ).fetchall()
        con.close()
        return {"entries": [
            {"id": r[0], "ts": r[1], "action": r[2], "session_id": r[3], "note": r[4]}
            for r in rows
        ]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Endpunkte — Dashboard-Daten
# ---------------------------------------------------------------------------
@app.get("/dashboard/data")
def dashboard_data():
    """Alle Sitzungen für das ärztliche Dashboard."""
    out = []
    for sid, s in SESSIONS.items():
        out.append({
            "id":            sid,
            "name":          s["name"],
            "age":           s["age"],
            "started":       s["started"],
            "status":        "fertig" if s["done"] else "läuft",
            "has_flags":     len(s["flags"]) > 0,
            "reviewed":      s.get("reviewed", False),
            "flags":         s["flags"],
            "message_count": len([m for m in s["messages"] if m["role"] == "user"]),
            "summary":       s["summary"],
            "messages":      s["messages"],
        })
    # Sortierung: Warnzeichen → Ungelesen → Gestartet
    out.sort(key=lambda x: (
        not x["has_flags"],
        x["reviewed"],
        x["started"],
    ))
    unreviewed = sum(1 for s in out if s["status"] == "fertig" and not s["reviewed"])
    return {"sessions": out, "unreviewed": unreviewed}


# ---------------------------------------------------------------------------
# Endpunkte — Diktat-Zusammenfassung
# ---------------------------------------------------------------------------
@app.post("/dictate/summarize")
async def dictate_summarize(inp: DictateIn):
    """Erstellt strukturierte Arztnotiz aus Sprachdiktat mittels KI (Ollama)."""
    text = inp.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Kein Text vorhanden.")

    specialty = CONFIG.get("specialty", "Orthopädie")

    if inp.format == "soap":
        system_prompt = (
            f"Du bist ein erfahrener {specialty}-Arzt und erstellst eine strukturierte "
            "SOAP-Notiz auf Basis eines Sprachdiktats. "
            "Gib die Notiz im folgenden Format zurück (exakt diese Überschriften):\n\n"
            "**Subjektiv**\n[Was der Patient berichtet / anamnestische Angaben]\n\n"
            "**Objektiv**\n[Befunde, Untersuchungsergebnisse, Vitalzeichen]\n\n"
            "**Assessment**\n[Beurteilung / Arbeitsdiagnose / Differenzialdiagnosen]\n\n"
            "**Plan**\n[Weiteres Vorgehen, Therapie, Überweisung, Wiedervorstellung]\n\n"
            "Sei präzise und medizinisch korrekt. Fülle nur aus, was im Diktat erwähnt wird. "
            "Schreibe auf Deutsch."
        )
    else:
        system_prompt = (
            f"Du bist ein erfahrener {specialty}-Arzt und fasst ein Sprachdiktat als "
            "strukturierten Befundbericht zusammen. "
            "Erstelle eine klare, professionelle Zusammenfassung auf Deutsch. "
            "Nutze Fließtext mit kurzen Absätzen. Trenne Anamnese, Befund, Beurteilung "
            "und Plan durch Absätze. Sei medizinisch präzise und halte Dich ausschließlich "
            "an das, was im Diktat gesagt wurde."
        )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user",   "content":
         f"Diktat für Patient: {inp.name}, {inp.age} Jahre\n\n{text}"},
    ]

    try:
        async with httpx.AsyncClient(timeout=90) as client:
            r = await client.post(
                f"{OLLAMA_URL}/api/chat",
                json={"model": OLLAMA_MODEL, "messages": messages, "stream": False},
            )
            r.raise_for_status()
            result = r.json()["message"]["content"]
            return {"result": result}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"KI nicht erreichbar: {e}")


@app.post("/dictate/export-gdt")
def dictate_export_gdt(inp: DictateGdtIn):
    """Schreibt eine bereits erstellte Diktat-Zusammenfassung als GDT 2.10-Datei
    in das konfigurierte Verzeichnis. Anders als beim Sitzungs-Export wird hier
    nichts gelöscht, da Diktate nicht persistent in der App gespeichert sind."""
    cfg = _require_gdt_enabled()

    summary = (inp.summary or "").strip()
    if not summary:
        raise HTTPException(status_code=400, detail="Keine Zusammenfassung zum Export.")

    payload = GDTPayload.from_full_name(
        inp.name,
        summary_text=summary,
        exam_date=datetime.now(),
        test_name="KI-Diktat",
    )

    path = _write_gdt(payload, cfg)
    _audit("session_exported_deleted", "(diktat)", f"GDT {path.name}")
    return {"path": str(path), "filename": path.name}


# ---------------------------------------------------------------------------
# Endpunkte — Transkription & TTS
# ---------------------------------------------------------------------------
@app.post("/transcribe")
async def transcribe(audio: UploadFile = File(...)):
    """Lokale Transkription mit faster-whisper. Keine Daten verlassen das Gerät."""
    content = await audio.read()
    if not content:
        raise HTTPException(status_code=400, detail="Keine Audiodaten empfangen.")
    try:
        # Whisper im Threadpool — sonst blockiert es den Event-Loop
        text = await asyncio.get_event_loop().run_in_executor(
            None, _transcribe_audio, content
        )
        return {"text": text}
    except Exception as e:
        print(f"[Whisper] Transkription fehlgeschlagen: {e}")
        raise HTTPException(status_code=500, detail=f"Transkription fehlgeschlagen: {e}")


@app.post("/tts")
async def text_to_speech(payload: dict):
    """Text → Audio.

    DSGVO-Priorität: lokal zuerst — keine Patientendaten verlassen die Praxis.

    Priorität:
      1. Coqui XTTS-v2 — lokal, beste Qualität (nur wenn coqui_enabled=true + installiert)
      2. Piper TTS     — lokal, neuronal (Thorsten Emotional)
      3. macOS say     — lokal, Apple-Stimmen (Premium-Stimmen empfohlen)
      4. Edge TTS      — Microsoft Azure, NUR wenn allow_cloud_tts=true in config.json
                         (erfordert AVV mit Microsoft und Einwilligung)

    Edge TTS ist standardmäßig DEAKTIVIERT (DSGVO §28 / §9 BDSG).
    Aktivierung: "allow_cloud_tts": true in config.json + AVV prüfen.
    """
    text = payload.get("text", "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Kein Text angegeben.")

    # ── 1. Coqui XTTS-v2 (höchste Qualität, opt-in, schwerere Abhängigkeit) ─
    if CONFIG.get("coqui_enabled", False):
        try:
            wav_bytes = await asyncio.get_event_loop().run_in_executor(
                None, _coqui_to_wav, text
            )
            return Response(content=wav_bytes, media_type="audio/wav")
        except Exception as e:
            print(f"[TTS] Coqui fehlgeschlagen: {e} — versuche Piper …")

    # ── 2. Piper TTS (lokal, neuronal, immer verfügbar) ──────────────────
    try:
        wav_bytes = await asyncio.get_event_loop().run_in_executor(
            None, _piper_to_wav, text
        )
        return Response(content=wav_bytes, media_type="audio/wav")
    except Exception as e:
        print(f"[TTS] Piper fehlgeschlagen: {e} — versuche macOS say …")

    # ── 3. macOS say (Fallback — Apple-Stimme) ───────────────────────────
    try:
        wav_bytes = await _macos_say_to_wav(text)
        return Response(content=wav_bytes, media_type="audio/wav")
    except Exception as e:
        print(f"[TTS] macOS say fehlgeschlagen: {e}")

    # ── 4. Edge TTS (Cloud — nur wenn explizit erlaubt) ───────────────────
    if CONFIG.get("allow_cloud_tts", False):
        try:
            mp3_bytes = await _edge_tts_to_mp3(text)
            return Response(content=mp3_bytes, media_type="audio/mpeg")
        except Exception as e:
            print(f"[TTS] Edge fehlgeschlagen: {e}")
    else:
        print("[TTS] Edge TTS deaktiviert (allow_cloud_tts=false). Lokale TTS-Optionen erschöpft.")

    raise HTTPException(status_code=503, detail="TTS nicht verfügbar.")


# NOTE: /rag/reindex and /rag/status endpoints moved to chatbot.py.
# RAG is no longer part of the intake-app — it lives in the separate
# website-chatbot app (see chatbot.py).


@app.get("/health")
def health():
    return {
        "status": "ok",
        "sessions": len(SESSIONS),
        "practice": CONFIG.get("practice_name"),
    }


# ---------------------------------------------------------------------------
# Ollama-Hilfsfunktionen
# ---------------------------------------------------------------------------
async def _ai_opening(system_prompt: str, name: str) -> str:
    try:
        return await _ai_chat(
            [{"role": "user", "content": "[Starte das Interview]"}],
            system_prompt,
        )
    except Exception:
        first = name.strip().split()[0]
        return (
            f"Guten Tag, {first}! Schön, dass Sie da sind. "
            "Was führt Sie heute zu uns? Bitte beschreiben Sie kurz Ihre Hauptbeschwerde."
        )


async def _ai_chat(messages: list[dict], system_prompt: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=120) as client:
            r = await client.post(
                f"{OLLAMA_URL}/api/chat",
                json={
                    "model":    OLLAMA_MODEL,
                    "messages": [{"role": "system", "content": system_prompt}] + messages,
                    "stream":   False,
                    "options":  {"temperature": 0.35},
                },
            )
            r.raise_for_status()
            return r.json()["message"]["content"].strip()
    except httpx.ConnectError:
        raise HTTPException(status_code=503,
                            detail="Ollama nicht erreichbar. Läuft 'ollama serve'?")


def _messages_to_text(messages: list[dict]) -> str:
    lines = []
    for m in messages:
        role = "Assistent" if m["role"] == "assistant" else "Patient:in"
        lines.append(f"{role}: {m['content']}")
    return "\n\n".join(lines)


SUMMARY_PROMPT = """Du bist ein medizinischer Dokumentations-Assistent in einer {specialty}-Praxis.
Dir liegt das Protokoll eines KI-geführten Vorab-Interviews mit {name} ({age} Jahre) vor.

Erstelle eine kompakte, strukturierte Vorab-Anamnese auf Deutsch.
Nutze GENAU diese Abschnitte in dieser Reihenfolge — auch wenn eine Angabe fehlt:

**Hauptbeschwerde**
**Beschwerdeverlauf** (dauerhaft / bei Bewegung / in Ruhe)
**Beschwerdedauer**
**Auslöser / Unfall** (inkl. Arbeitsunfall ja/nein, falls angegeben)
**Schmerzstärke** (VAS 0–10, Ruhe- und Belastungsschmerz)
**Neurologie** (Taubheit, Kribbeln, Ausstrahlung)
**Schmerzcharakter** (dumpf, brennend, drückend usw.)
**Allergien** (insb. Medikamente)
**Implantate / Gelenke** (künstliche Gelenke, Herzschrittmacher, sonstige Implantate)
**Blutverdünner** (Präparat und Dosis, falls angegeben)
**Magen / Niere** (Empfindlichkeiten, Nierenschwäche)
**Versicherungsstatus / GOÄ** (falls angegeben)

Regeln:
- Nutze AUSSCHLIESSLICH die Gesprächsinhalte. Erfinde nichts.
- Fehlt eine Angabe vollständig: "nicht erfragt"
- Kritische Angaben (Medikamentennamen, Dosierungen, Implantate) mit [PRÜFEN] markieren.
- Keine Diagnosen. Keine Bewertungen. Nur Fakten aus dem Gespräch.

Gesprächsprotokoll:
---
{transcript}
---

Strukturierte Vorab-Anamnese:"""


async def _summarize(transcript: str, name: str, age: int) -> str:
    specialty = CONFIG.get("specialty", "Orthopädie")
    prompt = SUMMARY_PROMPT.format(
        transcript=transcript, name=name, age=age, specialty=specialty
    )
    try:
        async with httpx.AsyncClient(timeout=180) as client:
            r = await client.post(
                f"{OLLAMA_URL}/api/generate",
                json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False,
                      "options": {"temperature": 0.2}},
            )
            r.raise_for_status()
            return r.json().get("response", "").strip()
    except httpx.ConnectError:
        raise HTTPException(status_code=503, detail="Ollama nicht erreichbar.")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
