"""
NSE·BSE AI Service — FastAPI
Exposes all four AI features over HTTP so the Node.js backend can call them.

Endpoints:
  POST /ai/analyse          Full AI analysis (indicators + forecast + sentiment)
  POST /ai/indicators       Technical indicators only
  POST /ai/forecast         Price forecast only
  POST /ai/sentiment        News sentiment only
  POST /ai/fo               F&O signals from options chain
  GET  /health              Health check
"""

import asyncio
import os
from contextlib import asynccontextmanager
from typing import Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn

from services.indicators import TechnicalIndicators
from services.forecasting import ForecastService
from services.sentiment   import SentimentService
from services.fo_signals  import FOSignalEngine

load_dotenv()

# ── Singleton services (loaded once) ─────────────────────────────────────────
tech    = TechnicalIndicators()
forecast_svc = ForecastService()
sentiment_svc = SentimentService()
fo_engine = FOSignalEngine()

NODE_BACKEND = os.getenv('NODE_BACKEND_URL', 'http://localhost:3001')


@asynccontextmanager
async def lifespan(app: FastAPI):
    print('\n🤖 NSE·BSE AI Service starting...')
    print(f'   Prophet available: {forecast_svc._prophet_available}')
    print(f'   PyTorch available: {forecast_svc._torch_available}')
    print(f'   FinBERT will lazy-load on first sentiment request')
    print(f'   Node.js backend: {NODE_BACKEND}\n')
    yield
    print('[AI] Shutting down')


app = FastAPI(
    title='NSE·BSE AI Service',
    version='1.0.0',
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=['*'],
    allow_methods=['*'],
    allow_headers=['*'],
)

# ── Pydantic models ───────────────────────────────────────────────────────────

class CandleIn(BaseModel):
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: int = 0

class AnalyseRequest(BaseModel):
    symbol: str
    exchange: str = 'NSE'
    candles: Optional[list[CandleIn]] = None   # if None, fetched from Node backend
    company_name: str = ''
    forecast_periods: list[int] = [7, 30, 90]

class FORequest(BaseModel):
    chain_data: dict
    spot_price: float
    historical_iv: Optional[list[float]] = None

# ── Helpers ───────────────────────────────────────────────────────────────────

async def fetch_candles(symbol: str, exchange: str = 'NSE',
                        interval: str = 'ONE_DAY') -> list[dict]:
    """Fetch OHLCV from Node.js backend."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f'{NODE_BACKEND}/api/candles/{symbol}',
                params={'exchange': exchange, 'interval': interval},
            )
            data = resp.json()
            return data.get('candles', [])
    except Exception as e:
        raise HTTPException(502, f'Could not fetch candles from Node backend: {e}')

async def fetch_company_name(symbol: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f'{NODE_BACKEND}/api/instrument/{symbol}')
            data = resp.json()
            return data.get('instrument', {}).get('name', '')
    except Exception:
        return ''

# ── Routes ────────────────────────────────────────────────────────────────────

@app.get('/health')
def health():
    return {
        'status': 'ok',
        'prophet': forecast_svc._prophet_available,
        'pytorch': forecast_svc._torch_available,
        'finbert_loaded': sentiment_svc._loaded,
    }


@app.post('/ai/indicators')
async def get_indicators(req: AnalyseRequest):
    """Technical indicator analysis only."""
    candles = [c.model_dump() for c in req.candles] if req.candles else \
              await fetch_candles(req.symbol, req.exchange)

    if len(candles) < 26:
        raise HTTPException(422, f'Need ≥26 candles, got {len(candles)}')

    result = tech.analyse(req.symbol, candles)
    return {
        'symbol':           result.symbol,
        'composite_score':  result.composite_score,
        'overall_signal':   result.overall_signal,
        'signals': [
            {
                'name':        s.name,
                'value':       s.value,
                'signal':      s.signal,
                'strength':    s.strength,
                'description': s.description,
            }
            for s in result.signals
        ],
        'indicators':     result.indicators,
        'support_levels': result.support_levels,
        'resistance_levels': result.resistance_levels,
        'pivot':          result.pivot,
    }


@app.post('/ai/forecast')
async def get_forecast(req: AnalyseRequest):
    """Price forecast only."""
    candles = [c.model_dump() for c in req.candles] if req.candles else \
              await fetch_candles(req.symbol, req.exchange)

    if len(candles) < 30:
        raise HTTPException(422, f'Need ≥30 candles for forecasting, got {len(candles)}')

    forecasts = forecast_svc.forecast(req.symbol, candles, req.forecast_periods)
    return {
        'symbol': req.symbol,
        'current_price': candles[-1]['close'],
        'forecasts': [
            {
                'period':        f.period,
                'target_price':  f.target_price,
                'low_price':     f.low_price,
                'high_price':    f.high_price,
                'change_pct':    f.change_pct,
                'confidence':    f.confidence,
                'direction':     f.direction,
                'model':         f.model_used,
            }
            for f in forecasts
        ],
    }


@app.post('/ai/sentiment')
async def get_sentiment(req: AnalyseRequest):
    """News sentiment analysis only."""
    company = req.company_name or await fetch_company_name(req.symbol)
    result = await sentiment_svc.analyse(req.symbol, company)
    return {
        'symbol':          result.symbol,
        'overall_score':   result.overall_score,
        'overall_label':   result.overall_label,
        'news_count':      result.news_count,
        'positive_count':  result.positive_count,
        'negative_count':  result.negative_count,
        'neutral_count':   result.neutral_count,
        'model_used':      result.model_used,
        'articles': [
            {
                'title':           a.title,
                'source':          a.source,
                'url':             a.url,
                'published':       a.published,
                'sentiment':       a.sentiment,
                'sentiment_score': a.sentiment_score,
                'confidence':      a.confidence,
            }
            for a in result.articles
        ],
    }


@app.post('/ai/fo')
async def get_fo_signals(req: FORequest):
    """F&O options chain AI analysis."""
    result = fo_engine.analyse(req.chain_data, req.spot_price, req.historical_iv)
    return {
        'underlying':    result.underlying,
        'spot_price':    result.spot_price,
        'atm_strike':    result.atm_strike,
        'expiry':        result.expiry,
        'overall_bias':  result.overall_bias,
        'bias_score':    result.bias_score,
        'max_pain':      result.max_pain,
        'pcr':           result.pcr,
        'iv_rank':       result.iv_rank,
        'key_levels':    result.key_levels,
        'summary':       result.summary,
        'signals': [
            {
                'type':        s.type,
                'signal':      s.signal,
                'title':       s.title,
                'description': s.description,
                'strength':    s.strength,
                'value':       s.value,
            }
            for s in result.signals
        ],
    }


@app.post('/ai/analyse')
async def full_analyse(req: AnalyseRequest):
    """
    Full AI analysis in one call:
    Technical indicators + forecast + sentiment + composite score.
    Runs indicators & forecast in parallel, sentiment async.
    """
    # Fetch candles once
    candles = [c.model_dump() for c in req.candles] if req.candles else \
              await fetch_candles(req.symbol, req.exchange)

    company = req.company_name or await fetch_company_name(req.symbol)

    # Run all in parallel
    indicators_task = asyncio.get_event_loop().run_in_executor(
        None, tech.analyse, req.symbol, candles
    )
    forecast_task = asyncio.get_event_loop().run_in_executor(
        None, forecast_svc.forecast, req.symbol, candles, req.forecast_periods
    )
    sentiment_task = sentiment_svc.analyse(req.symbol, company)

    ind_result, fc_result, sent_result = await asyncio.gather(
        indicators_task, forecast_task, sentiment_task,
        return_exceptions=True,
    )

    # Handle partial failures gracefully
    indicators_data = None
    if not isinstance(ind_result, Exception):
        indicators_data = {
            'composite_score': ind_result.composite_score,
            'overall_signal':  ind_result.overall_signal,
            'signals': [
                {'name': s.name, 'value': s.value, 'signal': s.signal,
                 'strength': s.strength, 'description': s.description}
                for s in ind_result.signals
            ],
            'indicators':         ind_result.indicators,
            'support_levels':     ind_result.support_levels,
            'resistance_levels':  ind_result.resistance_levels,
            'pivot':              ind_result.pivot,
        }

    forecast_data = None
    if not isinstance(fc_result, Exception):
        forecast_data = [
            {'period': f.period, 'target_price': f.target_price,
             'low_price': f.low_price, 'high_price': f.high_price,
             'change_pct': f.change_pct, 'confidence': f.confidence,
             'direction': f.direction, 'model': f.model_used}
            for f in fc_result
        ]

    sentiment_data = None
    if not isinstance(sent_result, Exception):
        sentiment_data = {
            'overall_score':  sent_result.overall_score,
            'overall_label':  sent_result.overall_label,
            'positive_count': sent_result.positive_count,
            'negative_count': sent_result.negative_count,
            'model_used':     sent_result.model_used,
            'articles': [
                {'title': a.title, 'source': a.source, 'published': a.published,
                 'sentiment': a.sentiment, 'sentiment_score': a.sentiment_score}
                for a in (sent_result.articles or [])
            ],
        }

    # Blended AI score
    scores = []
    if indicators_data:
        scores.append(indicators_data['composite_score'])
    if sentiment_data:
        sent_score = (sentiment_data['overall_score'] + 1) / 2 * 100
        scores.append(sent_score)
    blended_score = round(sum(scores) / len(scores), 1) if scores else 50.0

    overall = (
        'STRONG BUY'  if blended_score >= 70 else
        'BUY'         if blended_score >= 57 else
        'STRONG SELL' if blended_score <= 30 else
        'SELL'        if blended_score <= 43 else
        'NEUTRAL'
    )

    return {
        'symbol':         req.symbol,
        'exchange':       req.exchange,
        'current_price':  candles[-1]['close'] if candles else 0,
        'blended_score':  blended_score,
        'overall_signal': overall,
        'indicators':     indicators_data,
        'forecast':       forecast_data,
        'sentiment':      sentiment_data,
        'candle_count':   len(candles),
    }


if __name__ == '__main__':
    port = int(os.getenv('AI_PORT', 8000))
    uvicorn.run('main:app', host='0.0.0.0', port=port, reload=True, workers=1)
