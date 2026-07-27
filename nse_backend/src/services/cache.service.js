import NodeCache from 'node-cache';

class CacheService {
  constructor() {
    this.store = new NodeCache({ useClones: false });
    this.stats = { hits: 0, misses: 0, sets: 0 };
  }

  get(key) {
    const val = this.store.get(key);
    if (val !== undefined) {
      this.stats.hits++;
      return val;
    }
    this.stats.misses++;
    return null;
  }

  set(key, value, ttlSeconds) {
    this.stats.sets++;
    this.store.set(key, value, ttlSeconds);
  }

  del(key) { this.store.del(key); }

  // Get-or-fetch pattern
  async getOrFetch(key, ttlSeconds, fetchFn) {
    const cached = this.get(key);
    if (cached !== null) return cached;
    const fresh = await fetchFn();
    if (fresh !== null && fresh !== undefined) {
      this.set(key, fresh, ttlSeconds);
    }
    return fresh;
  }

  getStats() {
    return {
      ...this.stats,
      keys: this.store.keys().length,
      hitRate: this.stats.hits + this.stats.misses > 0
        ? ((this.stats.hits / (this.stats.hits + this.stats.misses)) * 100).toFixed(1) + '%'
        : '0%',
    };
  }

  flush() { this.store.flushAll(); }
}

export const cache = new CacheService();

// TTL constants (seconds)
export const TTL = {
  QUOTE:       parseInt(process.env.CACHE_TTL_QUOTE)       || 5,
  CANDLE:      parseInt(process.env.CACHE_TTL_CANDLE)      || 300,
  INSTRUMENTS: parseInt(process.env.CACHE_TTL_INSTRUMENTS) || 86400,
  INDICES:     parseInt(process.env.CACHE_TTL_INDICES)     || 5,
  FO:          parseInt(process.env.CACHE_TTL_FO)          || 10,
  SEARCH:      60,
  STATIC:      3600,
};
