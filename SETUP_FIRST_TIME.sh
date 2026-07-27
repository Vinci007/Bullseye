#!/bin/bash
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo ""
echo "🎯 BullsEye — First Time Setup"
echo "================================"

if ! command -v node &>/dev/null; then
  echo "❌ Node.js not found. Please install from nodejs.org first."
  exit 1
fi
echo "✅ Node.js: $(node --version)"

if ! command -v python3 &>/dev/null; then
  echo "❌ Python not found. Please install from python.org first."
  exit 1
fi
echo "✅ Python: $(python3 --version)"

echo ""
echo "📦 Installing Node backend..."
cd "$DIR/nse_backend"
npm install
echo "✅ Node backend ready"

echo ""
echo "🐍 Setting up Python environment..."
cd "$DIR/nse_ai"
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
echo "✅ AI service ready"

echo ""
echo "📡 Setting up Call Engine..."
cd "$DIR/nse_calls"
pip install -r requirements.txt
echo "✅ Call engine ready"

echo ""
echo "📝 Creating config files..."
[ ! -f "$DIR/nse_backend/.env" ] && cp "$DIR/nse_backend/.env.example" "$DIR/nse_backend/.env"
[ ! -f "$DIR/nse_ai/.env" ]      && cp "$DIR/nse_ai/.env.example"      "$DIR/nse_ai/.env"
[ ! -f "$DIR/nse_calls/.env" ]   && cp "$DIR/nse_calls/.env.example"   "$DIR/nse_calls/.env"

echo ""
echo "================================"
echo "✅ Setup complete!"
echo ""
echo "NEXT STEP: Fill in your credentials"
echo "  1. Open nse_backend/.env  → add Angel One details"
echo "  2. Open nse_calls/.env    → add Twilio WhatsApp details"
echo ""
echo "Then run: bash START_BULLSEYE.sh"
echo ""
open "$DIR/nse_backend/.env"
open "$DIR/nse_calls/.env"
