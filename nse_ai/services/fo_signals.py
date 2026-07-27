"""
F&O AI Signal Engine
Analyses live options chain data to generate actionable signals:
- PCR (Put/Call Ratio) trend analysis
- OI buildup / unwinding detection
- IV surface analysis & IV crush prediction
- Max Pain calculation
- Unusual options activity detector
- Support/resistance from OI concentration
"""

import numpy as np
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class OISignal:
    type: str           # PCR | OI_BUILDUP | IV | MAX_PAIN | UNUSUAL | SUPPORT_RESISTANCE
    signal: str         # BULLISH | BEARISH | NEUTRAL | ALERT
    title: str
    description: str
    strength: float     # 0–1
    value: str          # human-readable metric value


@dataclass
class FOAnalysis:
    underlying: str
    spot_price: float
    atm_strike: float
    expiry: str
    signals: list[OISignal]
    overall_bias: str           # BULLISH | BEARISH | NEUTRAL
    bias_score: float           # 0–100
    max_pain: float
    pcr: float
    call_oi_total: int
    put_oi_total: int
    iv_rank: Optional[float]    # 0–100 if historical IV available
    key_levels: dict            # support/resistance from OI
    summary: str


class FOSignalEngine:
    # PCR interpretation thresholds
    PCR_VERY_BULLISH   = 1.5    # extreme put writing → contrarian bullish
    PCR_BULLISH        = 1.2
    PCR_NEUTRAL_HIGH   = 1.0
    PCR_NEUTRAL_LOW    = 0.8
    PCR_BEARISH        = 0.6
    PCR_VERY_BEARISH   = 0.4

    def analyse(self, chain_data: dict, spot_price: float,
                historical_iv: Optional[list] = None) -> FOAnalysis:
        underlying = chain_data.get('underlying', 'NIFTY')
        expiry     = chain_data.get('expiry', '')
        calls      = chain_data.get('calls', [])
        puts       = chain_data.get('puts',  [])

        if not calls and not puts:
            return self._empty_result(underlying, spot_price, expiry)

        # ATM strike
        all_strikes = sorted(set(c['strike'] for c in calls + puts))
        atm = min(all_strikes, key=lambda s: abs(s - spot_price), default=spot_price)

        signals: list[OISignal] = []

        # ── 1. PCR Analysis ────────────────────────────────────────────────────
        pcr_signal, pcr, c_oi, p_oi = self._pcr_signal(calls, puts)
        signals.append(pcr_signal)

        # ── 2. OI Buildup / Unwinding ─────────────────────────────────────────
        signals.extend(self._oi_buildup_signals(calls, puts, spot_price, atm))

        # ── 3. Max Pain ────────────────────────────────────────────────────────
        max_pain = self._max_pain(calls, puts, all_strikes)
        signals.append(self._max_pain_signal(max_pain, spot_price))

        # ── 4. IV Analysis ────────────────────────────────────────────────────
        signals.extend(self._iv_signals(calls, puts, atm, historical_iv))

        # ── 5. Unusual Activity ────────────────────────────────────────────────
        signals.extend(self._unusual_activity(calls, puts, spot_price, atm))

        # ── 6. OI-based Support/Resistance ────────────────────────────────────
        key_levels = self._key_levels(calls, puts, spot_price)
        signals.append(self._sr_signal(key_levels, spot_price))

        # ── Composite Bias ────────────────────────────────────────────────────
        bias_score = self._composite_bias(signals, pcr)
        overall_bias = (
            'BULLISH' if bias_score > 55 else
            'BEARISH' if bias_score < 45 else
            'NEUTRAL'
        )

        # IV Rank (0–100)
        iv_rank = None
        if historical_iv and len(historical_iv) >= 30:
            current_iv = np.mean([c.get('iv', 0) for c in calls if c.get('iv', 0) > 0] or [0])
            iv_min = min(historical_iv)
            iv_max = max(historical_iv)
            if iv_max > iv_min:
                iv_rank = round((current_iv - iv_min) / (iv_max - iv_min) * 100, 1)

        summary = self._generate_summary(underlying, spot_price, atm, max_pain, pcr,
                                          overall_bias, bias_score, signals)

        return FOAnalysis(
            underlying=underlying,
            spot_price=spot_price,
            atm_strike=atm,
            expiry=expiry,
            signals=signals,
            overall_bias=overall_bias,
            bias_score=round(bias_score, 1),
            max_pain=max_pain,
            pcr=round(pcr, 3),
            call_oi_total=c_oi,
            put_oi_total=p_oi,
            iv_rank=iv_rank,
            key_levels=key_levels,
            summary=summary,
        )

    # ── PCR ───────────────────────────────────────────────────────────────────

    def _pcr_signal(self, calls, puts) -> tuple[OISignal, float, int, int]:
        total_call_oi = sum(c.get('oi', 0) for c in calls)
        total_put_oi  = sum(p.get('oi', 0) for p in puts)
        pcr = total_put_oi / total_call_oi if total_call_oi else 0

        if pcr >= self.PCR_VERY_BULLISH:
            sig, title, desc, strength = (
                'BULLISH', f'PCR Extreme ({pcr:.2f})',
                'Extreme put writing. Contrarian signal — market typically doesn\'t fall this far.',
                0.75
            )
        elif pcr >= self.PCR_BULLISH:
            sig, title, desc, strength = (
                'BULLISH', f'High PCR ({pcr:.2f})',
                'Elevated put writing signals hedging activity — markets tend to move up.',
                0.65
            )
        elif pcr >= self.PCR_NEUTRAL_LOW:
            sig, title, desc, strength = (
                'NEUTRAL', f'PCR Neutral ({pcr:.2f})',
                'Balanced put/call activity. No clear directional bias from options.',
                0.5
            )
        elif pcr >= self.PCR_BEARISH:
            sig, title, desc, strength = (
                'BEARISH', f'Low PCR ({pcr:.2f})',
                'Higher call writing vs puts. Sellers positioned for downside.',
                0.65
            )
        else:
            sig, title, desc, strength = (
                'BEARISH', f'Very Low PCR ({pcr:.2f})',
                'Extreme call writing — strong bearish positioning by option sellers.',
                0.80
            )

        return (
            OISignal('PCR', sig, title, desc, strength, f'{pcr:.2f}'),
            pcr, total_call_oi, total_put_oi
        )

    # ── OI Buildup ────────────────────────────────────────────────────────────

    def _oi_buildup_signals(self, calls, puts, spot, atm) -> list[OISignal]:
        signals = []

        # Find strikes with highest OI concentration
        call_sorted = sorted(calls, key=lambda x: x.get('oi', 0), reverse=True)[:3]
        put_sorted  = sorted(puts,  key=lambda x: x.get('oi', 0), reverse=True)[:3]

        # Call wall — highest call OI above spot = resistance
        call_walls = [c for c in call_sorted if c['strike'] > spot]
        if call_walls:
            wall = call_walls[0]
            dist_pct = (wall['strike'] - spot) / spot * 100
            signals.append(OISignal(
                'OI_BUILDUP', 'BEARISH' if dist_pct < 1.5 else 'NEUTRAL',
                f'Call Wall at {wall["strike"]:,.0f}',
                f'Max call OI at {wall["strike"]:,.0f} ({wall["oi"]/1e5:.1f}L). '
                f'Strong resistance — {dist_pct:.1f}% above spot.',
                0.75 if dist_pct < 1.5 else 0.55,
                f'{wall["oi"]/1e5:.1f}L OI',
            ))

        # Put wall — highest put OI below spot = support
        put_walls = [p for p in put_sorted if p['strike'] < spot]
        if put_walls:
            wall = put_walls[0]
            dist_pct = (spot - wall['strike']) / spot * 100
            signals.append(OISignal(
                'OI_BUILDUP', 'BULLISH' if dist_pct < 1.5 else 'NEUTRAL',
                f'Put Wall / Support at {wall["strike"]:,.0f}',
                f'Max put OI at {wall["strike"]:,.0f} ({wall["oi"]/1e5:.1f}L). '
                f'Strong support — {dist_pct:.1f}% below spot.',
                0.75 if dist_pct < 1.5 else 0.55,
                f'{wall["oi"]/1e5:.1f}L OI',
            ))

        # OI change signals (if oiChange available)
        call_oi_chg = sum(c.get('oiChange', 0) for c in calls if c['strike'] > spot)
        put_oi_chg  = sum(p.get('oiChange', 0) for p in puts  if p['strike'] < spot)

        if abs(call_oi_chg) > 5e5 or abs(put_oi_chg) > 5e5:
            if call_oi_chg > 0 and put_oi_chg > 0:
                signals.append(OISignal(
                    'OI_BUILDUP', 'NEUTRAL',
                    'Fresh OI buildup both sides',
                    f'New call OI +{call_oi_chg/1e5:.1f}L, put OI +{put_oi_chg/1e5:.1f}L. '
                    'Market expects range-bound movement.',
                    0.6, f'+{(call_oi_chg+put_oi_chg)/1e5:.1f}L total'
                ))
            elif call_oi_chg < -1e5:
                signals.append(OISignal(
                    'OI_BUILDUP', 'BULLISH',
                    'Call OI Unwinding',
                    f'Call OI reduced by {abs(call_oi_chg)/1e5:.1f}L — short-sellers covering. Bullish.',
                    0.7, f'-{abs(call_oi_chg)/1e5:.1f}L'
                ))
            elif put_oi_chg < -1e5:
                signals.append(OISignal(
                    'OI_BUILDUP', 'BEARISH',
                    'Put OI Unwinding',
                    f'Put OI reduced by {abs(put_oi_chg)/1e5:.1f}L — put buyers giving up. Bearish.',
                    0.7, f'-{abs(put_oi_chg)/1e5:.1f}L'
                ))

        return signals

    # ── Max Pain ─────────────────────────────────────────────────────────────

    def _max_pain(self, calls, puts, strikes) -> float:
        if not strikes:
            return 0.0
        pain = {}
        for s in strikes:
            call_loss = sum(
                max(0, c['strike'] - s) * c.get('oi', 0)
                for c in calls
            )
            put_loss = sum(
                max(0, s - p['strike']) * p.get('oi', 0)
                for p in puts
            )
            pain[s] = call_loss + put_loss
        return min(pain, key=pain.get)

    def _max_pain_signal(self, max_pain: float, spot: float) -> OISignal:
        diff_pct = (max_pain - spot) / spot * 100
        if diff_pct > 1.0:
            sig, desc = 'BULLISH', f'Max pain {max_pain:,.0f} is {diff_pct:.1f}% above spot — price may drift up toward expiry.'
        elif diff_pct < -1.0:
            sig, desc = 'BEARISH', f'Max pain {max_pain:,.0f} is {abs(diff_pct):.1f}% below spot — price may drift down toward expiry.'
        else:
            sig, desc = 'NEUTRAL', f'Max pain {max_pain:,.0f} near current price. Expiry likely range-bound.'
        return OISignal('MAX_PAIN', sig, f'Max Pain: {max_pain:,.0f}', desc, 0.6, f'₹{max_pain:,.0f}')

    # ── IV Signals ────────────────────────────────────────────────────────────

    def _iv_signals(self, calls, puts, atm, historical_iv) -> list[OISignal]:
        signals = []

        # ATM IV
        atm_calls = [c for c in calls if c['strike'] == atm]
        atm_puts  = [p for p in puts  if p['strike'] == atm]
        atm_iv_vals = [x.get('iv', 0) for x in atm_calls + atm_puts if x.get('iv', 0) > 0]

        if not atm_iv_vals:
            return signals

        atm_iv = np.mean(atm_iv_vals)
        signals.append(OISignal(
            'IV', 'INFO',
            f'ATM IV: {atm_iv:.1f}%',
            f'Implied volatility at ATM strike is {atm_iv:.1f}%. '
            + ('High IV — options expensive, consider selling.' if atm_iv > 20
               else 'Low IV — options cheap, consider buying volatility.' if atm_iv < 10
               else 'IV in normal range.'),
            0.6, f'{atm_iv:.1f}%'
        ))

        # IV Skew (OTM puts vs OTM calls)
        otm_call_iv = np.mean([c.get('iv', 0) for c in calls
                                if c['strike'] > atm and c.get('iv', 0) > 0] or [0])
        otm_put_iv  = np.mean([p.get('iv', 0) for p in puts
                                if p['strike'] < atm and p.get('iv', 0) > 0] or [0])

        if otm_call_iv > 0 and otm_put_iv > 0:
            skew = otm_put_iv - otm_call_iv
            if abs(skew) > 2:
                skew_sig = 'BEARISH' if skew > 0 else 'BULLISH'
                signals.append(OISignal(
                    'IV', skew_sig,
                    f'IV Skew: {skew:+.1f}%',
                    f'OTM Put IV ({otm_put_iv:.1f}%) vs Call IV ({otm_call_iv:.1f}%). '
                    + (f'Put skew — market fears downside.' if skew > 0
                       else f'Call skew — market expects upside.'),
                    0.65, f'{skew:+.1f}%'
                ))

        return signals

    # ── Unusual Activity ─────────────────────────────────────────────────────

    def _unusual_activity(self, calls, puts, spot, atm) -> list[OISignal]:
        signals = []
        all_options = [(c, 'CALL') for c in calls] + [(p, 'PUT') for p in puts]

        # Find options with unusually high volume vs OI
        unusual = []
        for opt, opt_type in all_options:
            oi, vol = opt.get('oi', 0), opt.get('volume', 0)
            if oi > 0 and vol > 0:
                vol_oi_ratio = vol / oi
                if vol_oi_ratio > 0.5 and vol > 50000:  # high activity
                    unusual.append({
                        'strike': opt['strike'],
                        'type': opt_type,
                        'vol': vol,
                        'oi': oi,
                        'ratio': vol_oi_ratio,
                        'ltp': opt.get('ltp', 0),
                    })

        unusual.sort(key=lambda x: x['ratio'], reverse=True)

        for u in unusual[:2]:
            dist_pct = abs(u['strike'] - spot) / spot * 100
            is_otm = (u['type'] == 'CALL' and u['strike'] > spot) or \
                     (u['type'] == 'PUT'  and u['strike'] < spot)

            if dist_pct > 3 and is_otm:  # Deep OTM unusual activity = alert
                strike_sig = 'BULLISH' if u['type'] == 'CALL' else 'BEARISH'
                signals.append(OISignal(
                    'UNUSUAL', strike_sig,
                    f'Unusual {u["type"]} Activity at {u["strike"]:,.0f}',
                    f'Vol/OI ratio {u["ratio"]:.1f}x at {u["strike"]:,.0f} {u["type"]} '
                    f'({u["vol"]/1000:.0f}K vol). Smart money positioning '
                    f'{dist_pct:.1f}% OTM.',
                    0.80,
                    f'{u["vol"]/1000:.0f}K vol',
                ))

        return signals

    # ── Key Levels from OI ────────────────────────────────────────────────────

    def _key_levels(self, calls, puts, spot) -> dict:
        # Top call OI strikes above spot = resistance
        resistances = sorted(
            [c['strike'] for c in sorted(calls, key=lambda x: x.get('oi', 0), reverse=True)[:3]
             if c['strike'] > spot]
        )
        # Top put OI strikes below spot = support
        supports = sorted(
            [p['strike'] for p in sorted(puts, key=lambda x: x.get('oi', 0), reverse=True)[:3]
             if p['strike'] < spot],
            reverse=True
        )
        return {
            'supports':    supports[:3],
            'resistances': resistances[:3],
        }

    def _sr_signal(self, key_levels, spot) -> OISignal:
        sups = key_levels.get('supports', [])
        ress = key_levels.get('resistances', [])
        sup_str = ', '.join(f'{s:,.0f}' for s in sups[:2]) if sups else 'N/A'
        res_str = ', '.join(f'{r:,.0f}' for r in ress[:2]) if ress else 'N/A'
        return OISignal(
            'SUPPORT_RESISTANCE', 'INFO',
            'OI-Based Levels',
            f'Support: {sup_str} | Resistance: {res_str}',
            0.7,
            f'S:{sup_str.split(",")[0]} R:{res_str.split(",")[0]}' if sups and ress else 'See desc'
        )

    # ── Composite Bias ────────────────────────────────────────────────────────

    def _composite_bias(self, signals, pcr) -> float:
        label_map = {'BULLISH': 1.0, 'NEUTRAL': 0.5, 'BEARISH': 0.0, 'INFO': 0.5, 'ALERT': 0.5}
        weighted = sum(label_map.get(s.signal, 0.5) * s.strength for s in signals)
        total_w  = sum(s.strength for s in signals)
        base = (weighted / total_w * 100) if total_w else 50

        # PCR adjustment
        if pcr > 1.2:   base = min(100, base + 5)
        elif pcr < 0.6: base = max(0, base - 5)

        return round(base, 1)

    # ── Summary ───────────────────────────────────────────────────────────────

    def _generate_summary(self, underlying, spot, atm, max_pain,
                           pcr, bias, score, signals) -> str:
        bullish_sigs = [s for s in signals if s.signal == 'BULLISH']
        bearish_sigs = [s for s in signals if s.signal == 'BEARISH']

        return (
            f'{underlying} at {spot:,.0f}. '
            f'ATM: {atm:,.0f}, Max Pain: {max_pain:,.0f}, PCR: {pcr:.2f}. '
            f'Overall bias: {bias} (score {score}/100). '
            f'{len(bullish_sigs)} bullish vs {len(bearish_sigs)} bearish signals.'
        )

    def _empty_result(self, underlying, spot, expiry) -> FOAnalysis:
        return FOAnalysis(
            underlying=underlying, spot_price=spot, atm_strike=spot, expiry=expiry,
            signals=[], overall_bias='NEUTRAL', bias_score=50.0, max_pain=spot,
            pcr=1.0, call_oi_total=0, put_oi_total=0, iv_rank=None,
            key_levels={'supports': [], 'resistances': []},
            summary='Insufficient options data.',
        )
