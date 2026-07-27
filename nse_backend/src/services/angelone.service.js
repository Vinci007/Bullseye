import axios from 'axios';
import * as OTPAuth from 'totp-generator';

const BASE_URL = 'https://apiconnect.angelbroking.com';
const INSTRUMENT_URL = 'https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json';

export class AngelOneService {
  constructor() {
    this.jwtToken = null;
    this.refreshToken = null;
    this.feedToken = null;
    this.tokenExpiry = null;
    this.instruments = [];
    this.instrumentIndex = {}; // symbol -> instrument lookup

    this.client = axios.create({
      baseURL: BASE_URL,
      timeout: 10000,
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'X-UserType': 'USER',
        'X-SourceID': 'WEB',
        'X-ClientLocalIP': '192.168.1.1',
        'X-ClientPublicIP': '106.193.147.98',
        'X-MACAddress': 'AA:BB:CC:DD:EE:FF',
        'X-PrivateKey': process.env.ANGEL_API_KEY,
      }
    });

    // Auto-refresh token interceptor
    this.client.interceptors.response.use(
      res => res,
      async err => {
        if (err.response?.status === 401 && !err.config._retry) {
          err.config._retry = true;
          await this.refreshSession();
          err.config.headers['Authorization'] = `Bearer ${this.jwtToken}`;
          return this.client(err.config);
        }
        return Promise.reject(err);
      }
    );
  }

  // ── Auth ────────────────────────────────────────────────────────────────────

  async generateTOTP() {
    try {
      const { TOTP } = await import('totp-generator');
      const result = await TOTP.generate(process.env.ANGEL_TOTP_SECRET);
      return result.otp;
    } catch (e) {
      console.warn('[Auth] TOTP generation failed:', e.message);
      return '000000';
    }
  }

  async login() {
    try {
      const totp = await this.generateTOTP();
      console.log('[Auth] Attempting Angel One login...');

      const res = await this.client.post('/rest/auth/angelbroking/user/v1/loginByPassword', {
        clientcode: process.env.ANGEL_CLIENT_ID,
        password: process.env.ANGEL_MPIN,
        totp,
      });

      if (res.data?.status === true) {
        const { jwtToken, refreshToken, feedToken } = res.data.data;
        this.jwtToken = jwtToken;
        this.refreshToken = refreshToken;
        this.feedToken = feedToken;
        this.tokenExpiry = Date.now() + 23 * 60 * 60 * 1000; // ~23 hours
        this.client.defaults.headers['Authorization'] = `Bearer ${jwtToken}`;
        console.log('[Auth] ✅ Angel One login successful');
        return true;
      }

      console.error('[Auth] Login failed:', res.data?.message);
      return false;
    } catch (err) {
      console.error('[Auth] Login error:', err.response?.data || err.message);
      return false;
    }
  }

  async refreshSession() {
    try {
      const res = await this.client.post('/rest/auth/angelbroking/jwt/v1/generateTokens', {
        refreshToken: this.refreshToken
      });
      if (res.data?.status === true) {
        this.jwtToken = res.data.data.jwtToken;
        this.refreshToken = res.data.data.refreshToken;
        this.client.defaults.headers['Authorization'] = `Bearer ${this.jwtToken}`;
        console.log('[Auth] Token refreshed');
        return true;
      }
    } catch (err) {
      console.warn('[Auth] Refresh failed, re-logging...');
      return this.login();
    }
  }

  async ensureAuth() {
    if (!this.jwtToken || Date.now() > this.tokenExpiry) {
      return this.login();
    }
    return true;
  }

  // ── Instrument Master ────────────────────────────────────────────────────────

  async loadInstruments() {
    try {
      console.log('[Instruments] Fetching instrument master...');
      const res = await axios.get(INSTRUMENT_URL, { timeout: 30000 });
      const all = Array.isArray(res.data) ? res.data : JSON.parse(res.data);

      // Filter to equity + F&O on NSE/BSE
      this.instruments = all.filter(i =>
        ['NSE', 'BSE', 'NFO', 'BFO'].includes(i.exch_seg)
      );

      // Build lookup index
      this.instrumentIndex = {};
      this.instruments.forEach(i => {
        const key = `${i.exch_seg}:${i.symbol}`;
        this.instrumentIndex[key] = i;
        // Also index by token
        this.instrumentIndex[`token:${i.token}`] = i;
      });

      console.log(`[Instruments] ✅ Loaded ${this.instruments.length} instruments`);
      return this.instruments;
    } catch (err) {
      console.error('[Instruments] Load failed:', err.message);
      return [];
    }
  }

  findInstrument(symbol, exchange = 'NSE') {
    // Try exact match
    const direct = this.instrumentIndex[`${exchange}:${symbol}`];
    if (direct) return direct;

    // Fuzzy search
    return this.instruments.find(i =>
      i.symbol === symbol && i.exch_seg === exchange
    ) || null;
  }

  searchInstruments(query, limit = 20) {
    const q = query.toUpperCase();
    const results = this.instruments
      .filter(i =>
        (i.exch_seg === 'NSE' || i.exch_seg === 'BSE') &&
        (i.symbol.startsWith(q) || i.name?.toUpperCase().includes(q)) &&
        i.instrumenttype !== 'AMXIDX'
      )
      .slice(0, limit);
    return results;
  }

  // ── Live Quotes ──────────────────────────────────────────────────────────────

  async getQuote(symbol, exchange = 'NSE') {
    await this.ensureAuth();
    const inst = this.findInstrument(symbol, exchange);
    if (!inst) throw new Error(`Instrument not found: ${symbol} on ${exchange}`);

    try {
      const res = await this.client.post('/rest/secure/angelbroking/market/v1/quote/', {
        mode: 'FULL',
        exchangeTokens: { [exchange]: [inst.token] }
      });

      if (res.data?.status === true) {
        const raw = res.data.data?.fetched?.[0];
        if (!raw) throw new Error('Empty quote response');
        return this._mapQuote(raw, inst);
      }
      throw new Error(res.data?.message || 'Quote fetch failed');
    } catch (err) {
      throw new Error(`Quote error [${symbol}]: ${err.message}`);
    }
  }

  async getMultiQuote(tokens, exchange = 'NSE') {
    await this.ensureAuth();
    try {
      const res = await this.client.post('/rest/secure/angelbroking/market/v1/quote/', {
        mode: 'LTP',
        exchangeTokens: { [exchange]: tokens }
      });
      if (res.data?.status === true) {
        return (res.data.data?.fetched || []).map(raw => {
          const inst = this.instrumentIndex[`token:${raw.symbolToken}`];
          return this._mapQuote(raw, inst);
        });
      }
      return [];
    } catch (err) {
      console.error('[Quote] Multi-quote error:', err.message);
      return [];
    }
  }

  _mapQuote(raw, inst) {
    const ltp = parseFloat(raw.ltp) || 0;
    const close = parseFloat(raw.close) || ltp;
    const change = ltp - close;
    const changePct = close ? (change / close) * 100 : 0;

    return {
      symbol: raw.tradingsymbol || inst?.symbol || '',
      name: inst?.name || raw.tradingsymbol || '',
      exchange: raw.exchange || inst?.exch_seg || 'NSE',
      token: raw.symbolToken || inst?.token || '',
      ltp,
      open: parseFloat(raw.open) || 0,
      high: parseFloat(raw.high) || 0,
      low: parseFloat(raw.low) || 0,
      close,
      change: parseFloat(raw.netchange) || change,
      changePct: parseFloat(raw.percentchange) || changePct,
      volume: parseInt(raw.tradeVolume) || 0,
      avgPrice: parseFloat(raw.averagetradedprice) || 0,
      buyQty: parseInt(raw.totalbuyquan) || 0,
      sellQty: parseInt(raw.totalsellquan) || 0,
      upperCircuit: parseFloat(raw.uppercircuit) || 0,
      lowerCircuit: parseFloat(raw.lowercircuit) || 0,
      week52High: parseFloat(raw['52weekhigh']) || 0,
      week52Low: parseFloat(raw['52weeklow']) || 0,
      depth: raw.depth || null,
      updatedAt: new Date().toISOString(),
    };
  }

  // ── Candle / OHLCV Data ──────────────────────────────────────────────────────

  async getCandles({ symbol, exchange = 'NSE', interval = 'ONE_DAY', from, to }) {
    await this.ensureAuth();
    const inst = this.findInstrument(symbol, exchange);
    if (!inst) throw new Error(`Instrument not found: ${symbol}`);

    const fmt = d => {
      const dt = new Date(d);
      return `${dt.getFullYear()}-${String(dt.getMonth()+1).padStart(2,'0')}-${String(dt.getDate()).padStart(2,'0')} ${String(dt.getHours()).padStart(2,'0')}:${String(dt.getMinutes()).padStart(2,'0')}`;
    };

    try {
      const res = await this.client.post('/rest/secure/angelbroking/historical/v1/getCandleData', {
        exchange,
        symboltoken: inst.token,
        interval,
        fromdate: fmt(from),
        todate: fmt(to),
      });

      if (res.data?.status === true) {
        return (res.data.data || []).map(c => ({
          date: c[0],
          open: parseFloat(c[1]),
          high: parseFloat(c[2]),
          low: parseFloat(c[3]),
          close: parseFloat(c[4]),
          volume: parseInt(c[5]),
        }));
      }
      throw new Error(res.data?.message || 'Candle fetch failed');
    } catch (err) {
      throw new Error(`Candle error [${symbol}/${interval}]: ${err.message}`);
    }
  }

  // ── Indices ──────────────────────────────────────────────────────────────────

  // Static token map for major indices
  static INDEX_TOKENS = {
    'NIFTY 50':    { token: '26000', exchange: 'NSE' },
    'BANKNIFTY':   { token: '26009', exchange: 'NSE' },
    'FINNIFTY':    { token: '26037', exchange: 'NSE' },
    'MIDCPNIFTY':  { token: '26013', exchange: 'NSE' },
    'SENSEX':      { token: '1',     exchange: 'BSE' },
    'BANKEX':      { token: '12',    exchange: 'BSE' },
  };

  async getIndices() {
    await this.ensureAuth();
    const entries = Object.entries(AngelOneService.INDEX_TOKENS);

    // Group by exchange for batch request
    const nseTokens = entries.filter(([,v]) => v.exchange === 'NSE').map(([,v]) => v.token);
    const bseTokens = entries.filter(([,v]) => v.exchange === 'BSE').map(([,v]) => v.token);

    try {
      const requests = [];
      if (nseTokens.length) requests.push(
        this.client.post('/rest/secure/angelbroking/market/v1/quote/', {
          mode: 'LTP',
          exchangeTokens: { NSE: nseTokens }
        })
      );
      if (bseTokens.length) requests.push(
        this.client.post('/rest/secure/angelbroking/market/v1/quote/', {
          mode: 'LTP',
          exchangeTokens: { BSE: bseTokens }
        })
      );

      const responses = await Promise.allSettled(requests);
      const results = [];

      responses.forEach(r => {
        if (r.status === 'fulfilled' && r.value.data?.status === true) {
          const fetched = r.value.data.data?.fetched || [];
          fetched.forEach(raw => {
            const name = Object.entries(AngelOneService.INDEX_TOKENS)
              .find(([,v]) => v.token === raw.symbolToken)?.[0] || raw.tradingsymbol;
            const ltp = parseFloat(raw.ltp) || 0;
            const close = parseFloat(raw.close) || ltp;
            results.push({
              name,
              value: ltp,
              change: ltp - close,
              changePct: close ? ((ltp - close) / close) * 100 : 0,
              high: parseFloat(raw.high) || 0,
              low: parseFloat(raw.low) || 0,
              updatedAt: new Date().toISOString(),
            });
          });
        }
      });

      return results;
    } catch (err) {
      console.error('[Indices] Error:', err.message);
      return [];
    }
  }

  // ── F&O Options Chain ────────────────────────────────────────────────────────

  async getOptionsChain(underlying, expiry) {
    await this.ensureAuth();

    // Find all option strikes for this underlying + expiry in instrument master
    const underlyingMap = { NIFTY: 'NIFTY', BANKNIFTY: 'BANKNIFTY', FINNIFTY: 'NIFTY FIN SERVICE' };
    const uName = underlyingMap[underlying] || underlying;

    const optionInstruments = this.instruments.filter(i =>
      i.exch_seg === 'NFO' &&
      i.name === uName &&
      i.instrumenttype === 'OPTIDX' &&
      (!expiry || i.expiry === expiry)
    );

    if (!optionInstruments.length) {
      return { calls: [], puts: [], expiries: this._getExpiries(underlying) };
    }

    // Get expiry dates available
    const expiries = [...new Set(optionInstruments.map(i => i.expiry))].sort();

    // Use first expiry if none specified
    const targetExpiry = expiry || expiries[0];
    const tokens = optionInstruments
      .filter(i => i.expiry === targetExpiry)
      .map(i => i.token)
      .slice(0, 100); // Angel One allows max 50 tokens per request

    if (!tokens.length) return { calls: [], puts: [], expiries };

    try {
      const res = await this.client.post('/rest/secure/angelbroking/market/v1/quote/', {
        mode: 'FULL',
        exchangeTokens: { NFO: tokens }
      });

      if (res.data?.status === true) {
        const fetched = res.data.data?.fetched || [];
        const chain = fetched.map(raw => {
          const inst = this.instrumentIndex[`token:${raw.symbolToken}`];
          return {
            symbol: raw.tradingsymbol,
            strike: parseFloat(inst?.strike || 0) / 100,
            optionType: inst?.symbol?.includes('CE') ? 'CE' : 'PE',
            expiry: inst?.expiry || targetExpiry,
            ltp: parseFloat(raw.ltp) || 0,
            oi: parseInt(raw.opentradedqty) || 0,
            oiChange: parseInt(raw.netchangevalue) || 0,
            volume: parseInt(raw.tradeVolume) || 0,
            iv: 0, // Requires Black-Scholes calculation
            delta: 0,
            updatedAt: new Date().toISOString(),
          };
        });

        const calls = chain.filter(o => o.optionType === 'CE').sort((a,b) => a.strike - b.strike);
        const puts  = chain.filter(o => o.optionType === 'PE').sort((a,b) => a.strike - b.strike);

        return { calls, puts, expiries, underlying, expiry: targetExpiry };
      }
    } catch (err) {
      console.error('[F&O] Options chain error:', err.message);
    }

    return { calls: [], puts: [], expiries, underlying, expiry: targetExpiry };
  }

  _getExpiries(underlying) {
    // Generate upcoming Thursday expiries
    const dates = [];
    const now = new Date();
    for (let w = 0; w < 8; w++) {
      const d = new Date(now);
      const daysToThu = ((4 - d.getDay()) + 7) % 7 || 7;
      d.setDate(d.getDate() + daysToThu + w * 7);
      dates.push(d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' }));
    }
    return dates;
  }

  // ── Search ───────────────────────────────────────────────────────────────────

  async searchScrip(query) {
    await this.ensureAuth();
    try {
      // Use live API for precise matching
      const res = await this.client.post('/rest/secure/angelbroking/order/v1/searchScrip', {
        exchange: 'NSE',
        searchscrip: query,
      });
      if (res.data?.status === true) return res.data.data || [];
    } catch (err) {
      console.warn('[Search] API search failed, using local:', err.message);
    }
    // Fallback to local instrument master search
    return this.searchInstruments(query);
  }

  get isAuthenticated() { return !!this.jwtToken; }
  get feedTokenValue() { return this.feedToken; }
}

// Singleton
export const angelOne = new AngelOneService();
