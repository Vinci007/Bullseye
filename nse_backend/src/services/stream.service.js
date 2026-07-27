import { WebSocket, WebSocketServer } from 'ws';
import { angelOne } from './angelone.service.js';
import { cache, TTL } from './cache.service.js';

export class StreamService {
  constructor(httpServer) {
    this.wss = new WebSocketServer({ server: httpServer, path: '/ws' });
    this.angelWs = null;
    this.subscriptions = new Map(); // token -> Set<clientWs>
    this.clients = new Set();
    this.reconnectTimer = null;
    this._setup();
  }

  _setup() {
    this.wss.on('connection', (ws, req) => {
      console.log(`[WS] Client connected from ${req.socket.remoteAddress}`);
      this.clients.add(ws);

      ws.on('message', data => {
        try {
          const msg = JSON.parse(data);
          this._handleClientMsg(ws, msg);
        } catch (e) {
          ws.send(JSON.stringify({ type: 'error', message: 'Invalid JSON' }));
        }
      });

      ws.on('close', () => {
        this.clients.delete(ws);
        // Remove this client from all subscriptions
        this.subscriptions.forEach((clients, token) => {
          clients.delete(ws);
          if (clients.size === 0) {
            this.subscriptions.delete(token);
            this._unsubscribeAngel([token]);
          }
        });
        console.log('[WS] Client disconnected');
      });

      ws.on('error', err => console.error('[WS] Client error:', err.message));

      // Send welcome + market status
      ws.send(JSON.stringify({
        type: 'connected',
        message: 'NSE·BSE Markets live feed',
        serverTime: new Date().toISOString(),
      }));
    });

    this._connectAngel();
  }

  _handleClientMsg(ws, msg) {
    switch (msg.type) {
      case 'subscribe':
        this._subscribeTokens(ws, msg.tokens || [], msg.exchange || 'NSE');
        break;
      case 'unsubscribe':
        this._unsubscribeTokens(ws, msg.tokens || []);
        break;
      case 'ping':
        ws.send(JSON.stringify({ type: 'pong', t: Date.now() }));
        break;
      default:
        ws.send(JSON.stringify({ type: 'error', message: `Unknown type: ${msg.type}` }));
    }
  }

  _subscribeTokens(ws, tokens, exchange) {
    tokens.forEach(token => {
      if (!this.subscriptions.has(token)) {
        this.subscriptions.set(token, new Set());
      }
      this.subscriptions.get(token).add(ws);
    });

    // Subscribe on Angel One WebSocket
    if (this.angelWs?.readyState === WebSocket.OPEN && tokens.length) {
      this._sendAngelSubscribe(tokens, exchange);
    }

    ws.send(JSON.stringify({ type: 'subscribed', tokens, exchange }));
  }

  _unsubscribeTokens(ws, tokens) {
    tokens.forEach(token => {
      this.subscriptions.get(token)?.delete(ws);
    });
  }

  _sendAngelSubscribe(tokens, exchange = 'NSE') {
    if (!this.angelWs || this.angelWs.readyState !== WebSocket.OPEN) return;
    const exchangeMap = { NSE: 1, BSE: 3, NFO: 2, MCX: 5 };
    const payload = {
      action: 1, // 1 = subscribe
      params: {
        mode: 3, // 3 = full mode (LTP + depth)
        tokenList: [{
          exchangeType: exchangeMap[exchange] || 1,
          tokens,
        }]
      }
    };
    this.angelWs.send(JSON.stringify(payload));
  }

  _unsubscribeAngel(tokens) {
    if (!this.angelWs || this.angelWs.readyState !== WebSocket.OPEN) return;
    this.angelWs.send(JSON.stringify({
      action: 0, // 0 = unsubscribe
      params: { mode: 3, tokenList: [{ exchangeType: 1, tokens }] }
    }));
  }

  async _connectAngel() {
    if (!angelOne.isAuthenticated) {
      console.log('[Stream] Waiting for auth before WebSocket...');
      setTimeout(() => this._connectAngel(), 5000);
      return;
    }

    const wsUrl = `wss://smartapisocket.angelone.in/smart-stream`;
    console.log('[Stream] Connecting to Angel One WebSocket...');

    this.angelWs = new WebSocket(wsUrl, {
      headers: {
        Authorization: `Bearer ${angelOne.jwtToken}`,
        'x-auth-token': angelOne.jwtToken,
        'feed-token': angelOne.feedTokenValue,
        'x-client-code': process.env.ANGEL_CLIENT_ID,
        'x-feed-token': angelOne.feedTokenValue,
      }
    });

    this.angelWs.on('open', () => {
      console.log('[Stream] ✅ Angel One WebSocket connected');
      clearTimeout(this.reconnectTimer);
      // Re-subscribe all active subscriptions
      if (this.subscriptions.size > 0) {
        const tokens = [...this.subscriptions.keys()];
        this._sendAngelSubscribe(tokens);
      }
    });

    this.angelWs.on('message', data => {
      try {
        // Angel One sends binary heartbeat + JSON ticks
        if (data instanceof Buffer) {
          // Heartbeat ping
          if (data.length < 5) return;
          const tick = this._parseBinaryTick(data);
          if (tick) this._broadcast(tick);
        } else {
          const msg = JSON.parse(data);
          if (msg.type === 'heartbeat') return;
          this._broadcast(msg);
        }
      } catch (e) {
        // Non-critical parse errors
      }
    });

    this.angelWs.on('error', err => {
      console.error('[Stream] Angel WS error:', err.message);
    });

    this.angelWs.on('close', (code, reason) => {
      console.warn(`[Stream] Angel WS closed: ${code} ${reason}`);
      this.reconnectTimer = setTimeout(() => this._connectAngel(), 5000);
    });

    // Keep-alive ping every 30s
    setInterval(() => {
      if (this.angelWs?.readyState === WebSocket.OPEN) {
        this.angelWs.send(JSON.stringify({ heartbeat: 'ping' }));
      }
    }, 30000);
  }

  _parseBinaryTick(buf) {
    // Angel One binary tick format:
    // Mode 3 (Full): 51 bytes
    // [0] subscription mode, [1-2] exchange type, [3-27] token, [28-35] sequence, etc.
    try {
      if (buf.length < 51) return null;
      const token = buf.toString('utf8', 3, 28).replace(/\0/g, '').trim();
      const ltp = buf.readInt32BE(43) / 100;
      const close = buf.readInt32BE(35) / 100;
      const change = ltp - close;
      const changePct = close ? (change / close) * 100 : 0;

      return {
        type: 'tick',
        token,
        ltp,
        change,
        changePct,
        timestamp: Date.now(),
      };
    } catch {
      return null;
    }
  }

  _broadcast(tick) {
    if (!tick?.token) return;

    // Update cache
    const cacheKey = `tick:${tick.token}`;
    cache.set(cacheKey, tick, TTL.QUOTE);

    // Send to all subscribed clients
    const clients = this.subscriptions.get(tick.token);
    if (!clients?.size) return;

    const msg = JSON.stringify({ type: 'tick', data: tick });
    clients.forEach(ws => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(msg);
      }
    });
  }

  broadcastAll(msg) {
    const data = JSON.stringify(msg);
    this.clients.forEach(ws => {
      if (ws.readyState === WebSocket.OPEN) ws.send(data);
    });
  }

  get stats() {
    return {
      connectedClients: this.clients.size,
      subscribedTokens: this.subscriptions.size,
      angelWsState: this.angelWs?.readyState ?? -1,
    };
  }
}
