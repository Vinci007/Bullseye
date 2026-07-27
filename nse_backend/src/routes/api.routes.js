import { Router } from 'express';
import { angelOne } from '../services/angelone.service.js';
import { cache, TTL } from '../services/cache.service.js';

const router = Router();

// ── Health ────────────────────────────────────────────────────────────────────
router.get('/health', (req, res) => {
  res.json({
    status: 'ok',
    authenticated: angelOne.isAuthenticated,
    cache: cache.getStats(),
    uptime: Math.floor(process.uptime()),
    time: new Date().toISOString(),
  });
});

// ── Search ────────────────────────────────────────────────────────────────────
/**
 * GET /api/search?q=RELIANCE&limit=20
 * Returns list of matching stocks with exchange, token, sector
 */
router.get('/search', async (req, res) => {
  const { q = '', limit = '20' } = req.query;
  if (q.length < 2) return res.json({ results: [] });

  const cacheKey = `search:${q.toLowerCase()}:${limit}`;
  const cached = cache.get(cacheKey);
  if (cached) return res.json({ results: cached, source: 'cache' });

  try {
    const raw = await angelOne.searchScrip(q);
    const results = raw.slice(0, parseInt(limit)).map(i => ({
      symbol: i.symbol || i.tradingsymbol || '',
      name: i.name || '',
      exchange: i.exch_seg || i.exchange || 'NSE',
      token: i.token || '',
      sector: i.sector || '',
      isFO: i.exch_seg === 'NFO' || !!i.lotsize,
      series: i.instrumenttype || 'EQ',
    }));

    cache.set(cacheKey, results, TTL.SEARCH);
    res.json({ results, source: 'live' });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ── Single Quote ──────────────────────────────────────────────────────────────
/**
 * GET /api/quote/:symbol?exchange=NSE
 */
router.get('/quote/:symbol', async (req, res) => {
  const { symbol } = req.params;
  const { exchange = 'NSE' } = req.query;
  const cacheKey = `quote:${exchange}:${symbol}`;

  const cached = cache.get(cacheKey);
  if (cached) return res.json({ quote: cached, source: 'cache' });

  try {
    const quote = await angelOne.getQuote(symbol, exchange);
    cache.set(cacheKey, quote, TTL.QUOTE);
    res.json({ quote, source: 'live' });
  } catch (err) {
    res.status(404).json({ error: err.message });
  }
});

// ── Multi Quote (batch) ───────────────────────────────────────────────────────
/**
 * POST /api/quotes
 * Body: { symbols: [{ symbol, exchange }] }
 */
router.post('/quotes', async (req, res) => {
  const { symbols = [] } = req.body;
  if (!symbols.length) return res.json({ quotes: [] });
  if (symbols.length > 50) return res.status(400).json({ error: 'Max 50 symbols per request' });

  // Split by exchange
  const byExchange = {};
  const results = {};
  const uncached = [];

  // Check cache first
  symbols.forEach(({ symbol, exchange = 'NSE' }) => {
    const key = `quote:${exchange}:${symbol}`;
    const cached = cache.get(key);
    if (cached) {
      results[`${exchange}:${symbol}`] = cached;
    } else {
      uncached.push({ symbol, exchange });
      if (!byExchange[exchange]) byExchange[exchange] = [];
      const inst = angelOne.findInstrument(symbol, exchange);
      if (inst) byExchange[exchange].push(inst.token);
    }
  });

  // Batch fetch uncached
  try {
    for (const [exchange, tokens] of Object.entries(byExchange)) {
      if (!tokens.length) continue;
      const quotes = await angelOne.getMultiQuote(tokens, exchange);
      quotes.forEach(q => {
        const key = `quote:${exchange}:${q.symbol}`;
        cache.set(key, q, TTL.QUOTE);
        results[`${exchange}:${q.symbol}`] = q;
      });
    }
  } catch (err) {
    console.error('[Routes] Multi-quote error:', err.message);
  }

  res.json({ quotes: results, cached: symbols.length - uncached.length, live: uncached.length });
});

// ── Candles / OHLCV ───────────────────────────────────────────────────────────
/**
 * GET /api/candles/:symbol?exchange=NSE&interval=ONE_DAY&from=2024-01-01&to=2024-12-31
 *
 * Valid intervals: ONE_MINUTE | THREE_MINUTE | FIVE_MINUTE | TEN_MINUTE |
 *                  FIFTEEN_MINUTE | THIRTY_MINUTE | ONE_HOUR | ONE_DAY
 */
router.get('/candles/:symbol', async (req, res) => {
  const { symbol } = req.params;
  const { exchange = 'NSE', interval = 'ONE_DAY', from, to } = req.query;

  const VALID_INTERVALS = [
    'ONE_MINUTE','THREE_MINUTE','FIVE_MINUTE','TEN_MINUTE',
    'FIFTEEN_MINUTE','THIRTY_MINUTE','ONE_HOUR','ONE_DAY'
  ];
  if (!VALID_INTERVALS.includes(interval)) {
    return res.status(400).json({ error: `Invalid interval. Use: ${VALID_INTERVALS.join(', ')}` });
  }

  const now = new Date();
  const toDate = to ? new Date(to) : now;
  const fromDate = from ? new Date(from) : (() => {
    const d = new Date(now);
    const lookback = {
      ONE_MINUTE: 6*60*60*1000, THREE_MINUTE: 12*60*60*1000,
      FIVE_MINUTE: 5*86400000,  TEN_MINUTE: 7*86400000,
      FIFTEEN_MINUTE: 10*86400000, THIRTY_MINUTE: 20*86400000,
      ONE_HOUR: 30*86400000,    ONE_DAY: 365*86400000,
    };
    d.setTime(d.getTime() - (lookback[interval] || 30*86400000));
    return d;
  })();

  const cacheKey = `candles:${exchange}:${symbol}:${interval}:${fromDate.toDateString()}`;
  const cached = cache.get(cacheKey);
  if (cached) return res.json({ candles: cached, source: 'cache' });

  try {
    const candles = await angelOne.getCandles({ symbol, exchange, interval, from: fromDate, to: toDate });
    cache.set(cacheKey, candles, TTL.CANDLE);
    res.json({ candles, symbol, exchange, interval, source: 'live' });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ── Indices ───────────────────────────────────────────────────────────────────
/**
 * GET /api/indices
 * Returns Nifty 50, BankNifty, FinNifty, Sensex, Midcap
 */
router.get('/indices', async (req, res) => {
  const cacheKey = 'indices:all';
  const cached = cache.get(cacheKey);
  if (cached) return res.json({ indices: cached, source: 'cache' });

  try {
    const indices = await angelOne.getIndices();
    cache.set(cacheKey, indices, TTL.INDICES);
    res.json({ indices, source: 'live' });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ── F&O Options Chain ─────────────────────────────────────────────────────────
/**
 * GET /api/fo/chain/:underlying?expiry=28-Mar-2024
 * underlying: NIFTY | BANKNIFTY | FINNIFTY
 */
router.get('/fo/chain/:underlying', async (req, res) => {
  const { underlying } = req.params;
  const { expiry } = req.query;

  const VALID = ['NIFTY', 'BANKNIFTY', 'FINNIFTY'];
  if (!VALID.includes(underlying.toUpperCase())) {
    return res.status(400).json({ error: `Invalid underlying. Use: ${VALID.join(', ')}` });
  }

  const cacheKey = `fo:chain:${underlying}:${expiry || 'latest'}`;
  const cached = cache.get(cacheKey);
  if (cached) return res.json({ ...cached, source: 'cache' });

  try {
    const chain = await angelOne.getOptionsChain(underlying.toUpperCase(), expiry);

    // Calculate derived metrics
    const totalCallOI = chain.calls.reduce((s, c) => s + c.oi, 0);
    const totalPutOI  = chain.puts.reduce((s, p) => s + p.oi, 0);
    const pcr = totalCallOI ? (totalPutOI / totalCallOI).toFixed(2) : '0';

    // Max pain
    const allStrikes = [...new Set([...chain.calls, ...chain.puts].map(o => o.strike))].sort((a,b)=>a-b);
    let maxPainStrike = allStrikes[0];
    let maxPainLoss = 0;
    allStrikes.forEach(s => {
      const callLoss = chain.calls.filter(c => c.strike > s).reduce((t, c) => t + c.oi * (c.strike - s), 0);
      const putLoss  = chain.puts.filter(p => p.strike < s).reduce((t, p) => t + p.oi * (s - p.strike), 0);
      const total = callLoss + putLoss;
      if (total > maxPainLoss) { maxPainLoss = total; maxPainStrike = s; }
    });

    const result = {
      ...chain,
      metrics: { totalCallOI, totalPutOI, pcr, maxPain: maxPainStrike },
    };

    cache.set(cacheKey, result, TTL.FO);
    res.json({ ...result, source: 'live' });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ── F&O Expiries ──────────────────────────────────────────────────────────────
/**
 * GET /api/fo/expiries/:underlying
 */
router.get('/fo/expiries/:underlying', async (req, res) => {
  const { underlying } = req.params;
  const cacheKey = `fo:expiries:${underlying}`;
  const cached = cache.get(cacheKey);
  if (cached) return res.json({ expiries: cached });

  const underlyingMap = { NIFTY: 'NIFTY', BANKNIFTY: 'BANKNIFTY', FINNIFTY: 'NIFTY FIN SERVICE' };
  const uName = underlyingMap[underlying.toUpperCase()];

  const expiries = [...new Set(
    angelOne.instruments
      .filter(i => i.exch_seg === 'NFO' && i.name === uName && i.instrumenttype === 'OPTIDX')
      .map(i => i.expiry)
  )].sort();

  cache.set(cacheKey, expiries, TTL.STATIC);
  res.json({ expiries });
});

// ── Instrument Info ────────────────────────────────────────────────────────────
/**
 * GET /api/instrument/:symbol?exchange=NSE
 */
router.get('/instrument/:symbol', (req, res) => {
  const { symbol } = req.params;
  const { exchange = 'NSE' } = req.query;
  const inst = angelOne.findInstrument(symbol, exchange);
  if (!inst) return res.status(404).json({ error: 'Instrument not found' });
  res.json({ instrument: inst });
});

export default router;
