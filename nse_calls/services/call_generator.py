"""
Call Generator
Combines pattern detection + technical indicators + F&O data
to generate specific BUY/SELL calls with entry, target, SL.

Output mimics what a professional SEBI-registered analyst gives:
- Instrument (stock or option contract)
- Entry range
- Target(s) with percentage
- Stop Loss
- Confidence score
- Full reasoning
- Risk factors
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass, field
from typing import Optional
from datetime import datetime, timezone

from services.patterns import PatternEngine, Pattern


@dataclass
class Call:
    # Identity
    call_id: str
    generated_at: str
    symbol: str
    company_name: str
    exchange: str
    call_type: str          # EQUITY | FO_OPTION | FO_FUTURES

    # Direction
    direction: str          # BUY | SELL | BUY_PUT | SELL_CALL etc.

    # Prices
    current_price: float
    entry_low: float
    entry_high: float
    target1: float
    target2: Optional[float]
    stop_loss: float

    # For F&O options calls
    option_strike: Optional[float]
    option_type: Optional[str]   # CE | PE
    option_expiry: Optional[str]
    option_ltp: Optional[float]

    # Scoring
    confidence: float       # 0–100
    risk_reward: float      # e.g. 2.5 means 2.5x reward vs risk

    # Horizon
    horizon: str            # INTRADAY | SWING (2-5 days) | POSITIONAL (2-4 weeks)

    # Reasoning
    patterns_detected: list[str]
    key_reasons: list[str]
    risk_factors: list[str]

    # Tracking
    status: str = 'OPEN'    # OPEN | TARGET1_HIT | TARGET2_HIT | SL_HIT | EXPIRED
    outcome_pct: Optional[float] = None


class CallGenerator:
    CONFIDENCE_THRESHOLD = 75.0   # only generate calls above this

    def __init__(self):
        self.pattern_engine = PatternEngine()

    # ── Main entry ────────────────────────────────────────────────────────────

    def generate_equity_call(self,
                              symbol: str,
                              company_name: str,
                              candles: list[dict],
                              indicators: dict,
                              sentiment_score: float = 0.0) -> Optional[Call]:
        """Generate an equity BUY/SELL call for a stock."""
        if len(candles) < 26:
            return None

        df = self._to_df(candles)
        current_price = float(df['close'].iloc[-1])

        # Detect patterns
        patterns = self.pattern_engine.detect(df)
        if not patterns:
            return None

        # Score confluence
        bullish_score, bearish_score, reasons, risk_factors = \
            self._score_confluence(patterns, indicators, sentiment_score)

        # Decide direction
        if bullish_score >= self.CONFIDENCE_THRESHOLD:
            direction = 'BUY'
            confidence = bullish_score
            primary_pattern = next((p for p in patterns if p.type == 'BULLISH'), patterns[0])
        elif bearish_score >= self.CONFIDENCE_THRESHOLD:
            direction = 'SELL'
            confidence = bearish_score
            primary_pattern = next((p for p in patterns if p.type == 'BEARISH'), patterns[0])
        else:
            return None  # Not confident enough

        # Calculate levels
        atr = float(indicators.get('atr', current_price * 0.015))
        entry_low, entry_high, target1, target2, stop_loss = \
            self._calc_levels(current_price, direction, atr, primary_pattern)

        risk  = abs(current_price - stop_loss)
        reward = abs(target1 - current_price)
        rr    = round(reward / risk, 2) if risk > 0 else 1.0

        # Only send if RR is worth it
        if rr < 1.5:
            return None

        horizon = self._horizon(primary_pattern)
        call_id = f"{symbol}_{direction}_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M')}"

        return Call(
            call_id=call_id,
            generated_at=datetime.now(timezone.utc).isoformat(),
            symbol=symbol,
            company_name=company_name,
            exchange='NSE',
            call_type='EQUITY',
            direction=direction,
            current_price=current_price,
            entry_low=round(entry_low, 2),
            entry_high=round(entry_high, 2),
            target1=round(target1, 2),
            target2=round(target2, 2) if target2 else None,
            stop_loss=round(stop_loss, 2),
            option_strike=None, option_type=None,
            option_expiry=None, option_ltp=None,
            confidence=round(confidence, 1),
            risk_reward=rr,
            horizon=horizon,
            patterns_detected=[p.name for p in patterns[:4]],
            key_reasons=reasons[:5],
            risk_factors=risk_factors[:3],
        )

    def generate_fo_call(self,
                          underlying: str,
                          spot_price: float,
                          chain_data: dict,
                          indicators: dict,
                          fo_analysis: dict) -> Optional[Call]:
        """Generate an F&O options call for NIFTY/BANKNIFTY/stocks."""

        bias_score = fo_analysis.get('bias_score', 50)
        pcr        = fo_analysis.get('pcr', 1.0)
        max_pain   = fo_analysis.get('max_pain', spot_price)

        # Determine direction from F&O bias + technical confluence
        tech_score  = float(indicators.get('composite_score', 50))
        blended     = bias_score * 0.5 + tech_score * 0.5

        if blended >= self.CONFIDENCE_THRESHOLD:
            direction  = 'BUY_CALL'   # Buy CE
            opt_type   = 'CE'
            confidence = blended
        elif blended <= (100 - self.CONFIDENCE_THRESHOLD):
            direction  = 'BUY_PUT'    # Buy PE
            opt_type   = 'PE'
            confidence = 100 - blended
        else:
            return None

        # Select strike (slightly OTM for better risk/reward)
        step = 50 if 'NIFTY' in underlying.upper() else 100
        if opt_type == 'CE':
            strike = (int(spot_price / step) + 1) * step  # 1 strike OTM
        else:
            strike = (int(spot_price / step)) * step       # 1 strike OTM

        # Find option in chain
        chain_side = chain_data.get('calls', []) if opt_type == 'CE' else chain_data.get('puts', [])
        opt = next((o for o in chain_side if o.get('strike') == strike), None)
        opt_ltp = opt['ltp'] if opt else None
        expiry  = chain_data.get('expiry', '')

        # Option targets (premium targets)
        if opt_ltp:
            entry_low  = opt_ltp * 0.97
            entry_high = opt_ltp * 1.03
            target1    = opt_ltp * 1.40  # 40% premium gain
            target2    = opt_ltp * 1.75  # 75% premium gain
            stop_loss  = opt_ltp * 0.65  # 35% loss
        else:
            return None

        rr = round((target1 - opt_ltp) / (opt_ltp - stop_loss), 2)
        if rr < 1.5:
            return None

        # Build reasons
        reasons = []
        for sig in fo_analysis.get('signals', [])[:3]:
            reasons.append(sig.get('title', '') + ': ' + sig.get('description', '')[:80])
        if indicators.get('macd_hist', 0) > 0 and opt_type == 'CE':
            reasons.append('MACD histogram positive — bullish momentum')
        if indicators.get('rsi', 50) > 55 and opt_type == 'CE':
            reasons.append(f"RSI at {indicators.get('rsi', 50):.1f} — bullish zone")

        risk_factors = [
            'Options lose value daily (theta decay) — time against you',
            f'Max pain at {max_pain:,.0f} — expiry pin risk',
            'Global cues / news can override technical setup',
        ]

        call_id = f"{underlying}_{opt_type}{strike}_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M')}"

        return Call(
            call_id=call_id,
            generated_at=datetime.now(timezone.utc).isoformat(),
            symbol=underlying,
            company_name=f'{underlying} {strike} {opt_type}',
            exchange='NFO',
            call_type='FO_OPTION',
            direction=direction,
            current_price=spot_price,
            entry_low=round(entry_low, 2),
            entry_high=round(entry_high, 2),
            target1=round(target1, 2),
            target2=round(target2, 2),
            stop_loss=round(stop_loss, 2),
            option_strike=strike,
            option_type=opt_type,
            option_expiry=expiry,
            option_ltp=opt_ltp,
            confidence=round(confidence, 1),
            risk_reward=rr,
            horizon='INTRADAY',
            patterns_detected=[fo_analysis.get('overall_bias', 'NEUTRAL')],
            key_reasons=reasons[:5],
            risk_factors=risk_factors,
        )

    # ── Scoring ───────────────────────────────────────────────────────────────

    def _score_confluence(self, patterns: list[Pattern], indicators: dict,
                           sentiment: float) -> tuple:
        bullish_pts = 0.0
        bearish_pts = 0.0
        reasons     = []
        risks       = []
        total_w     = 0.0

        for p in patterns[:6]:
            w = p.strength
            total_w += w
            if p.type == 'BULLISH':
                bullish_pts += w
                reasons.append(f'{p.name}: {p.description[:90]}')
            elif p.type == 'BEARISH':
                bearish_pts += w
                risks.append(f'Bearish pattern: {p.name}')

        # Indicator overlay
        rsi = indicators.get('rsi', 50)
        if rsi > 55:   bullish_pts += 0.3; reasons.append(f'RSI at {rsi:.1f} — bullish zone')
        elif rsi < 45: bearish_pts += 0.3; risks.append(f'RSI at {rsi:.1f} — bearish zone')

        macd_hist = indicators.get('macd_hist', 0)
        if macd_hist > 0:   bullish_pts += 0.4; reasons.append('MACD histogram positive')
        elif macd_hist < 0: bearish_pts += 0.4

        ema9  = indicators.get('ema9', 0)
        ema21 = indicators.get('ema21', 0)
        if ema9 > ema21:    bullish_pts += 0.3; reasons.append('EMA 9 above EMA 21')
        elif ema9 < ema21:  bearish_pts += 0.3

        vol_ratio = indicators.get('volume_ratio', 1)
        if vol_ratio > 1.5: reasons.append(f'Volume {vol_ratio:.1f}x average — high conviction')

        # Sentiment overlay
        if sentiment > 0.2:   bullish_pts += 0.3; reasons.append('News sentiment positive')
        elif sentiment < -0.2: bearish_pts += 0.3; risks.append('News sentiment negative')

        # Risks
        if rsi > 68: risks.append('RSI overbought — limited upside before correction')
        if rsi < 32: risks.append('RSI oversold — but could go lower before bouncing')
        risks.append('Broader market direction can override individual stock setup')

        # Normalize to 0–100
        denom = total_w + 1.3 + 0.3  # patterns + indicators + sentiment
        bull_score = min(98, (bullish_pts / denom) * 100 + 50 * 0.35)
        bear_score = min(98, (bearish_pts / denom) * 100 + 50 * 0.35)

        return round(bull_score, 1), round(bear_score, 1), reasons, risks

    def _calc_levels(self, price: float, direction: str, atr: float,
                     pattern: Pattern) -> tuple:
        sl_pct     = pattern.sl_pct / 100
        tgt1_pct   = pattern.target_pct / 100
        tgt2_pct   = tgt1_pct * 1.6
        entry_band = atr * 0.3

        if direction == 'BUY':
            entry_low  = price
            entry_high = price + entry_band
            target1    = price * (1 + tgt1_pct)
            target2    = price * (1 + tgt2_pct)
            stop_loss  = price * (1 - sl_pct)
        else:  # SELL
            entry_low  = price - entry_band
            entry_high = price
            target1    = price * (1 - tgt1_pct)
            target2    = price * (1 - tgt2_pct)
            stop_loss  = price * (1 + sl_pct)

        return entry_low, entry_high, target1, target2, stop_loss

    def _horizon(self, pattern: Pattern) -> str:
        return pattern.timeframe

    def _to_df(self, candles: list[dict]) -> pd.DataFrame:
        df = pd.DataFrame(candles)
        df['date'] = pd.to_datetime(df['date'])
        df = df.sort_values('date').reset_index(drop=True)
        for col in ['open','high','low','close']:
            df[col] = pd.to_numeric(df[col], errors='coerce')
        if 'volume' in df.columns:
            df['volume'] = pd.to_numeric(df['volume'], errors='coerce').fillna(0)
        return df.dropna(subset=['close'])
