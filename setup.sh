#!/bin/bash
# ──────────────────────────────────────────────────────────────────────────
#  Vorab-Anamnese — Einrichtung (macOS)
#  Einmalig ausführen: bash setup.sh
# ──────────────────────────────────────────────────────────────────────────
set -e

BOLD="\033[1m"
GREEN="\033[0;32m"
YELLOW="\033[1;33m"
RED="\033[0;31m"
RESET="\033[0m"

echo ""
echo -e "${BOLD}  Vorab-Anamnese — Einrichtung${RESET}"
echo "  ──────────────────────────────"
echo ""

# ── 1. Python prüfen ──────────────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
  echo -e "${RED}  ✗ Python 3 nicht gefunden. Bitte installieren: https://python.org${RESET}"
  exit 1
fi
PYTHON_VER=$(python3 --version 2>&1 | awk '{print $2}')
echo -e "  ${GREEN}✓${RESET} Python $PYTHON_VER"

# ── 2. Ollama prüfen ──────────────────────────────────────────────────────
if ! command -v ollama &>/dev/null; then
  echo -e "${YELLOW}  ⚠ Ollama nicht gefunden. Bitte installieren: https://ollama.com${RESET}"
  echo "    Danach: ollama pull qwen2.5:7b"
else
  echo -e "  ${GREEN}✓${RESET} Ollama gefunden"
fi

# ── 3. Virtuelle Umgebung ─────────────────────────────────────────────────
echo ""
echo -e "  ${BOLD}Erstelle virtuelle Umgebung …${RESET}"
python3 -m venv venv
source venv/bin/activate
echo -e "  ${GREEN}✓${RESET} venv aktiv"

# ── 4. Abhängigkeiten installieren ────────────────────────────────────────
echo -e "  ${BOLD}Installiere Abhängigkeiten …${RESET}"
pip install --upgrade pip --quiet
pip install -r requirements.txt --quiet
echo -e "  ${GREEN}✓${RESET} Basis-Pakete installiert"

# ── 5. Piper TTS ──────────────────────────────────────────────────────────
echo -e "  ${BOLD}Installiere Piper TTS …${RESET}"
pip install piper-tts --quiet
echo -e "  ${GREEN}✓${RESET} Piper TTS installiert"

# ── 6. Sprachmodell herunterladen ─────────────────────────────────────────
mkdir -p tts_models
MODEL_BASE="https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/de/de_DE/thorsten_emotional/medium"
ONNX="tts_models/de_DE-thorsten_emotional-medium.onnx"
JSON="tts_models/de_DE-thorsten_emotional-medium.onnx.json"

if [ -f "$ONNX" ] && [ -f "$JSON" ]; then
  echo -e "  ${GREEN}✓${RESET} Sprachmodell bereits vorhanden"
else
  echo -e "  ${BOLD}Lade Sprachmodell herunter (~80 MB) …${RESET}"
  curl -# -L "$MODEL_BASE/de_DE-thorsten_emotional-medium.onnx"      -o "$ONNX"
  curl -# -L "$MODEL_BASE/de_DE-thorsten_emotional-medium.onnx.json" -o "$JSON"
  echo -e "  ${GREEN}✓${RESET} Sprachmodell heruntergeladen"
fi

# ── 7. Konfiguration ──────────────────────────────────────────────────────
if [ ! -f "config.json" ]; then
  cat > config.json << 'EOF'
{
  "practice_name":        "Orthopädische Praxis",
  "specialty":            "Orthopädie",
  "dashboard_pin":        "1234",
  "session_ttl_hours":    24,
  "tablet_reset_minutes": 5,
  "language":             "de"
}
EOF
  echo -e "  ${GREEN}✓${RESET} config.json erstellt — bitte anpassen!"
else
  echo -e "  ${GREEN}✓${RESET} config.json vorhanden"
fi

# ── 8. Fertig ─────────────────────────────────────────────────────────────
echo ""
echo -e "  ${GREEN}${BOLD}Einrichtung abgeschlossen!${RESET}"
echo ""
echo -e "  ${BOLD}Nächste Schritte:${RESET}"
echo "  1. config.json anpassen (Praxisname, PIN, …)"
echo "  2. Ollama starten:  ollama serve"
echo "  3. App starten:"
echo ""
echo -e "     ${BOLD}source venv/bin/activate${RESET}"
echo -e "     ${BOLD}uvicorn app:app --host 127.0.0.1 --port 8001${RESET}"
echo ""
echo "  Patient:innen-Ansicht:  http://127.0.0.1:8001"
echo "  Ärztliche Übersicht:    http://127.0.0.1:8001/dashboard"
echo ""
echo -e "  ${YELLOW}Für Tablets im Praxisnetz:${RESET}"
echo "  uvicorn app:app --host 0.0.0.0 --port 8001"
echo "  (IP-Adresse dieses Rechners im Netz ermitteln: ifconfig | grep 'inet ')"
echo ""
