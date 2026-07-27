# NSE·BSE Markets — Live Data Backend

Node.js backend that bridges the PWA with **Angel One SmartAPI** for 100% live NSE/BSE data.

---

## 🚀 Quick Start (5 minutes)

### 1. Install
```bash
cd nse_backend
npm install
```

### 2. Configure credentials
```bash
cp .env.example .env
# Edit .env with your Angel One credentials
```

### 3. Get Angel One SmartAPI credentials (FREE)
1. Go to **https://smartapi.angelbroking.com**
2. Click **"Sign Up"** → register with your Angel One account
3. Create a new app → copy your **API Key**
4. In Angel One app: Settings → **Enable TOTP** → scan QR with Google Authenticator
5. Copy the **TOTP Base32 secret** (shown once during setup)

Fill in `.env`:
```env
ANGEL_API_KEY=abc123xyz789
ANGEL_CLIENT_ID=A123456       # Your Angel One trading ID
ANGEL_MPIN=1234               # Your 4-digit MPIN
ANGEL_TOTP_SECRET=JBSWY3DPEHPK3PXP   # Base32 from authenticator setup
```

### 4. Run
```bash
npm run dev        # Development (auto-restart)
npm start          # Production
```

Server starts at **http://localhost:3001**

---

## 📡 API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/health` | Server health + cache stats |
| GET | `/api/indices` | Nifty50, BankNifty, Sensex, etc. |
| GET | `/api/search?q=RELIANCE` | Search NSE/BSE stocks |
| GET | `/api/quote/RELIANCE?exchange=NSE` | Single live quote |
| POST | `/api/quotes` | Batch quotes (max 50) |
| GET | `/api/candles/RELIANCE?interval=ONE_DAY` | OHLCV candle data |
| GET | `/api/fo/chain/NIFTY` | Live options chain |
| GET | `/api/fo/expiries/NIFTY` | Available expiry dates |
| WS | `/ws` | Real-time price stream |

### Candle Intervals
`ONE_MINUTE` `THREE_MINUTE` `FIVE_MINUTE` `TEN_MINUTE` `FIFTEEN_MINUTE` `THIRTY_MINUTE` `ONE_HOUR` `ONE_DAY`

### WebSocket Usage
```javascript
const ws = new WebSocket('ws://localhost:3001/ws');

// Subscribe to tokens
ws.send(JSON.stringify({
  type: 'subscribe',
  tokens: ['2885', '1594'],  // Angel One token IDs
  exchange: 'NSE'
}));

// Receive ticks
ws.onmessage = ({ data }) => {
  const msg = JSON.parse(data);
  if (msg.type === 'tick') {
    console.log(msg.data); // { token, ltp, change, changePct, timestamp }
  }
};
```

---

## 🌐 Deploy to Production

### Option A: Railway (Recommended — free tier)
```bash
# Install Railway CLI
npm i -g @railway/cli

railway login
railway init
railway up

# Set environment variables in Railway dashboard
# Add all vars from .env
```

### Option B: Render
1. Push to GitHub
2. New Web Service → connect repo
3. Build: `npm install` | Start: `npm start`
4. Add env vars in dashboard

### Option C: VPS (DigitalOcean/AWS)
```bash
# On server:
git clone your-repo
cd nse_backend
npm install --production
cp .env.example .env && nano .env

# Run with PM2
npm i -g pm2
pm2 start src/index.js --name nse-api
pm2 save && pm2 startup
```

---

## 🔗 Connect PWA to Backend

After deploying, update `api-client.js`:
```javascript
const API_BASE = 'https://YOUR-RAILWAY-URL.railway.app/api';
const WS_BASE  = 'wss://YOUR-RAILWAY-URL.railway.app/ws';
```

Then add to `app.html` before `</body>`:
```html
<script type="module">
import { fetchIndices, fetchWatchlistQuotes, fetchCandles, stream } from './api-client.js';

// Connect WebSocket
stream.connect();

// Override init to use live data
async function initLiveData() {
  // Live indices
  const indices = await fetchIndices();
  // update IDX array and call renderTicker()

  // Live watchlist quotes
  const quotes = await fetchWatchlistQuotes(WL);
  // update P{} prices and call renderHome()
}

initLiveData();
setInterval(initLiveData, 5000); // refresh every 5s
</script>
```

---

## 📊 Architecture

```
iPhone / Browser
      │  HTTPS REST + WSS
      ▼
┌─────────────────────────────────────┐
│  Node.js Express Server             │
│                                     │
│  /api/indices   ──► Cache (5s TTL)  │
│  /api/quote/:s  ──► Cache (5s TTL)  │
│  /api/candles   ──► Cache (5min)    │
│  /api/fo/chain  ──► Cache (10s)     │
│  /ws  ──► WebSocket relay           │
└──────────────┬──────────────────────┘
               │  Angel One SmartAPI
               ▼
┌─────────────────────────────────────┐
│  Angel One API                      │
│  - JWT Auth (auto-refresh)          │
│  - REST: quotes, candles, F&O       │
│  - WebSocket: real-time ticks       │
│  - Rate: ~3 req/s (free tier)       │
└─────────────────────────────────────┘
```

---

## ⚡ Rate Limits & Caching

Angel One free tier: ~3 requests/second

The backend handles this automatically:
- **Quotes**: cached 5s (refreshed on demand)
- **Candles**: cached 5min (historical data rarely changes)
- **Instrument master**: cached 24h
- **Indices**: pre-warmed every 5s via cron job (market hours only)
- **F&O Chain**: cached 10s

---

## ⚠️ Important Notes

1. **TOTP rotates every 30s** — the backend generates it automatically from your secret
2. **JWT expires ~24h** — auto-refreshed daily at 8am IST via cron
3. **Instrument master (~10MB)** — downloaded once, cached 24h
4. **Market hours**: Mon–Fri 9:15am–3:30pm IST for live data; historical always available
5. **BSE data**: available via Angel One but some endpoints are NSE-primary
