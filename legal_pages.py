"""
legal_pages.py — render Datenschutzerklärung (Art. 13 DSGVO) and Impressum
(§5 TMG) from the dsgvo block in config.json.

These pages are required for any German medical practice tool that processes
personal data. Content is generated from config so non-developers can update
practice details without touching templates.

Public function:
  - render_datenschutz(cfg, base_url) → HTML
  - render_impressum(cfg, base_url) → HTML

Both return a complete, styled HTML document ready to serve from a FastAPI
route. They follow the same noa.ai-inspired design as the rest of the app
(Figtree sans, parchment + teal palette).
"""

from __future__ import annotations

from datetime import datetime
from html import escape


_CSS = """
:root {
  --bg:           #F4F1ED;
  --surface:      #FFFFFF;
  --ink:          #1B2734;
  --ink-2:        #242727;
  --muted:        #667070;
  --line:         #E8E1D9;
  --teal:         #0A9E8D;
  --teal-deep:    #0B4B3F;
  --teal-soft:    #DFF9F2;
  --r-md:  16px;
  --r-lg:  24px;
  --r-pill: 999px;
  --font: 'Figtree', system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font);
  font-size: 16px;
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
  padding: 32px 20px 64px;
}
.shell {
  max-width: 760px;
  margin: 0 auto;
}
.topbar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 0 24px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 32px;
}
.brand-mark {
  width: 36px; height: 36px;
  background: var(--teal-deep);
  border-radius: 10px;
  display: flex; align-items: center; justify-content: center;
  color: #fff;
  flex-shrink: 0;
}
.brand-name {
  font-weight: 700;
  font-size: 1rem;
  color: var(--ink);
}
.eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: var(--teal-soft);
  color: var(--teal-deep);
  font-size: .72rem;
  font-weight: 700;
  letter-spacing: .08em;
  text-transform: uppercase;
  padding: 6px 12px;
  border-radius: var(--r-pill);
  margin-bottom: 18px;
}
h1 {
  font-size: 2.2rem;
  font-weight: 700;
  line-height: 1.1;
  letter-spacing: -.022em;
  color: var(--ink);
  margin-bottom: 12px;
}
h2 {
  font-size: 1.15rem;
  font-weight: 700;
  color: var(--teal-deep);
  margin: 32px 0 10px;
}
h3 {
  font-size: .95rem;
  font-weight: 700;
  color: var(--ink);
  margin: 18px 0 6px;
}
p, li {
  color: var(--ink-2);
  margin-bottom: 8px;
}
ul {
  padding-left: 22px;
}
.lede {
  font-size: 1.05rem;
  color: var(--muted);
  margin-top: 0;
  margin-bottom: 24px;
}
.card {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  padding: 22px 26px;
  margin-bottom: 18px;
}
.card p:last-child, .card ul:last-child { margin-bottom: 0; }
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-top: 32px;
  padding: 10px 18px;
  background: transparent;
  color: var(--teal-deep);
  border: 1.5px solid var(--teal-deep);
  border-radius: var(--r-pill);
  text-decoration: none;
  font-weight: 600;
  font-size: .9rem;
  transition: background .18s ease;
}
.back-link:hover { background: var(--teal-soft); }
.footnote {
  color: var(--muted);
  font-size: .82rem;
  margin-top: 40px;
  padding-top: 18px;
  border-top: 1px solid var(--line);
}
.kv {
  display: grid;
  grid-template-columns: 180px 1fr;
  gap: 8px 18px;
  margin-bottom: 6px;
}
.kv dt { color: var(--muted); font-weight: 500; }
.kv dd { color: var(--ink-2); }
a {
  color: var(--teal-deep);
  text-decoration: underline;
  text-underline-offset: 3px;
}
a:hover { color: var(--teal); }
"""


def _shell(title: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{escape(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Figtree:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>{_CSS}</style>
</head>
<body>
<div class="shell">
{body}
</div>
</body>
</html>"""


def render_impressum(cfg: dict, app_name: str = "Vorab-Anamnese") -> str:
    """§5 TMG-compliant Impressum, generated from dsgvo config."""
    legal_name = cfg.get("practice_legal_name", "—")
    street     = cfg.get("practice_address_street", "—")
    zip_city   = cfg.get("practice_address_zip_city", "—")
    country    = cfg.get("practice_address_country", "Deutschland")
    phone      = cfg.get("practice_phone", "—")
    email      = cfg.get("practice_email", "—")
    responsible = cfg.get("responsible_person", "—")
    auth       = cfg.get("supervisory_authority", "—")

    body = f"""
  <div class="topbar">
    <div class="brand-mark">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round">
        <line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>
      </svg>
    </div>
    <span class="brand-name">{escape(app_name)}</span>
  </div>

  <span class="eyebrow">§5 TMG</span>
  <h1>Impressum</h1>
  <p class="lede">Angaben gemäß §5 Telemediengesetz (TMG) und §55 Abs. 2 RStV.</p>

  <h2>Anbieter</h2>
  <div class="card">
    <dl class="kv">
      <dt>Name</dt><dd>{escape(legal_name)}</dd>
      <dt>Anschrift</dt><dd>{escape(street)}<br>{escape(zip_city)}<br>{escape(country)}</dd>
      <dt>Telefon</dt><dd><a href="tel:{escape(phone)}">{escape(phone)}</a></dd>
      <dt>E-Mail</dt><dd><a href="mailto:{escape(email)}">{escape(email)}</a></dd>
    </dl>
  </div>

  <h2>Verantwortlich i.S.d. §55 Abs. 2 RStV</h2>
  <div class="card">
    <p>{escape(responsible)}</p>
    <p>{escape(street)}, {escape(zip_city)}</p>
  </div>

  <h2>Aufsichtsbehörde</h2>
  <div class="card">
    <p>{escape(auth)}</p>
  </div>

  <h2>Haftungsausschluss</h2>
  <div class="card">
    <h3>Haftung für Inhalte</h3>
    <p>Als Diensteanbieter sind wir gemäß § 7 Abs.1 TMG für eigene Inhalte
    auf dieser Anwendung nach den allgemeinen Gesetzen verantwortlich. Nach §§ 8
    bis 10 TMG sind wir als Diensteanbieter jedoch nicht verpflichtet, übermittelte
    oder gespeicherte fremde Informationen zu überwachen.</p>

    <h3>Medizinischer Hinweis</h3>
    <p>Diese Anwendung dient ausschließlich der Vorbereitung des ärztlichen
    Gesprächs. Sie ersetzt keine ärztliche Beratung, Diagnose oder Behandlung.
    Bei akuten Beschwerden wenden Sie sich bitte unmittelbar an Ihre Ärztin /
    Ihren Arzt oder die Notaufnahme.</p>
  </div>

  <a href="/" class="back-link">← Zurück zur Anwendung</a>

  <p class="footnote">Stand: {datetime.now().strftime("%d.%m.%Y")}</p>
"""
    return _shell("Impressum", body)


def render_datenschutz(cfg: dict, app_name: str = "Vorab-Anamnese") -> str:
    """Art. 13 GDPR-compliant Datenschutzerklärung, generated from dsgvo config."""
    legal_name = cfg.get("practice_legal_name", "—")
    street     = cfg.get("practice_address_street", "—")
    zip_city   = cfg.get("practice_address_zip_city", "—")
    email      = cfg.get("practice_email", "—")
    dpo_name   = cfg.get("data_protection_officer_name", "—")
    dpo_email  = cfg.get("data_protection_officer_email", "—")
    req_email  = cfg.get("data_subject_request_email", dpo_email)
    retention_h = cfg.get("retention_session_hours", 24)
    retention_d = cfg.get("retention_audit_days", 90)
    auth       = cfg.get("supervisory_authority", "—")

    body = f"""
  <div class="topbar">
    <div class="brand-mark">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round">
        <line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>
      </svg>
    </div>
    <span class="brand-name">{escape(app_name)}</span>
  </div>

  <span class="eyebrow">Art. 13 DSGVO</span>
  <h1>Datenschutzerklärung</h1>
  <p class="lede">Diese Erklärung informiert Sie nach Artikel 13 der Datenschutz-
  Grundverordnung (DSGVO) über Art, Umfang und Zweck der Verarbeitung Ihrer
  personenbezogenen Daten in dieser Anwendung.</p>

  <h2>1. Verantwortlicher</h2>
  <div class="card">
    <p><strong>{escape(legal_name)}</strong></p>
    <p>{escape(street)}<br>{escape(zip_city)}<br>
    E-Mail: <a href="mailto:{escape(email)}">{escape(email)}</a></p>
  </div>

  <h2>2. Datenschutzbeauftragte:r</h2>
  <div class="card">
    <p>{escape(dpo_name)}<br>
    E-Mail: <a href="mailto:{escape(dpo_email)}">{escape(dpo_email)}</a></p>
  </div>

  <h2>3. Zwecke der Verarbeitung</h2>
  <div class="card">
    <p>Diese Anwendung verarbeitet personenbezogene Daten ausschließlich für die
    Vorbereitung und Dokumentation Ihrer ärztlichen Behandlung:</p>
    <ul>
      <li>Strukturierte Erfassung von Beschwerden und Anamnese vor dem Arztkontakt
      (Vorab-Anamnese)</li>
      <li>Erstellung einer strukturierten Zusammenfassung für die behandelnde
      Ärztin / den behandelnden Arzt</li>
      <li>Übertragung dieser Zusammenfassung in das Praxis-Informationssystem
      (tomedo) als Karteieintrag</li>
    </ul>
  </div>

  <h2>4. Rechtsgrundlage</h2>
  <div class="card">
    <p>Die Verarbeitung erfolgt auf Grundlage von:</p>
    <ul>
      <li><strong>Art. 9 Abs. 2 lit. h DSGVO</strong> — Verarbeitung besonderer
      Kategorien personenbezogener Daten (Gesundheitsdaten) für Zwecke der
      Gesundheitsversorgung</li>
      <li><strong>Art. 6 Abs. 1 lit. a DSGVO</strong> — Ihre ausdrückliche
      Einwilligung, die Sie zu Beginn der Befragung erteilen</li>
      <li><strong>§22 Abs. 1 Nr. 1 lit. b BDSG</strong> — Verarbeitung für
      Zwecke der Gesundheitsvorsorge und der medizinischen Diagnostik</li>
    </ul>
  </div>

  <h2>5. Wichtig: Wo bleiben Ihre Daten?</h2>
  <div class="card">
    <p><strong>Diese Anwendung verarbeitet alle Daten ausschließlich lokal
    auf dem Praxis-Computer.</strong></p>
    <ul>
      <li>Es findet <strong>keine Übertragung an Cloud-Dienste oder externe
      KI-Anbieter</strong> (z.B. OpenAI, Google, Microsoft) statt.</li>
      <li>Spracherkennung (Whisper), KI-Auswertung (Ollama / Qwen) und
      Sprachausgabe laufen lokal auf der Praxis-Hardware.</li>
      <li>Es werden keine Daten an Drittländer (außerhalb EU/EWR)
      übermittelt.</li>
    </ul>
  </div>

  <h2>6. Speicherdauer</h2>
  <div class="card">
    <p>Ihre Sitzungsdaten werden in dieser Anwendung <strong>maximal
    {retention_h} Stunden</strong> gespeichert und danach automatisch
    gelöscht. Nach Übertragung in das Praxis-Informationssystem (tomedo)
    werden die Daten in dieser Anwendung umgehend gelöscht.</p>
    <p>Audit-Protokolle (Zugriffshistorie) werden für maximal {retention_d}
    Tage aufbewahrt und dienen ausschließlich der Nachvollziehbarkeit gemäß
    Art. 30 DSGVO.</p>
    <p>Die in das Praxis-Informationssystem übertragene Anamnese unterliegt
    den dort geltenden ärztlichen Aufbewahrungsfristen (i.d.R. 10 Jahre
    gemäß §630f BGB).</p>
  </div>

  <h2>7. Empfänger der Daten</h2>
  <div class="card">
    <ul>
      <li>Die behandelnde Ärztin / der behandelnde Arzt sowie das
      autorisierte Praxispersonal</li>
      <li>Das Praxis-Informationssystem tomedo (lokal in der Praxis
      installiert)</li>
    </ul>
    <p>Es gibt <strong>keine weiteren Empfänger</strong> — insbesondere
    keine Versicherungen, keine kommerziellen Anbieter und keine Behörden
    (außer auf Grundlage einer gesetzlichen Verpflichtung).</p>
  </div>

  <h2>8. Ihre Rechte</h2>
  <div class="card">
    <p>Sie haben jederzeit das Recht auf:</p>
    <ul>
      <li><strong>Auskunft</strong> über die zu Ihrer Person gespeicherten
      Daten (Art. 15 DSGVO)</li>
      <li><strong>Berichtigung</strong> unrichtiger Daten (Art. 16 DSGVO)</li>
      <li><strong>Löschung</strong> Ihrer Daten (Art. 17 DSGVO)</li>
      <li><strong>Einschränkung</strong> der Verarbeitung (Art. 18 DSGVO)</li>
      <li><strong>Widerspruch</strong> gegen die Verarbeitung (Art. 21 DSGVO)</li>
      <li><strong>Datenübertragbarkeit</strong> (Art. 20 DSGVO)</li>
    </ul>
    <p>Zur Wahrnehmung dieser Rechte wenden Sie sich bitte schriftlich an
    <a href="mailto:{escape(req_email)}">{escape(req_email)}</a> oder
    nutzen Sie das Antragsformular in dieser Anwendung.</p>
  </div>

  <h2>9. Beschwerderecht</h2>
  <div class="card">
    <p>Sie haben das Recht, sich bei der zuständigen Aufsichtsbehörde zu
    beschweren:</p>
    <p>{escape(auth)}</p>
  </div>

  <h2>10. Widerruf der Einwilligung</h2>
  <div class="card">
    <p>Die Einwilligung, die Sie zu Beginn der Befragung erteilt haben,
    können Sie jederzeit für die Zukunft widerrufen. Sprechen Sie hierzu das
    Praxispersonal an oder schreiben Sie an
    <a href="mailto:{escape(req_email)}">{escape(req_email)}</a>.</p>
  </div>

  <a href="/" class="back-link">← Zurück zur Anwendung</a>

  <p class="footnote">Stand: {datetime.now().strftime("%d.%m.%Y")}</p>
"""
    return _shell("Datenschutzerklärung", body)
