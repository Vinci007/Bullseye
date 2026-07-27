🎯 BULLSEYE — AI Stock Market Call Engine
==========================================

FIRST TIME SETUP (do this once):
  1. Install Node.js from nodejs.org
  2. Install Python 3.11 from python.org
  3. Run in Terminal: bash SETUP_FIRST_TIME.sh
  4. Fill in your credentials when .env files open

EVERY DAY TO START:
  Run in Terminal: bash START_BULLSEYE.sh

FOLDERS:
  bullseye_pwa/   → The web app (open index.html in Chrome)
  nse_backend/    → Live data from Angel One
  nse_ai/         → AI analysis engine
  nse_calls/      → Call generator + WhatsApp alerts

CREDENTIALS NEEDED:
  nse_backend/.env  → Angel One API Key, Client ID, MPIN, TOTP Secret
  nse_calls/.env    → Twilio Account SID, Auth Token, WhatsApp number
