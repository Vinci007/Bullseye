import 'dotenv/config';
import express from 'express';
import cors from 'cors';
import helmet from 'helmet';
import compression from 'compression';
import rateLimit from 'express-rate-limit';
import { createServer } from 'http';
import cron from 'node-cron';

import { angelOne } from './services/angelone.service.js';
import { StreamService } from './services/stream.service.js';
import { cache } from './services/cache.service.js';
import apiRoutes from './routes/api.routes.js';
import aiRoutes from './routes/ai.routes.js';

const app = express();
const httpServer = createServer(app);

// ── Security & Middleware ─────────────────────────────────────────────────────
app.use(helmet({ contentSecurityPolicy: false }));
app.use(compression());
app.use(express.json({ limit: '1mb' }));

// CORS — allow your frontend origins
const allowedOrigins = (process.env.ALLOWED_ORIGINS || '')
  .split(',')
  .map(o => o.trim())
  .filter(Boolean);

app.use(cors({
  origin: (origin, cb) => {
    // Allow no-origin (mobile apps, Postman) + listed origins
    if (!origin || allowedOrigins.includes(origin) || process.env.NODE_ENV === 'development') {
      cb(null, true);
    } else {
      cb(new Error(`CORS: ${origin} not allowed`));
    }
  },
  credentials: true,
}));

// Rate limiting
app.use('/api', rateLimit({
  windowMs: parseInt(process.env.RATE_LIMIT_WINDOW_MS) || 60000,
  max:       parseInt(process.env.RATE_LIMIT_MAX)       || 120,
  message:   { error: 'Too many requests. Please slow down.' },
  standardHeaders: true,
  legacyHeaders:   false,
}));

// ── Routes ────────────────────────────────────────────────────────────────────
app.use('/api', apiRoutes);
app.use('/api/ai', aiRoutes);

// Root info
app.get('/', (req, res) => res.json({
  name: 'NSE·BSE Markets API',
  version: '1.0.0',
  endpoints: {
    health:      'GET  /api/health',
    search:      'GET  /api/search?q=RELIANCE',
    quote:       'GET  /api/quote/RELIANCE?exchange=NSE',
    quotes:      'POST /api/quotes  { symbols: [{symbol, exchange}] }',
    candles:     'GET  /api/candles/RELIANCE?interval=ONE_DAY&from=2024-01-01',
    indices:     'GET  /api/indices',
    foChain:     'GET  /api/fo/chain/NIFTY?expiry=28-Mar-2024',
    foExpiries:  'GET  /api/fo/expiries/NIFTY',
    instrument:  'GET  /api/instrument/RELIANCE?exchange=NSE',
    websocket:   'WS   /ws',
  },
}));

// 404
app.use((req, res) => res.status(404).json({ error: 'Route not found' }));

// Error handler
app.use((err, req, res, next) => {
  console.error('[Error]', err.message);
  res.status(500).json({ error: err.message || 'Internal server error' });
});

// ── WebSocket ─────────────────────────────────────────────────────────────────
let stream;

// ── Scheduled Jobs ────────────────────────────────────────────────────────────
// Pre-warm indices cache every 5s during market hours (Mon-Fri 9:15-15:35 IST)
cron.schedule('*/5 * * * * 1-5', async () => {
  const now = new Date(new Date().toLocaleString('en-US', { timeZone: 'Asia/Kolkata' }));
  const h = now.getHours(), m = now.getMinutes();
  const marketOpen = (h > 9 || (h === 9 && m >= 15)) && (h < 15 || (h === 15 && m <= 35));
  if (!marketOpen) return;

  try {
    const indices = await angelOne.getIndices();
    if (indices.length) {
      cache.set('indices:all', indices, 5);
      // Broadcast to all WS clients
      stream?.broadcastAll({ type: 'indices', data: indices });
    }
  } catch (e) {
    // Silent fail — will retry in 5s
  }
});

// Refresh auth token daily at 8am IST
cron.schedule('0 8 * * 1-5', async () => {
  console.log('[Cron] Daily token refresh...');
  await angelOne.login();
});

// ── Startup ───────────────────────────────────────────────────────────────────
async function start() {
  console.log('\n🚀 NSE·BSE Markets Backend');
  console.log('══════════════════════════════════════════');

  // Validate required env vars
  const required = ['ANGEL_API_KEY', 'ANGEL_CLIENT_ID', 'ANGEL_MPIN'];
  const missing = required.filter(k => !process.env[k]);
  if (missing.length) {
    console.error(`\n❌ Missing required env vars: ${missing.join(', ')}`);
    console.error('   Copy .env.example to .env and fill in your Angel One credentials\n');
    process.exit(1);
  }

  // Step 1: Auth
  console.log('\n[1/3] Authenticating with Angel One...');
  const authed = await angelOne.login();
  if (!authed) {
    console.error('❌ Authentication failed. Check your ANGEL_* credentials in .env');
    process.exit(1);
  }

  // Step 2: Load instruments
  console.log('[2/3] Loading instrument master...');
  await angelOne.loadInstruments();

  // Step 3: Start server + WebSocket
  console.log('[3/3] Starting HTTP + WebSocket server...');
  const PORT = parseInt(process.env.PORT) || 3001;

  httpServer.listen(PORT, () => {
    stream = new StreamService(httpServer);
    console.log('\n✅ Server running');
    console.log(`   HTTP:      http://localhost:${PORT}`);
    console.log(`   WebSocket: ws://localhost:${PORT}/ws`);
    console.log(`   Docs:      http://localhost:${PORT}/\n`);
    console.log('══════════════════════════════════════════\n');
  });

  // Graceful shutdown
  process.on('SIGTERM', shutdown);
  process.on('SIGINT',  shutdown);

  function shutdown() {
    console.log('\n[Server] Shutting down gracefully...');
    httpServer.close(() => {
      console.log('[Server] HTTP closed');
      process.exit(0);
    });
  }
}

start().catch(err => {
  console.error('Fatal startup error:', err);
  process.exit(1);
});
