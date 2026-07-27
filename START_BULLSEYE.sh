#!/bin/bash
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "🎯 Starting BullsEye..."

osascript -e "tell application \"Terminal\"
  activate
  do script \"cd '$DIR/nse_backend' && node src/index.js\"
end tell"
sleep 2

osascript -e "tell application \"Terminal\"
  activate
  tell application \"System Events\" to keystroke \"t\" using command down
  delay 1
  do script \"cd '$DIR/nse_ai' && source venv/bin/activate && python3 main.py\" in front window
end tell"
sleep 2

osascript -e "tell application \"Terminal\"
  activate
  tell application \"System Events\" to keystroke \"t\" using command down
  delay 1
  do script \"cd '$DIR/nse_calls' && source '$DIR/nse_ai/venv/bin/activate' && python3 main.py\" in front window
end tell"
sleep 3

open -a "Google Chrome" "$DIR/bullseye_pwa/index.html"
echo "✅ BullsEye started!"
