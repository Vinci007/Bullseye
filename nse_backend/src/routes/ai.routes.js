/**
 * AI Proxy Routes
 * Node.js forwards AI requests to the Python FastAPI service.
 * This keeps a single API surface for the frontend.
 *
 * Add to src/index.js:
 *   import aiRoutes from './routes/ai.routes.js';
 *   app.use('/api/ai', aiRoutes);
 */

import { Router } from 'express';
import { cache } from '../services/cache.service.js';
import { angelOne } from '../services/angelone.service.js';

const router = Router();
const AI_BASE = process.env.AI_SERVICE_URL || 'http://localhost:8000';

// Helper: forward to Python AI service
async function proxyAI(path, body) {
  const res = await fetch(`${AI_BASE}${path}`, {
    method:  'POST',
    headers: { 'Content-Type': 'application/json' },
    body:    JSON.stringify(body),
    signal:  AbortSignal.timeout(30000),   // 30s timeout for ML inference
  });
  if (!res.ok) {
    const err = await res.text();
    throw new Error(`AI service error ${res.status}: ${err.slice(0, 200)}`);
  }
  return res.json();
}

// ── Full AI Analysis ──────────────────────────────────────────────────────────
/**
 * GET /api/ai/analyse/:symbol?exchange=NSE
 * Returns: blended score, indicators, forecast, sentiment
 */
router.get('/analyse/:symbol', async (req, res) => {
  const { symbol } = req.params;
  const { exchange = 'NSE' } = req.query;
  const cacheKey = `ai:analyse:${exchange}:${symbol}`;

  const cached = cache.get(cacheKey);
  if (cached) return res.json({ ...cached, source: 'cache' });

  try {
    const result = await proxyAI('/ai/analyse', {
      symbol, exchange,
      forecast_periods: [7, 30, 90],
    });
    cache.set(cacheKey, result, 300);  // cache 5 minutes
    res.json({ ...result, source: 'live' });
  } catch (err) {
    res.status(502).json({ error: err.message });
  }
});

// ── Indicators Only ───────────────────────────────────────────────────────────
router.get('/indicators/:symbol', async (req, res) => {
  const { symbol } = req.params;
  const { exchange = 'NSE' } = req.query;
  const cacheKey = `ai:ind:${exchange}:${symbol}`;

  const cached = cache.get(cacheKey);
  if (cached) return res.json({ ...cached, source: 'cache' });

  try {
    const result = await proxyAI('/ai/indicators', { symbol, exchange });
    cache.set(cacheKey, result, 60);   // cache 1 minute
    res.json({ ...result, source: 'live' });
  } catch (err) {
    res.status(502).json({ error: err.message });
  }
});

// ── Forecast Only ─────────────────────────────────────────────────────────────
router.get('/forecast/:symbol', async (req, res) => {
  const { symbol } = req.params;
  const { exchange = 'NSE' } = req.query;
  const cacheKey = `ai:fc:${exchange}:${symbol}`;

  const cached = cache.get(cacheKey);
  if (cached) return res.json({ ...cached, source: 'cache' });

  try {
    const result = await proxyAI('/ai/forecast', { symbol, exchange, forecast_periods: [7, 30, 90] });
    cache.set(cacheKey, result, 300);
    res.json({ ...result, source: 'live' });
  } catch (err) {
    res.status(502).json({ error: err.message });
  }
});

// ── Sentiment Only ────────────────────────────────────────────────────────────
router.get('/sentiment/:symbol', async (req, res) => {
  const { symbol } = req.params;
  const { exchange = 'NSE', company_name = '' } = req.query;
  const cacheKey = `ai:sent:${symbol}`;

  const cached = cache.get(cacheKey);
  if (cached) return res.json({ ...cached, source: 'cache' });

  try {
    const result = await proxyAI('/ai/sentiment', { symbol, exchange, company_name });
    cache.set(cacheKey, result, 900);  // cache 15 minutes
    res.json({ ...result, source: 'live' });
  } catch (err) {
    res.status(502).json({ error: err.message });
  }
});

// ── F&O AI Signals ────────────────────────────────────────────────────────────
/**
 * GET /api/ai/fo/:underlying?expiry=28-Mar-2024
 * Fetches live chain, then runs AI analysis
 */
router.get('/fo/:underlying', async (req, res) => {
  const { underlying } = req.params;
  const { expiry = '' } = req.query;
  const cacheKey = `ai:fo:${underlying}:${expiry || 'latest'}`;

  const cached = cache.get(cacheKey);
  if (cached) return res.json({ ...cached, source: 'cache' });

  try {
    // Step 1: fetch live options chain from Angel One
    const chainResp = await fetch(
      `http://localhost:${process.env.PORT || 3001}/api/fo/chain/${underlying}${expiry ? `?expiry=${encodeURIComponent(expiry)}` : ''}`
    );
    if (!chainResp.ok) throw new Error('Failed to fetch options chain');
    const chainData = await chainResp.json();

    // Step 2: get spot price from indices
    const indResp = await fetch(`http://localhost:${process.env.PORT || 3001}/api/indices`);
    const indData = await indResp.json();
    const spotMap = { NIFTY: 'NIFTY 50', BANKNIFTY: 'BANKNIFTY', FINNIFTY: 'FINNIFTY' };
    const spotName = spotMap[underlying] || underlying;
    const spotIdx = (indData.indices || []).find(i => i.name === spotName);
    const spotPrice = spotIdx?.value || chainData.metrics?.maxPain || 24000;

    // Step 3: send to Python AI
    const result = await proxyAI('/ai/fo', {
      chain_data: chainData,
      spot_price: spotPrice,
    });

    cache.set(cacheKey, result, 60);   // 1 minute cache
    res.json({ ...result, source: 'live' });
  } catch (err) {
    res.status(502).json({ error: err.message });
  }
});

// ── AI Health ─────────────────────────────────────────────────────────────────
router.get('/health', async (req, res) => {
  try {
    const r = await fetch(`${AI_BASE}/health`, { signal: AbortSignal.timeout(5000) });
    const data = await r.json();
    res.json({ ai_service: 'online', ...data });
  } catch {
    res.json({ ai_service: 'offline', message: 'Python AI service not reachable' });
  }
});

export default router;
