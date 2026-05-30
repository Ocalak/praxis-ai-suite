#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# setup-https.sh — generate (or regenerate) a local TLS cert for this Mac
#
# Re-run whenever the Mac's LAN IP changes or the cert is older than ~3 years.
# Output:
#   certs/cert.pem    public certificate (server)
#   certs/key.pem     private key (server, NEVER share)
#   certs/rootCA.pem  CA root — copy this to the tablet for trust
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

cd "$(dirname "$0")/.."

if ! command -v mkcert >/dev/null 2>&1; then
  echo "❌  mkcert ist nicht installiert. Bitte einmalig ausführen:"
  echo "      brew install mkcert"
  exit 1
fi

# Local CA — created once, reused forever (until you run mkcert -uninstall)
CAROOT="$(mkcert -CAROOT)"
if [[ ! -f "$CAROOT/rootCA.pem" ]]; then
  echo "ℹ️   Erstelle lokale CA …"
  mkcert -install || true  # may need sudo; we don't strictly require it
fi

mkdir -p certs

HOSTNAME_LOCAL="$(scutil --get LocalHostName).local"
LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "")"
LAN_IP="${LAN_IP:-127.0.0.1}"

echo "ℹ️   Generiere Zertifikat für: $HOSTNAME_LOCAL  $LAN_IP  localhost  127.0.0.1"

mkcert \
  -cert-file certs/cert.pem \
  -key-file  certs/key.pem \
  "$HOSTNAME_LOCAL" "$LAN_IP" localhost 127.0.0.1

cp "$CAROOT/rootCA.pem" certs/rootCA.pem

cat <<DONE

✅  Zertifikate erstellt in certs/

Nächste Schritte:

  1. Diese Datei aufs Tablet übertragen (AirDrop, E-Mail, USB):
     $(pwd)/certs/rootCA.pem

  2. Auf dem iPad öffnen → "Profil installieren" wählen.

  3. Einstellungen öffnen → "Profil geladen" → installieren
     (PIN/Code wird abgefragt).

  4. Einstellungen → Allgemein → Info → Zertifikatsvertrauen
     → Schalter neben "mkcert <Name>" einschalten.

  5. (macOS) Damit auch der Browser auf diesem Mac das Zertifikat
     ohne Warnung akzeptiert, einmalig ausführen:
          sudo mkcert -install
     (Passwort wird abgefragt — erforderlich, um die CA in den
     System-Trustspeicher einzutragen.)

Danach: bash scripts/start-lan.sh

DONE
