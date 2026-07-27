# NSE·BSE AI Service

Python FastAPI service providing four real AI features:
- **Technical Indicators** — RSI, MACD, Bollinger Bands, EMA, ATR, Stochastic
- **Price Forecasting** — Facebook Prophet + LSTM confidence scoring  
- **News Sentiment** — FinBERT (ProsusAI/finbert) on live RSS feeds
- **F&O Signals** — PCR analysis, OI buildup, Max Pain, IV skew, unusual activity

---

## Quick Start

```bash
cd nse_ai

# Create virtual environment
python -m venv venv
source venv/bin/activate      # Linux/Mac
venv\Scripts\activate         # Windows

# Install dependencies
pip install -r requirements.txt

# Configure
cp .env.example .env
# Edit: set NODE_BACKEND_URL to your Node.js backend

# Run
python main.py
# or: uvicorn main:app --reload --port 8000
```

Service starts at **http://localhost:8000**

---

## Environment Variables

```env
NODE_BACKEND_URL=http://localhost:3001   # Node.js backend URL
AI_PORT=8000
```

Add to Node.js `.env`:
```env
AI_SERVICE_URL=http://localhost:8000
```

And register the AI router in `src/index.js`:
```javascript
import aiRoutes from './routes/ai.routes.js';
app.use('/api/ai', aiRoutes);
```

---

## API Endpoints

### Full Analysis (recommended)
```
GET /api/ai/analyse/RELIANCE?exchange=NSE
```
Returns blended score + all four AI modules in one call. Cached 5 minutes.

**Response:**
```json
{
  "symbol": "RELIANCE",
  "blended_score": 68.4,
  "overall_signal": "BUY",
  "current_price": 2847.50,
  "indicators": {
    "composite_score": 71.2,
    "overall_signal": "BUY",
    "signals": [
      { "name": "RSI (14)", "value": 58.4, "signal": "BUY", "strength": 0.6, "description": "..." },
      { "name": "MACD (12,26,9)", "value": "+2.341", "signal": "BUY", "strength": 0.9, "description": "MACD bullish crossover" },
      ...
    ],
    "support_levels": [2798.0, 2751.0, 2704.0],
    "resistance_levels": [2891.0, 2938.0, 2985.0],
    "pivot": 2844.5
  },
  "forecast": [
    { "period": "1 Week",   "target_price": 2891.0, "change_pct": 1.52, "confidence": 0.88, "model": "prophet" },
    { "period": "1 Month",  "target_price": 2960.0, "change_pct": 3.95, "confidence": 0.74, "model": "prophet" },
    { "period": "3 Months", "target_price": 3080.0, "change_pct": 8.17, "confidence": 0.61, "model": "prophet" }
  ],
  "sentiment": {
    "overall_score": 0.34,
    "overall_label": "BULLISH",
    "positive_count": 4,
    "negative_count": 1,
    "model_used": "finbert",
    "articles": [
      { "title": "Reliance Q3 beats...", "source": "ET Markets", "sentiment": "POSITIVE", "sentiment_score": 0.87 }
    ]
  }
}
```

### Indicators Only
```
GET /api/ai/indicators/TCS
```

### Forecast Only
```
GET /api/ai/forecast/INFY
```

### News Sentiment
```
GET /api/ai/sentiment/HDFCBANK
```

### F&O AI Signals
```
GET /api/ai/fo/NIFTY?expiry=28-Mar-2024
```

---

## Models Used

| Feature | Model | Size | First Load |
|---------|-------|------|------------|
| Price forecast | Facebook Prophet | ~5MB | Fast |
| LSTM confidence | PyTorch (custom) | Trains live | ~5s |
| Indicators | Pure NumPy/Pandas | — | Instant |
| News sentiment | ProsusAI/finbert | ~440MB | ~30s download once |
| Lexicon fallback | Rule-based | — | Instant |

### FinBERT Note
On first request to `/ai/sentiment`, FinBERT downloads ~440MB from HuggingFace. 
Subsequent requests use the cached model. Set `TRANSFORMERS_CACHE` env var to control location.

```env
TRANSFORMERS_CACHE=/path/to/model/cache
```

---

## Architecture

```
Frontend (PWA)
      │
      ▼
Node.js Backend (:3001)
      │  GET /api/ai/analyse/RELIANCE
      ▼
Python AI Service (:8000)
      ├── indicators.py   — RSI/MACD/BB/EMA from candle data
      ├── forecasting.py  — Prophet + LSTM price forecast
      ├── sentiment.py    — FinBERT on RSS news feeds
      └── fo_signals.py   — PCR/OI/MaxPain/IV analysis
```

---

## Fallback Strategy

Every module has a fallback if heavy dependencies aren't available:

| Module | Primary | Fallback |
|--------|---------|----------|
| Forecast | Prophet + LSTM | Ridge regression |
| Sentiment | FinBERT | Financial lexicon |
| Indicators | Full suite | Simplified (RSI + EMA only) |
| F&O | Full chain | PCR + Max Pain only |

The app never crashes — it degrades gracefully.

---

## Performance (typical)

| Endpoint | Cold | Cached |
|----------|------|--------|
| `/ai/indicators` | ~0.3s | ~1ms |
| `/ai/forecast` (Prophet) | ~2s | ~1ms |
| `/ai/sentiment` (FinBERT) | ~1.5s | ~1ms |
| `/ai/analyse` (all parallel) | ~2.5s | ~1ms |
| `/ai/fo` | ~0.5s | ~1ms |
