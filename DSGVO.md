# DSGVO-Checkliste — Vorab-Anamnese App

> **Status:** Diese App verarbeitet Gesundheitsdaten (Art. 9 DSGVO — besonders schutzbedürftig).
> Die folgende Checkliste muss vor dem produktiven Einsatz vollständig erfüllt sein.

---

## ✅ Bereits umgesetzt (technisch)

| Maßnahme | Details |
|---|---|
| Einwilligungsbildschirm | Patient stimmt vor Gesprächsbeginn zu |
| Automatische Löschung | Sitzungen werden nach `session_ttl_hours` (Standard 24h) gelöscht |
| Manuelle Löschung | DSGVO Art. 17 — Recht auf Löschung über Dashboard |
| Lokale Datenspeicherung | SQLite auf Praxis-Rechner — keine Cloud-Speicherung |
| Lokale KI | Ollama läuft lokal — keine Patientendaten verlassen das Gerät |
| Lokale TTS | macOS say + Piper — kein Datentransfer (Cloud-TTS standardmäßig aus) |
| Minimale Datenspeicherung | Name, Alter, Gesprächsprotokoll — keine unnötigen Felder |

---

## 🔴 Noch zu erledigen (rechtlich zwingend)

### 1. Auftragsverarbeitungsvertrag (AVV) — Art. 28 DSGVO
Falls Sie externe Dienstleister einsetzen (z. B. IT-Support, der auf den Praxis-PC zugreifen kann):
- **Mit jedem Dienstleister einen AVV abschließen**, der Zugriff auf den Rechner hat
- Vorlage: [BayLDA AVV-Muster](https://www.lda.bayern.de/media/muster_adv.pdf)

### 2. Verarbeitungsverzeichnis — Art. 30 DSGVO
Eintrag für diese App anlegen:
```
Bezeichnung:        Vorab-Anamnese (KI-gestützt)
Zweck:              Erfassung anamnestischer Daten vor Arztgespräch
Rechtsgrundlage:    Art. 9 Abs. 2 lit. h DSGVO (Gesundheitsversorgung) + § 22 BDSG
Betroffene:         Patienten der Praxis
Datenkategorien:    Name, Alter, Beschwerden, Medikamente, Anamnese
Speicherort:        Lokaler Praxis-PC (sessions.db)
Löschfrist:         24 Stunden nach Sitzungsende
Empfänger:          Keine (keine Weitergabe)
Drittlandübermittlung: Keine (sofern allow_cloud_tts=false)
```

### 3. Patienteninformation — Art. 13 DSGVO
Patienten müssen **vor** der Datenerhebung informiert werden über:
- Wer verarbeitet die Daten (Praxisname, Adresse)
- Zu welchem Zweck
- Wie lange gespeichert wird
- Dass sie Auskunft/Löschung verlangen können

→ Den bestehenden Einwilligungsbildschirm um diese Pflichtangaben erweitern
  oder einen QR-Code zur Datenschutzerklärung der Praxis ergänzen.

### 4. Technisch-organisatorische Maßnahmen (TOMs) — Art. 32 DSGVO
- [ ] Festplattenverschlüsselung auf dem Praxis-PC aktivieren (macOS: FileVault)
- [ ] Automatische Bildschirmsperre (< 5 Minuten)
- [ ] Starkes Dashboard-PIN (nicht "1234"!)
- [ ] Regelmäßige Datensicherung (verschlüsselt)
- [ ] WLAN mit WPA3 / getrenntes Gäste-WLAN für Tablets
- [ ] Physischer Schutz des Praxis-PCs (abschließbarer Raum)

### 5. Datenschutz-Folgenabschätzung (DSFA) — Art. 35 DSGVO
Gesundheitsdaten + KI-Verarbeitung = **DSFA wahrscheinlich verpflichtend**.
Beauftragen Sie Ihren Datenschutzbeauftragten (DSB).

### 6. Datenschutzbeauftragter (DSB)
Ab 20 Mitarbeiter mit regelmäßiger Datenverarbeitung oder bei Gesundheitsdaten:
**DSB-Bestellung prüfen** (intern oder extern).

---

## ⚠️ Cloud-TTS (Edge TTS / Microsoft)

Standardmäßig **deaktiviert** (`allow_cloud_tts: false` in config.json).

Falls aktiviert:
- Die KI-generierten Fragen werden an Microsoft Azure (USA/EU) übertragen
- Zwar keine direkten Patientenangaben, aber Gesprächskontext
- Erfordert: **Microsoft AVV** (über Azure-Portal konfigurierbar)
- Erfordert: Erwähnung in Patienteninformation und Verarbeitungsverzeichnis
- Microsoft bietet EU-Datenspeicherung und DSGVO-AVV an

**Empfehlung:** Nur aktivieren, wenn lokale TTS-Qualität nicht ausreicht
und Microsoft-AVV vorliegt.

---

## 📋 Rechtsgrundlage

| Verarbeitung | Grundlage |
|---|---|
| Anamnese-Daten | Art. 9 Abs. 2 lit. h DSGVO + § 22 Abs. 1 Nr. 1 lit. b BDSG (Gesundheitsversorgung) |
| Einwilligung | Art. 6 Abs. 1 lit. a + Art. 9 Abs. 2 lit. a DSGVO |
| Ärztliche Schweigepflicht | § 203 StGB — Daten dürfen nicht an Dritte weitergegeben werden |

---

## 🏥 Empfehlung für den produktiven Betrieb

Das Feedback aus der Praxis-Community ist klar:
> *"Technisch kann er es ohne Probleme umsetzen. Wir sind aber in Deutschland."*

**Optionen:**

| Option | Aufwand | Kosten | Empfehlung |
|---|---|---|---|
| **Selbst betrieben (diese App)** | Hoch (Zertifizierung) | Niedrig | Für technikaffine Praxen |
| **Zertifizierter externer Anbieter** (z.B. VITAS, Samedi, Doctolib) | Niedrig | Mittel–Hoch | Schnellste Lösung |
| **Tomedo-Integration** | Mittel | Mittel | Wenn Tomedo bereits im Einsatz |

**Kurzfristig:** Diese App intern nutzen (nur Praxisteam, kein öffentlicher Zugang),
DSGVO-Checkliste oben erfüllen, DSB konsultieren.

**Mittelfristig:** Tomedo-Connector entwickeln (Sitzung → Tomedo-Patientenakte)
als Alleinstellungsmerkmal gegenüber VITAS.

---

*Letzte Aktualisierung: 2026-05-25 | Kein Rechtsrat — bitte DSB/Anwalt konsultieren.*
