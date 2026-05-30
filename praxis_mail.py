"""
praxis_mail.py — send anamnesis summaries via SMTP

Single responsibility: take a finished session, format it as a nice email,
deliver it through whatever SMTP server is configured. Knows nothing about
FastAPI, nothing about GDT, nothing about Ollama.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from html import escape

import certifi  # bundled Mozilla CA list — works regardless of OS keychain state


# ── Public function — everything else here is internal ──────────────────────
def send_summary_email(
    *,
    smtp_cfg: dict,
    patient_name: str,
    patient_age: int,
    started: str,           # ISO timestamp from session
    summary: str,           # the structured anamnesis text
    flags: list[dict],      # list of {"trigger": "...", "reason": "..."}
) -> str:
    """Build the email and send it. Returns the message-id on success.
    Raises on any failure — caller decides how to surface the error to the user."""

    # 1. Build the EmailMessage envelope (headers)
    msg = EmailMessage()
    subject_prefix = smtp_cfg.get("subject_prefix", "[Vorab-Anamnese]")
    msg["Subject"] = f"{subject_prefix} {patient_name}, {patient_age} J."
    msg["From"]    = smtp_cfg["from_address"]
    msg["To"]      = smtp_cfg["to_address"]
    msg["Date"]    = datetime.now().strftime("%a, %d %b %Y %H:%M:%S %z").strip()

    # 2. Plain-text body (older mail clients see this)
    msg.set_content(_render_plain(patient_name, patient_age, started, summary, flags))

    # 3. HTML alternative (modern clients see this instead)
    msg.add_alternative(
        _render_html(patient_name, patient_age, started, summary, flags),
        subtype="html",
    )

    # 4. Connect, authenticate, send
    password = os.environ.get("SMTP_PASSWORD", "")
    if not password:
        raise RuntimeError(
            "SMTP_PASSWORD environment variable nicht gesetzt. "
            "Bitte in der .env-Datei ergänzen."
        )

    host = smtp_cfg["host"]
    port = int(smtp_cfg.get("port", 465))
    use_ssl = bool(smtp_cfg.get("use_ssl", True))
    username = smtp_cfg["username"]

    # Use certifi's CA bundle so TLS verify works regardless of Python install method.
    # Without this, macOS Python without "Install Certificates.command" gets:
    #   ssl.SSLCertVerificationError: unable to get local issuer certificate
    context = ssl.create_default_context(cafile=certifi.where())

    if use_ssl:
        # Port 465 — SMTPS (TLS from the start). Most German mailboxes use this.
        with smtplib.SMTP_SSL(host, port, context=context, timeout=30) as server:
            server.login(username, password)
            server.send_message(msg)
    else:
        # Port 587 — STARTTLS (plain connect, upgrade to TLS). Also common.
        with smtplib.SMTP(host, port, timeout=30) as server:
            server.starttls(context=context)
            server.login(username, password)
            server.send_message(msg)

    return msg.get("Message-ID", "")


# ── Private renderers ───────────────────────────────────────────────────────
def _render_plain(name, age, started, summary, flags) -> str:
    """Plain-text version — works in any mail client, no styling."""
    lines = [
        "VORAB-ANAMNESE",
        "═" * 50,
        f"Patient:    {name}, {age} Jahre",
        f"Aufnahme:   {started[:16].replace('T', ' ')} Uhr",
        "",
    ]
    if flags:
        lines += ["⚠ WARNZEICHEN:"]
        for f in flags:
            lines += [
                f"  • Angabe Patient: „{f.get('trigger','')}\"",
                f"    Verdacht: {f.get('reason','')}",
            ]
        lines += [""]

    lines += ["STRUKTURIERTE ANAMNESE:", "", summary]
    return "\n".join(lines)


def _render_html(name, age, started, summary, flags) -> str:
    """HTML version — pretty rendering in Apple Mail, Outlook, Gmail, etc."""
    flags_html = ""
    if flags:
        items = "".join(
            f"<li><strong>Angabe:</strong> „{escape(f.get('trigger',''))}"
            f"\" — <em>{escape(f.get('reason',''))}</em></li>"
            for f in flags
        )
        flags_html = (
            '<div style="background:#fff1ef;border-left:4px solid #c9392d;'
            'padding:14px 18px;margin:18px 0;border-radius:8px;">'
            '<strong style="color:#8c271d">⚠ Warnzeichen</strong>'
            f'<ul style="margin:8px 0 0;padding-left:20px">{items}</ul></div>'
        )

    summary_html = escape(summary).replace("\n", "<br>")
    return f"""<!DOCTYPE html>
<html><body style="font-family:-apple-system,Segoe UI,Roboto,sans-serif;
                   color:#1b2734;line-height:1.55;max-width:640px;margin:0 auto;
                   padding:24px;background:#f4f1ed;">
  <div style="background:#fff;border-radius:16px;padding:28px 32px;
              box-shadow:0 1px 3px rgba(11,75,63,.06)">
    <h1 style="font-size:1.4rem;margin:0 0 6px;color:#0b4b3f">Vorab-Anamnese</h1>
    <p style="color:#667070;margin:0 0 18px;font-size:.92rem">
      <strong>{escape(name)}</strong>, {age} Jahre &middot;
      Aufnahme: {escape(started[:16].replace('T', ' '))} Uhr
    </p>
    {flags_html}
    <h2 style="font-size:1rem;color:#0b4b3f;margin:18px 0 8px">
      Strukturierte Anamnese
    </h2>
    <div style="font-size:.95rem">{summary_html}</div>
    <hr style="border:0;border-top:1px solid #e8e1d9;margin:24px 0 12px">
    <p style="color:#797466;font-size:.78rem;margin:0">
      Automatisch erstellt von der Vorab-Anamnese-App. Bitte ärztlich prüfen.
    </p>
  </div>
</body></html>"""
