"""
Pattern Detection Engine
Identifies high-probability chart patterns that professional analysts use:
- Breakout patterns (resistance break, support break)
- Candlestick patterns (Engulfing, Doji, Hammer, Shooting Star)
- Trend patterns (Flag, Pennant, Head & Shoulders, Double Top/Bottom)
- Momentum patterns (RSI divergence, MACD crossover confluence)
- Volume patterns (climax volume, accumulation/distribution)
"""

import numpy as np
import pandas as pd
from dataclasses import dataclass
from typing import Optional


@dataclass
class Pattern:
    name: str
    type: str           # BULLISH | BEARISH | NEUTRAL
    strength: float     # 0–1
    description: str
    target_pct: float   # expected move %
    sl_pct: float       # stop loss %
    timeframe: str      # INTRADAY | SWING | POSITIONAL


class PatternEngine:

    def detect(self, df: pd.DataFrame) -> list[Pattern]:
        """Run all pattern detectors on OHLCV dataframe."""
        if len(df) < 20:
            return []

        patterns = []
        patterns.extend(self._candlestick_patterns(df))
        patterns.extend(self._breakout_patterns(df))
        patterns.extend(self._trend_patterns(df))
        patterns.extend(self._momentum_patterns(df))
        patterns.extend(self._volume_patterns(df))

        # Sort by strength
        return sorted(patterns, key=lambda p: p.strength, reverse=True)

    # ── Candlestick Patterns ──────────────────────────────────────────────────

    def _candlestick_patterns(self, df: pd.DataFrame) -> list[Pattern]:
        patterns = []
        o, h, l, c = (df['open'].values, df['high'].values,
                      df['low'].values,  df['close'].values)
        n = len(df)

        # Bullish Engulfing
        if n >= 2:
            prev_bear = c[-2] < o[-2]
            curr_bull = c[-1] > o[-1]
            engulfs   = o[-1] < c[-2] and c[-1] > o[-2]
            if prev_bear and curr_bull and engulfs:
                body_ratio = abs(c[-1]-o[-1]) / abs(c[-2]-o[-2]) if abs(c[-2]-o[-2]) > 0 else 0
                strength = min(0.9, 0.65 + body_ratio * 0.1)
                patterns.append(Pattern(
                    'Bullish Engulfing', 'BULLISH', strength,
                    'Previous bearish candle fully engulfed — strong reversal signal',
                    target_pct=2.5, sl_pct=1.2, timeframe='SWING'
                ))

        # Bearish Engulfing
        if n >= 2:
            prev_bull = c[-2] > o[-2]
            curr_bear = c[-1] < o[-1]
            engulfs   = o[-1] > c[-2] and c[-1] < o[-2]
            if prev_bull and curr_bear and engulfs:
                strength = 0.72
                patterns.append(Pattern(
                    'Bearish Engulfing', 'BEARISH', strength,
                    'Previous bullish candle fully engulfed — strong reversal signal',
                    target_pct=2.5, sl_pct=1.2, timeframe='SWING'
                ))

        # Hammer (bullish reversal at bottom)
        last_o, last_h, last_l, last_c = o[-1], h[-1], l[-1], c[-1]
        body   = abs(last_c - last_o)
        candle = last_h - last_l
        lower_wick = min(last_o, last_c) - last_l
        upper_wick = last_h - max(last_o, last_c)

        if candle > 0 and body / candle < 0.35 and lower_wick / candle > 0.55 and upper_wick / candle < 0.15:
            # Check if at a low (last 10 bars)
            at_low = last_l <= np.percentile(l[-10:], 20)
            if at_low:
                patterns.append(Pattern(
                    'Hammer', 'BULLISH', 0.70,
                    'Hammer at support — buyers rejecting lower prices strongly',
                    target_pct=2.0, sl_pct=1.0, timeframe='SWING'
                ))

        # Shooting Star (bearish reversal at top)
        if candle > 0 and body / candle < 0.35 and upper_wick / candle > 0.55 and lower_wick / candle < 0.15:
            at_high = last_h >= np.percentile(h[-10:], 80)
            if at_high:
                patterns.append(Pattern(
                    'Shooting Star', 'BEARISH', 0.70,
                    'Shooting star at resistance — sellers rejecting higher prices',
                    target_pct=2.0, sl_pct=1.0, timeframe='SWING'
                ))

        # Doji (indecision — follow trend)
        if candle > 0 and body / candle < 0.10:
            trend_up = c[-5] < c[-1] if n >= 5 else False
            patterns.append(Pattern(
                'Doji', 'NEUTRAL', 0.50,
                'Indecision candle — wait for next candle confirmation',
                target_pct=1.5, sl_pct=0.8, timeframe='INTRADAY'
            ))

        # Morning Star (3-candle bullish reversal)
        if n >= 3:
            star_body = abs(c[-2] - o[-2])
            prev_body = abs(c[-3] - o[-3])
            curr_body = abs(c[-1] - o[-1])
            if (c[-3] < o[-3] and  # day 1: bearish
                star_body < prev_body * 0.4 and  # day 2: small body
                c[-1] > o[-1] and  # day 3: bullish
                c[-1] > (o[-3] + c[-3]) / 2):  # closes above midpoint of day 1
                patterns.append(Pattern(
                    'Morning Star', 'BULLISH', 0.82,
                    '3-candle morning star reversal — high reliability bullish signal',
                    target_pct=3.5, sl_pct=1.5, timeframe='SWING'
                ))

        # Evening Star (3-candle bearish reversal)
        if n >= 3:
            if (c[-3] > o[-3] and
                abs(c[-2]-o[-2]) < abs(c[-3]-o[-3]) * 0.4 and
                c[-1] < o[-1] and
                c[-1] < (o[-3] + c[-3]) / 2):
                patterns.append(Pattern(
                    'Evening Star', 'BEARISH', 0.82,
                    '3-candle evening star reversal — high reliability bearish signal',
                    target_pct=3.5, sl_pct=1.5, timeframe='SWING'
                ))

        return patterns

    # ── Breakout Patterns ─────────────────────────────────────────────────────

    def _breakout_patterns(self, df: pd.DataFrame) -> list[Pattern]:
        patterns = []
        closes = df['close'].values
        highs  = df['high'].values
        lows   = df['low'].values
        vols   = df['volume'].values if 'volume' in df.columns else np.ones(len(df))

        if len(df) < 20:
            return patterns

        # Resistance breakout (20-day high break)
        resistance = np.max(highs[-21:-1])  # previous 20 bars high
        current    = closes[-1]
        avg_vol    = np.mean(vols[-20:])
        curr_vol   = vols[-1]

        if current > resistance * 1.002:  # 0.2% above resistance
            vol_confirm = curr_vol > avg_vol * 1.3
            strength = 0.78 if vol_confirm else 0.62
            patterns.append(Pattern(
                'Resistance Breakout', 'BULLISH', strength,
                f'Price broke {resistance:.2f} resistance'
                + (' with high volume — strong confirmation' if vol_confirm else ' — watch for volume'),
                target_pct=4.0, sl_pct=1.5, timeframe='SWING'
            ))

        # Support breakdown
        support = np.min(lows[-21:-1])
        if current < support * 0.998:
            vol_confirm = curr_vol > avg_vol * 1.3
            strength = 0.78 if vol_confirm else 0.62
            patterns.append(Pattern(
                'Support Breakdown', 'BEARISH', strength,
                f'Price broke {support:.2f} support'
                + (' with high volume — strong breakdown' if vol_confirm else ' — watch for volume'),
                target_pct=4.0, sl_pct=1.5, timeframe='SWING'
            ))

        # 52-week high breakout
        if len(df) >= 252:
            high_52w = np.max(highs[-252:])
            if current > high_52w * 0.998:
                patterns.append(Pattern(
                    '52-Week High Breakout', 'BULLISH', 0.88,
                    'Breaking 52-week high — strong institutional momentum, fresh discovery',
                    target_pct=6.0, sl_pct=2.5, timeframe='POSITIONAL'
                ))

        # Inside bar breakout (NR7 — narrowest range in 7 days)
        if len(df) >= 7:
            ranges = highs[-7:] - lows[-7:]
            if ranges[-1] == np.min(ranges):
                # NR7 — expect big move
                patterns.append(Pattern(
                    'NR7 Compression', 'NEUTRAL', 0.68,
                    'Narrowest range in 7 days — coiling for a big directional move',
                    target_pct=3.0, sl_pct=1.0, timeframe='INTRADAY'
                ))

        return patterns

    # ── Trend Patterns ────────────────────────────────────────────────────────

    def _trend_patterns(self, df: pd.DataFrame) -> list[Pattern]:
        patterns = []
        closes = df['close'].values
        highs  = df['high'].values
        lows   = df['low'].values

        if len(df) < 30:
            return patterns

        # Flag pattern (sharp move + tight consolidation)
        # Look for: strong 5-day move, then 5-day tight range
        move_5 = (closes[-6] - closes[-11]) / closes[-11] * 100 if closes[-11] > 0 else 0
        range_5 = (np.max(highs[-5:]) - np.min(lows[-5:])) / closes[-6] * 100 if closes[-6] > 0 else 0

        if move_5 > 4 and range_5 < 2:  # Bull flag
            patterns.append(Pattern(
                'Bull Flag', 'BULLISH', 0.80,
                f'Bull flag: {move_5:.1f}% pole, tight {range_5:.1f}% consolidation — continuation expected',
                target_pct=move_5 * 0.8, sl_pct=range_5 * 0.6, timeframe='SWING'
            ))
        elif move_5 < -4 and range_5 < 2:  # Bear flag
            patterns.append(Pattern(
                'Bear Flag', 'BEARISH', 0.80,
                f'Bear flag: {abs(move_5):.1f}% drop, tight consolidation — continuation down expected',
                target_pct=abs(move_5) * 0.8, sl_pct=range_5 * 0.6, timeframe='SWING'
            ))

        # Double Bottom
        if len(df) >= 40:
            lows_arr = lows[-40:]
            # Find two local minima
            local_lows = []
            for i in range(2, len(lows_arr)-2):
                if lows_arr[i] < lows_arr[i-1] and lows_arr[i] < lows_arr[i+1]:
                    local_lows.append((i, lows_arr[i]))

            if len(local_lows) >= 2:
                l1, l2 = local_lows[-2], local_lows[-1]
                if abs(l1[1] - l2[1]) / l1[1] < 0.02 and l2[0] - l1[0] > 5:
                    if closes[-1] > np.max(highs[l1[0]:l2[0]]) * 0.99:
                        patterns.append(Pattern(
                            'Double Bottom', 'BULLISH', 0.83,
                            f'Double bottom confirmed at ₹{l2[1]:.2f} — strong reversal pattern',
                            target_pct=5.0, sl_pct=1.5, timeframe='POSITIONAL'
                        ))

        # Higher Highs + Higher Lows (uptrend confirmation)
        if len(df) >= 10:
            hh = highs[-1] > highs[-4] > highs[-7]
            hl = lows[-1]  > lows[-4]  > lows[-7]
            if hh and hl:
                patterns.append(Pattern(
                    'Uptrend Continuation', 'BULLISH', 0.72,
                    'Higher highs and higher lows — clean uptrend structure intact',
                    target_pct=3.0, sl_pct=1.5, timeframe='SWING'
                ))

        # Lower Highs + Lower Lows (downtrend)
        if len(df) >= 10:
            lh = highs[-1] < highs[-4] < highs[-7]
            ll = lows[-1]  < lows[-4]  < lows[-7]
            if lh and ll:
                patterns.append(Pattern(
                    'Downtrend Continuation', 'BEARISH', 0.72,
                    'Lower highs and lower lows — clean downtrend structure intact',
                    target_pct=3.0, sl_pct=1.5, timeframe='SWING'
                ))

        return patterns

    # ── Momentum Patterns ─────────────────────────────────────────────────────

    def _momentum_patterns(self, df: pd.DataFrame) -> list[Pattern]:
        patterns = []
        closes = df['close'].values

        if len(df) < 26:
            return patterns

        # RSI Divergence (bullish: price lower low, RSI higher low)
        rsi = self._rsi(pd.Series(closes), 14).values
        if len(rsi) >= 10 and not np.isnan(rsi[-1]):
            # Bullish divergence
            price_ll = closes[-1] < closes[-5]
            rsi_hl   = rsi[-1]   > rsi[-5]
            if price_ll and rsi_hl and rsi[-1] < 45:
                patterns.append(Pattern(
                    'Bullish RSI Divergence', 'BULLISH', 0.82,
                    f'Price making lower low but RSI ({rsi[-1]:.1f}) making higher low — momentum reversal',
                    target_pct=3.5, sl_pct=1.5, timeframe='SWING'
                ))

            # Bearish divergence
            price_hh = closes[-1] > closes[-5]
            rsi_lh   = rsi[-1]   < rsi[-5]
            if price_hh and rsi_lh and rsi[-1] > 55:
                patterns.append(Pattern(
                    'Bearish RSI Divergence', 'BEARISH', 0.82,
                    f'Price making higher high but RSI ({rsi[-1]:.1f}) making lower high — momentum fading',
                    target_pct=3.5, sl_pct=1.5, timeframe='SWING'
                ))

            # RSI Oversold bounce
            if rsi[-2] < 30 and rsi[-1] > 32:
                patterns.append(Pattern(
                    'RSI Oversold Bounce', 'BULLISH', 0.74,
                    f'RSI recovering from oversold ({rsi[-2]:.1f} → {rsi[-1]:.1f}) — mean reversion play',
                    target_pct=2.5, sl_pct=1.2, timeframe='SWING'
                ))

            # RSI Overbought reversal
            if rsi[-2] > 70 and rsi[-1] < 68:
                patterns.append(Pattern(
                    'RSI Overbought Reversal', 'BEARISH', 0.74,
                    f'RSI pulling back from overbought ({rsi[-2]:.1f} → {rsi[-1]:.1f}) — mean reversion',
                    target_pct=2.5, sl_pct=1.2, timeframe='SWING'
                ))

        # MACD crossover
        if len(closes) >= 26:
            ema12 = pd.Series(closes).ewm(span=12, adjust=False).mean().values
            ema26 = pd.Series(closes).ewm(span=26, adjust=False).mean().values
            macd  = ema12 - ema26
            sig   = pd.Series(macd).ewm(span=9, adjust=False).mean().values
            hist  = macd - sig

            if len(hist) >= 2:
                # Golden cross
                if hist[-1] > 0 and hist[-2] <= 0:
                    patterns.append(Pattern(
                        'MACD Golden Cross', 'BULLISH', 0.85,
                        'MACD just crossed above signal line — fresh bullish momentum',
                        target_pct=3.0, sl_pct=1.2, timeframe='SWING'
                    ))
                # Death cross
                elif hist[-1] < 0 and hist[-2] >= 0:
                    patterns.append(Pattern(
                        'MACD Death Cross', 'BEARISH', 0.85,
                        'MACD just crossed below signal line — fresh bearish momentum',
                        target_pct=3.0, sl_pct=1.2, timeframe='SWING'
                    ))

        return patterns

    # ── Volume Patterns ───────────────────────────────────────────────────────

    def _volume_patterns(self, df: pd.DataFrame) -> list[Pattern]:
        patterns = []
        if 'volume' not in df.columns:
            return patterns

        closes = df['close'].values
        vols   = df['volume'].values
        avg_vol = np.mean(vols[-20:])
        curr_vol = vols[-1]
        vol_ratio = curr_vol / avg_vol if avg_vol > 0 else 1

        # Volume climax on green day
        if vol_ratio > 3.0 and closes[-1] > closes[-2]:
            patterns.append(Pattern(
                'Bullish Volume Climax', 'BULLISH', 0.78,
                f'Volume {vol_ratio:.1f}x average on a green day — institutional accumulation',
                target_pct=3.5, sl_pct=1.5, timeframe='SWING'
            ))

        # Volume climax on red day
        elif vol_ratio > 3.0 and closes[-1] < closes[-2]:
            patterns.append(Pattern(
                'Bearish Volume Climax', 'BEARISH', 0.78,
                f'Volume {vol_ratio:.1f}x average on a red day — institutional distribution',
                target_pct=3.5, sl_pct=1.5, timeframe='SWING'
            ))

        # Quiet accumulation (price rising, volume declining = controlled buying)
        recent_price_up = closes[-1] > closes[-5]
        recent_vol_down = np.mean(vols[-3:]) < np.mean(vols[-10:-3])
        if recent_price_up and recent_vol_down:
            patterns.append(Pattern(
                'Quiet Accumulation', 'BULLISH', 0.67,
                'Price rising on declining volume — controlled institutional accumulation',
                target_pct=2.5, sl_pct=1.2, timeframe='POSITIONAL'
            ))

        return patterns

    # ── Helper ────────────────────────────────────────────────────────────────

    def _rsi(self, close: pd.Series, period: int = 14) -> pd.Series:
        delta    = close.diff()
        gain     = delta.clip(lower=0)
        loss     = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1/period, min_periods=period).mean()
        avg_loss = loss.ewm(alpha=1/period, min_periods=period).mean()
        rs       = avg_gain / avg_loss.replace(0, np.nan)
        return 100 - (100 / (1 + rs))
