#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# start-chatbot.sh — start the website Praxis-Chatbot
#
# Independent FastAPI app from the intake-app. Runs on port 8002 (intake is on 8001).
# Reuses the same TLS cert from certs/ and the same .env for secrets.
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

cd "$(dirname "$0")/.."

PORT="${PORT:-8002}"
CERT="certs/cert.pem"
KEY="certs/key.pem"

if [[ ! -f "$CERT" || ! -f "$KEY" ]]; then
  echo "❌  Kein TLS-Zertifikat gefunden. Erst ausführen:"
  echo "      bash scripts/setup-https.sh"
  exit 1
fi

if [[ ! -x "venv/bin/uvicorn" ]]; then
  echo "❌  venv nicht initialisiert."
  exit 1
fi

HOSTNAME_LOCAL="$(scutil --get LocalHostName).local"
LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "")"

cat <<HEADER

╭──────────────────────────────────────────────────────────────────────╮
│  Website-Chatbot (Praxis-Assistent) läuft auf Port $PORT             │
├──────────────────────────────────────────────────────────────────────┤
│  Lokal:        https://localhost:$PORT/
│  Im LAN:       https://$HOSTNAME_LOCAL:$PORT/
│                https://${LAN_IP:-?.?.?.?}:$PORT/
├──────────────────────────────────────────────────────────────────────┤
│  Index neu aufbauen (nach Website-Änderungen):                        │
│    curl -k -X POST https://localhost:$PORT/reindex                   │
│                                                                      │
│  Index-Status anzeigen:                                              │
│    curl -k https://localhost:$PORT/status                            │
╰──────────────────────────────────────────────────────────────────────╯

HEADER

exec venv/bin/uvicorn chatbot:app \
  --host 0.0.0.0 \
  --port "$PORT" \
  --ssl-keyfile "$KEY" \
  --ssl-certfile "$CERT"
