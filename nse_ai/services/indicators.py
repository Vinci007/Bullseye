"""
Technical Indicators Engine
Computes RSI, MACD, Bollinger Bands, EMA, ATR, Stochastic, VWAP
from real OHLCV candle data fetched from the Node.js backend.
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import Optional


@dataclass
class SignalResult:
    name: str
    value: float | str
    signal: str          # BUY | SELL | NEUTRAL | OVERBOUGHT | OVERSOLD | INFO
    strength: float      # 0.0 – 1.0
    description: str


@dataclass
class TechnicalAnalysis:
    symbol: str
    signals: list[SignalResult]
    composite_score: float      # 0–100 (bullish score)
    overall_signal: str         # STRONG BUY | BUY | NEUTRAL | SELL | STRONG SELL
    support_levels: list[float]
    resistance_levels: list[float]
    pivot: float
    indicators: dict


class TechnicalIndicators:
    def __init__(self):
        pass

    def analyse(self, symbol: str, candles: list[dict]) -> TechnicalAnalysis:
        if len(candles) < 26:
            raise ValueError(f"Need at least 26 candles, got {len(candles)}")

        df = pd.DataFrame(candles)
        df['date'] = pd.to_datetime(df['date'])
        df = df.sort_values('date').reset_index(drop=True)
        df = df.rename(columns={'open': 'Open', 'high': 'High',
                                 'low': 'Low', 'close': 'Close', 'volume': 'Volume'})

        signals = []
        indicators = {}

        # ── RSI ────────────────────────────────────────────────────────────────
        rsi = self._rsi(df['Close'], 14)
        rsi_val = round(float(rsi.iloc[-1]), 2)
        indicators['rsi'] = rsi_val
        if rsi_val >= 70:
            sig, strength = 'OVERBOUGHT', 0.7
            desc = f'RSI {rsi_val} — overbought, potential reversal'
        elif rsi_val <= 30:
            sig, strength = 'OVERSOLD', 0.85
            desc = f'RSI {rsi_val} — oversold, potential bounce'
        elif rsi_val >= 55:
            sig, strength = 'BUY', 0.6
            desc = f'RSI {rsi_val} — bullish momentum'
        elif rsi_val <= 45:
            sig, strength = 'SELL', 0.5
            desc = f'RSI {rsi_val} — bearish momentum'
        else:
            sig, strength = 'NEUTRAL', 0.5
            desc = f'RSI {rsi_val} — neutral zone'
        signals.append(SignalResult('RSI (14)', rsi_val, sig, strength, desc))

        # ── MACD ───────────────────────────────────────────────────────────────
        macd_line, signal_line, histogram = self._macd(df['Close'])
        macd_val = round(float(macd_line.iloc[-1]), 4)
        hist_val = round(float(histogram.iloc[-1]), 4)
        indicators['macd'] = macd_val
        indicators['macd_signal'] = round(float(signal_line.iloc[-1]), 4)
        indicators['macd_hist'] = hist_val
        # Crossover detection
        prev_hist = float(histogram.iloc[-2]) if len(histogram) > 1 else 0
        if hist_val > 0 and prev_hist <= 0:
            sig, strength, desc = 'BUY', 0.9, 'MACD bullish crossover — strong buy signal'
        elif hist_val < 0 and prev_hist >= 0:
            sig, strength, desc = 'SELL', 0.9, 'MACD bearish crossover — strong sell signal'
        elif hist_val > 0:
            sig, strength, desc = 'BUY', 0.6, f'MACD histogram positive ({hist_val:+.3f})'
        else:
            sig, strength, desc = 'SELL', 0.6, f'MACD histogram negative ({hist_val:+.3f})'
        signals.append(SignalResult('MACD (12,26,9)', f'{macd_val:+.3f}', sig, strength, desc))

        # ── Bollinger Bands ────────────────────────────────────────────────────
        upper, middle, lower = self._bollinger(df['Close'], 20, 2)
        close = float(df['Close'].iloc[-1])
        bb_pct = (close - float(lower.iloc[-1])) / (float(upper.iloc[-1]) - float(lower.iloc[-1]))
        bb_pct = round(bb_pct, 3)
        indicators['bb_upper'] = round(float(upper.iloc[-1]), 2)
        indicators['bb_middle'] = round(float(middle.iloc[-1]), 2)
        indicators['bb_lower'] = round(float(lower.iloc[-1]), 2)
        indicators['bb_pct'] = bb_pct
        if bb_pct >= 0.95:
            sig, strength, desc = 'SELL', 0.8, 'Price near upper band — overbought'
        elif bb_pct <= 0.05:
            sig, strength, desc = 'BUY', 0.8, 'Price near lower band — oversold'
        elif bb_pct >= 0.6:
            sig, strength, desc = 'BUY', 0.55, f'Price in upper half of bands ({bb_pct:.0%})'
        else:
            sig, strength, desc = 'NEUTRAL', 0.5, f'Price in lower half of bands ({bb_pct:.0%})'
        signals.append(SignalResult('Bollinger %B', bb_pct, sig, strength, desc))

        # ── EMA 9 / 21 Crossover ──────────────────────────────────────────────
        ema9  = self._ema(df['Close'], 9)
        ema21 = self._ema(df['Close'], 21)
        ema50 = self._ema(df['Close'], 50)
        ema200= self._ema(df['Close'], 200) if len(df) >= 200 else None
        indicators['ema9']  = round(float(ema9.iloc[-1]), 2)
        indicators['ema21'] = round(float(ema21.iloc[-1]), 2)
        indicators['ema50'] = round(float(ema50.iloc[-1]), 2)
        e9, e21 = float(ema9.iloc[-1]), float(ema21.iloc[-1])
        pe9, pe21 = float(ema9.iloc[-2]), float(ema21.iloc[-2])
        if e9 > e21 and pe9 <= pe21:
            sig, strength, desc = 'BUY', 0.85, 'EMA 9 crossed above EMA 21 — golden cross'
        elif e9 < e21 and pe9 >= pe21:
            sig, strength, desc = 'SELL', 0.85, 'EMA 9 crossed below EMA 21 — death cross'
        elif e9 > e21:
            sig, strength, desc = 'BUY', 0.6, f'EMA 9 ({e9:.2f}) above EMA 21 ({e21:.2f})'
        else:
            sig, strength, desc = 'SELL', 0.6, f'EMA 9 ({e9:.2f}) below EMA 21 ({e21:.2f})'
        signals.append(SignalResult('EMA 9/21', 'Above' if e9 > e21 else 'Below', sig, strength, desc))

        # Golden / Death cross EMA 50/200
        if ema200 is not None:
            e50, e200 = float(ema50.iloc[-1]), float(ema200.iloc[-1])
            indicators['ema200'] = round(e200, 2)
            gd = 'Golden Cross' if e50 > e200 else 'Death Cross'
            gc_sig = 'BUY' if e50 > e200 else 'SELL'
            signals.append(SignalResult('EMA 50/200', gd, gc_sig, 0.7,
                f'EMA50 {"above" if e50>e200 else "below"} EMA200 — long-term trend {"bullish" if e50>e200 else "bearish"}'))

        # ── ATR (volatility) ──────────────────────────────────────────────────
        atr = self._atr(df, 14)
        atr_val = round(float(atr.iloc[-1]), 2)
        atr_pct = round(atr_val / close * 100, 2)
        indicators['atr'] = atr_val
        indicators['atr_pct'] = atr_pct
        vol_desc = 'HIGH volatility' if atr_pct > 2 else 'LOW volatility' if atr_pct < 0.8 else 'MODERATE volatility'
        signals.append(SignalResult('ATR (14)', atr_val, 'INFO', 0.5,
            f'{vol_desc} — {atr_pct}% of price'))

        # ── Volume Analysis ────────────────────────────────────────────────────
        avg_vol = float(df['Volume'].tail(20).mean())
        cur_vol = float(df['Volume'].iloc[-1])
        vol_ratio = round(cur_vol / avg_vol, 2) if avg_vol else 1
        indicators['volume'] = int(cur_vol)
        indicators['avg_volume'] = int(avg_vol)
        indicators['volume_ratio'] = vol_ratio
        if vol_ratio > 2.0:
            sig, strength, desc = 'HIGH', 0.8, f'Volume {vol_ratio}x avg — strong conviction'
        elif vol_ratio > 1.3:
            sig, strength, desc = 'ABOVE AVG', 0.6, f'Volume {vol_ratio}x avg — above average'
        elif vol_ratio < 0.5:
            sig, strength, desc = 'LOW', 0.3, f'Volume {vol_ratio}x avg — low conviction'
        else:
            sig, strength, desc = 'NORMAL', 0.5, f'Volume {vol_ratio}x average'
        signals.append(SignalResult('Volume', self._fmt_vol(int(cur_vol)), sig, strength, desc))

        # ── Stochastic ────────────────────────────────────────────────────────
        stoch_k, stoch_d = self._stochastic(df, 14, 3)
        sk, sd = round(float(stoch_k.iloc[-1]), 2), round(float(stoch_d.iloc[-1]), 2)
        indicators['stoch_k'] = sk
        indicators['stoch_d'] = sd
        if sk > 80 and sd > 80:
            sig, strength, desc = 'OVERBOUGHT', 0.75, f'Stoch K={sk} D={sd} — overbought'
        elif sk < 20 and sd < 20:
            sig, strength, desc = 'OVERSOLD', 0.8, f'Stoch K={sk} D={sd} — oversold'
        elif sk > sd:
            sig, strength, desc = 'BUY', 0.55, f'Stoch K({sk}) > D({sd}) — bullish'
        else:
            sig, strength, desc = 'SELL', 0.55, f'Stoch K({sk}) < D({sd}) — bearish'
        signals.append(SignalResult('Stochastic', f'K:{sk}', sig, strength, desc))

        # ── Support / Resistance ──────────────────────────────────────────────
        supports, resistances, pivot = self._pivot_levels(df)
        indicators['pivot'] = round(pivot, 2)
        indicators['supports'] = [round(s, 2) for s in supports]
        indicators['resistances'] = [round(r, 2) for r in resistances]

        # ── Composite Score ───────────────────────────────────────────────────
        score = self._composite_score(signals, close,
                                       indicators.get('ema21', close),
                                       indicators.get('ema50', close))
        overall = (
            'STRONG BUY'  if score >= 70 else
            'BUY'         if score >= 57 else
            'STRONG SELL' if score <= 30 else
            'SELL'        if score <= 43 else
            'NEUTRAL'
        )

        return TechnicalAnalysis(
            symbol=symbol,
            signals=signals,
            composite_score=score,
            overall_signal=overall,
            support_levels=supports,
            resistance_levels=resistances,
            pivot=pivot,
            indicators=indicators,
        )

    # ── Indicator Calculations ─────────────────────────────────────────────────

    def _rsi(self, close: pd.Series, period: int = 14) -> pd.Series:
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1/period, min_periods=period).mean()
        avg_loss = loss.ewm(alpha=1/period, min_periods=period).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))

    def _macd(self, close: pd.Series, fast=12, slow=26, signal=9):
        ema_fast = close.ewm(span=fast, adjust=False).mean()
        ema_slow = close.ewm(span=slow, adjust=False).mean()
        macd_line = ema_fast - ema_slow
        signal_line = macd_line.ewm(span=signal, adjust=False).mean()
        histogram = macd_line - signal_line
        return macd_line, signal_line, histogram

    def _ema(self, close: pd.Series, period: int) -> pd.Series:
        return close.ewm(span=period, adjust=False).mean()

    def _bollinger(self, close: pd.Series, period=20, std_dev=2):
        middle = close.rolling(period).mean()
        std = close.rolling(period).std()
        upper = middle + std_dev * std
        lower = middle - std_dev * std
        return upper, middle, lower

    def _atr(self, df: pd.DataFrame, period=14) -> pd.Series:
        high, low, close = df['High'], df['Low'], df['Close']
        tr = pd.concat([
            high - low,
            (high - close.shift()).abs(),
            (low  - close.shift()).abs(),
        ], axis=1).max(axis=1)
        return tr.ewm(span=period, adjust=False).mean()

    def _stochastic(self, df: pd.DataFrame, k_period=14, d_period=3):
        low_min  = df['Low'].rolling(k_period).min()
        high_max = df['High'].rolling(k_period).max()
        stoch_k  = 100 * (df['Close'] - low_min) / (high_max - low_min).replace(0, np.nan)
        stoch_d  = stoch_k.rolling(d_period).mean()
        return stoch_k, stoch_d

    def _pivot_levels(self, df: pd.DataFrame):
        last = df.iloc[-1]
        pivot = (last['High'] + last['Low'] + last['Close']) / 3
        r1 = 2 * pivot - last['Low']
        r2 = pivot + (last['High'] - last['Low'])
        r3 = last['High'] + 2 * (pivot - last['Low'])
        s1 = 2 * pivot - last['High']
        s2 = pivot - (last['High'] - last['Low'])
        s3 = last['Low'] - 2 * (last['High'] - pivot)
        return [s1, s2, s3], [r1, r2, r3], pivot

    def _composite_score(self, signals, close, ema21, ema50) -> float:
        signal_weights = {
            'BUY': 1.0, 'OVERSOLD': 0.9, 'STRONG BUY': 1.0,
            'NEUTRAL': 0.5,
            'SELL': 0.0, 'OVERBOUGHT': 0.15, 'STRONG SELL': 0.0,
            'INFO': 0.5, 'HIGH': 0.65, 'ABOVE AVG': 0.6,
            'LOW': 0.4, 'NORMAL': 0.5,
        }
        weighted_sum = sum(
            signal_weights.get(s.signal, 0.5) * s.strength
            for s in signals
        )
        total_weight = sum(s.strength for s in signals)
        base = (weighted_sum / total_weight * 100) if total_weight else 50

        # Trend bonus: price vs EMAs
        if close > ema21 > ema50:
            base = min(100, base + 5)
        elif close < ema21 < ema50:
            base = max(0, base - 5)

        return round(base, 1)

    @staticmethod
    def _fmt_vol(n: int) -> str:
        if n >= 1e7: return f'{n/1e7:.2f}Cr'
        if n >= 1e5: return f'{n/1e5:.2f}L'
        return f'{n:,}'
