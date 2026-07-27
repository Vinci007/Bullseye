"""
Market Scanner
Runs every 15 minutes during market hours.
Scans all F&O stocks + NIFTY/BANKNIFTY.
Tracks open calls and sends target/SL alerts.
"""

import asyncio
import json
import os
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from services.call_generator import Call, CallGenerator
from services.whatsapp import WhatsAppService


# All F&O stocks to scan
FO_STOCKS = [
    {'symbol': 'RELIANCE',    'name': 'Reliance Industries'},
    {'symbol': 'HDFCBANK',    'name': 'HDFC Bank'},
    {'symbol': 'INFY',        'name': 'Infosys'},
    {'symbol': 'TCS',         'name': 'TCS'},
    {'symbol': 'ICICIBANK',   'name': 'ICICI Bank'},
    {'symbol': 'SBIN',        'name': 'State Bank of India'},
    {'symbol': 'BAJFINANCE',  'name': 'Bajaj Finance'},
    {'symbol': 'TATAMOTORS',  'name': 'Tata Motors'},
    {'symbol': 'AXISBANK',    'name': 'Axis Bank'},
    {'symbol': 'LT',          'name': 'Larsen & Toubro'},
    {'symbol': 'BHARTIARTL',  'name': 'Bharti Airtel'},
    {'symbol': 'MARUTI',      'name': 'Maruti Suzuki'},
    {'symbol': 'KOTAKBANK',   'name': 'Kotak Mahindra Bank'},
    {'symbol': 'ADANIENT',    'name': 'Adani Enterprises'},
    {'symbol': 'WIPRO',       'name': 'Wipro'},
    {'symbol': 'TECHM',       'name': 'Tech Mahindra'},
    {'symbol': 'HINDUNILVR',  'name': 'Hindustan Unilever'},
    {'symbol': 'ONGC',        'name': 'ONGC'},
    {'symbol': 'NTPC',        'name': 'NTPC'},
    {'symbol': 'POWERGRID',   'name': 'Power Grid'},
    {'symbol': 'SUNPHARMA',   'name': 'Sun Pharma'},
    {'symbol': 'DRREDDY',     'name': 'Dr Reddys'},
    {'symbol': 'ASIANPAINT',  'name': 'Asian Paints'},
    {'symbol': 'ULTRACEMCO',  'name': 'UltraTech Cement'},
    {'symbol': 'TITAN',       'name': 'Titan Company'},
]

FO_INDICES = ['NIFTY', 'BANKNIFTY', 'FINNIFTY']


class Scanner:
    def __init__(self):
        self.generator   = CallGenerator()
        self.whatsapp    = WhatsAppService()
        self.node_url    = os.getenv('NODE_BACKEND_URL', 'http://localhost:3001')
        self.ai_url      = os.getenv('AI_SERVICE_URL',  'http://localhost:8000')
        self.open_calls: dict[str, Call] = {}   # call_id -> Call
        self.call_log_path = Path('data/calls.json')
        self.call_log_path.parent.mkdir(exist_ok=True)
        self._load_open_calls()
        self.scheduler = AsyncIOScheduler(timezone='Asia/Kolkata')

    # ── Scheduler setup ───────────────────────────────────────────────────────

    def start(self):
        # Scan every 15 minutes during market hours
        self.scheduler.add_job(
            self.run_scan,
            'cron',
            day_of_week='mon-fri',
            hour='9-15',
            minute='15,30,45,0',
            id='market_scan',
            replace_existing=True,
        )
        # Morning briefing at 9:00 AM IST
        self.scheduler.add_job(
            self.send_morning_briefing,
            'cron',
            day_of_week='mon-fri',
            hour=9,
            minute=0,
            id='morning_briefing',
        )
        # Track open calls every 5 minutes
        self.scheduler.add_job(
            self.track_open_calls,
            'cron',
            day_of_week='mon-fri',
            hour='9-15',
            minute='*/5',
            id='call_tracker',
        )
        # End of day summary at 3:35 PM IST
        self.scheduler.add_job(
            self.send_eod_summary,
            'cron',
            day_of_week='mon-fri',
            hour=15,
            minute=35,
            id='eod_summary',
        )
        self.scheduler.start()
        print('[Scanner] ✅ Scheduler started')
        print('[Scanner] Scans: every 15 min during 9:15–3:30 IST')

    # ── Main scan ─────────────────────────────────────────────────────────────

    async def run_scan(self):
        print(f'\n[Scanner] 🔍 Starting scan at {datetime.now().strftime("%H:%M:%S")}')
        new_calls: list[Call] = []

        # 1. Scan equity stocks
        equity_calls = await self._scan_equity_stocks()
        new_calls.extend(equity_calls)

        # 2. Scan F&O indices
        fo_calls = await self._scan_fo_indices()
        new_calls.extend(fo_calls)

        print(f'[Scanner] Scanned {len(FO_STOCKS)} stocks + {len(FO_INDICES)} indices')
        print(f'[Scanner] Generated {len(new_calls)} high-confidence calls')

        # 3. Send individual call alerts
        for call in new_calls:
            # Avoid duplicate calls for same symbol in last 1 hour
            if not self._is_duplicate(call):
                await self.whatsapp.send_call(call)
                self._save_call(call)
                await asyncio.sleep(3)  # space out messages

        # 4. Send scan summary
        await self.whatsapp.send_scan_summary(
            new_calls,
            scanned=len(FO_STOCKS) + len(FO_INDICES)
        )

    # ── Equity scan ───────────────────────────────────────────────────────────

    async def _scan_equity_stocks(self) -> list[Call]:
        calls = []
        # Process in batches to respect rate limits
        batch_size = 5
        for i in range(0, len(FO_STOCKS), batch_size):
            batch = FO_STOCKS[i:i+batch_size]
            tasks = [self._analyse_stock(s) for s in batch]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for call in results:
                if isinstance(call, Call):
                    calls.append(call)
            await asyncio.sleep(1)  # rate limit
        return calls

    async def _analyse_stock(self, stock: dict) -> Optional[Call]:
        sym = stock['symbol']
        try:
            # Fetch AI analysis from AI service
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f'{self.ai_url}/ai/analyse',
                    json={'symbol': sym, 'exchange': 'NSE',
                          'company_name': stock['name'],
                          'forecast_periods': [7, 30]}
                )
                if resp.status_code != 200:
                    return None
                data = resp.json()

            candles = await self._fetch_candles(sym)
            if not candles:
                return None

            indicators  = data.get('indicators', {}).get('indicators', {})
            indicators['composite_score'] = data.get('indicators', {}).get('composite_score', 50)
            sent_score  = data.get('sentiment', {}).get('overall_score', 0)

            call = self.generator.generate_equity_call(
                symbol=sym,
                company_name=stock['name'],
                candles=candles,
                indicators=indicators,
                sentiment_score=sent_score,
            )
            if call and call.confidence >= 75:
                print(f'[Scanner] ✅ {sym} → {call.direction} @ {call.confidence:.0f}% confidence')
                return call

        except Exception as e:
            print(f'[Scanner] Error analysing {sym}: {e}')
        return None

    # ── F&O scan ──────────────────────────────────────────────────────────────

    async def _scan_fo_indices(self) -> list[Call]:
        calls = []
        for underlying in FO_INDICES:
            try:
                call = await self._analyse_fo(underlying)
                if call:
                    calls.append(call)
            except Exception as e:
                print(f'[Scanner] F&O error {underlying}: {e}')
        return calls

    async def _analyse_fo(self, underlying: str) -> Optional[Call]:
        async with httpx.AsyncClient(timeout=20.0) as client:
            # Get options chain
            chain_resp = await client.get(
                f'{self.node_url}/api/fo/chain/{underlying}'
            )
            if chain_resp.status_code != 200:
                return None
            chain_data = chain_resp.json()

            # Get AI F&O analysis
            fo_resp = await client.get(
                f'{self.node_url}/api/ai/fo/{underlying}'
            )
            if fo_resp.status_code != 200:
                return None
            fo_analysis = fo_resp.json()

            # Get spot price from indices
            idx_resp = await client.get(f'{self.node_url}/api/indices')
            indices = idx_resp.json().get('indices', [])
            spot_map = {'NIFTY': 'NIFTY 50', 'BANKNIFTY': 'BANKNIFTY', 'FINNIFTY': 'FINNIFTY'}
            spot_idx = next((i for i in indices if i['name'] == spot_map.get(underlying)), None)
            if not spot_idx:
                return None
            spot = spot_idx['value']

            # Get technical indicators for underlying
            candles = await self._fetch_candles(
                'NIFTY50' if underlying == 'NIFTY' else underlying
            )
            indicators = {}
            if candles:
                ai_resp = await client.post(
                    f'{self.ai_url}/ai/indicators',
                    json={'symbol': underlying, 'candles': candles}
                )
                if ai_resp.status_code == 200:
                    indicators = ai_resp.json().get('indicators', {})
                    indicators['composite_score'] = ai_resp.json().get('composite_score', 50)

        call = self.generator.generate_fo_call(
            underlying=underlying,
            spot_price=spot,
            chain_data=chain_data,
            indicators=indicators,
            fo_analysis=fo_analysis,
        )
        if call and call.confidence >= 75:
            print(f'[Scanner] ✅ {underlying} F&O → {call.direction} @ {call.confidence:.0f}%')
            return call
        return None

    # ── Call Tracker ──────────────────────────────────────────────────────────

    async def track_open_calls(self):
        """Check all open calls against current price. Send alerts on hits."""
        if not self.open_calls:
            return

        for call_id, call in list(self.open_calls.items()):
            try:
                price = await self._get_current_price(call.symbol)
                if not price:
                    continue

                event = None
                if call.direction in ('BUY', 'BUY_CALL'):
                    if price >= call.target2 and call.target2:
                        event = 'TARGET2_HIT'
                    elif price >= call.target1:
                        event = 'TARGET1_HIT'
                    elif price <= call.stop_loss:
                        event = 'SL_HIT'
                else:  # SELL / BUY_PUT
                    if price <= call.target2 and call.target2:
                        event = 'TARGET2_HIT'
                    elif price <= call.target1:
                        event = 'TARGET1_HIT'
                    elif price >= call.stop_loss:
                        event = 'SL_HIT'

                if event:
                    call.status = event
                    call.outcome_pct = round(
                        ((price - call.current_price) / call.current_price * 100)
                        * (1 if call.direction in ('BUY','BUY_CALL') else -1), 2
                    )
                    await self.whatsapp.send_call_update(call, event, price)
                    del self.open_calls[call_id]
                    self._save_all_calls()

            except Exception as e:
                print(f'[Tracker] Error tracking {call_id}: {e}')

    # ── Morning Briefing ──────────────────────────────────────────────────────

    async def send_morning_briefing(self):
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                idx_resp = await client.get(f'{self.node_url}/api/indices')
                indices  = idx_resp.json().get('indices', [])

            nifty  = next((i for i in indices if i['name'] == 'NIFTY 50'), {})
            bnifty = next((i for i in indices if i['name'] == 'BANKNIFTY'), {})

            def fmt_idx(i):
                val = i.get('value', 0)
                chg = i.get('changePct', 0)
                return {
                    'value': f'₹{val:,.2f}',
                    'change': f'{"+' if chg >= 0 else ""}{chg:.2f}%'
                }

            briefing = {
                'nifty':      fmt_idx(nifty),
                'banknifty':  fmt_idx(bnifty),
                'fii_action': 'Check NSE FII data at nseindia.com',
            }
            await self.whatsapp.send_morning_briefing(briefing)
        except Exception as e:
            print(f'[Scanner] Morning briefing error: {e}')

    # ── EOD Summary ───────────────────────────────────────────────────────────

    async def send_eod_summary(self):
        today_calls = [c for c in self.open_calls.values()
                       if c.generated_at[:10] == datetime.now().strftime('%Y-%m-%d')]
        hits   = sum(1 for c in today_calls if 'HIT' in c.status and 'SL' not in c.status)
        sl_hit = sum(1 for c in today_calls if 'SL' in c.status)
        total  = len(today_calls)

        msg = (
            f"📊 *End of Day Summary — {datetime.now().strftime('%d %b')}*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📋 Calls generated today: {total}\n"
            f"✅ Targets hit: {hits}\n"
            f"🛑 SL hit: {sl_hit}\n"
            f"⏳ Still open: {total - hits - sl_hit}\n"
            f"🎯 Accuracy: {(hits/total*100):.0f}%" if total > 0 else "No calls today\n" +
            f"\n_Market closed. See you tomorrow at 9:00 AM! 🌅_"
        )
        await self.whatsapp.send_scan_summary([], 0)

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def _fetch_candles(self, symbol: str) -> list[dict]:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f'{self.node_url}/api/candles/{symbol}',
                    params={'interval': 'ONE_DAY', 'exchange': 'NSE'}
                )
                return resp.json().get('candles', [])
        except Exception:
            return []

    async def _get_current_price(self, symbol: str) -> Optional[float]:
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.get(f'{self.node_url}/api/quote/{symbol}')
                return resp.json().get('quote', {}).get('ltp')
        except Exception:
            return None

    def _is_duplicate(self, call: Call) -> bool:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=1)
        for existing in self.open_calls.values():
            if (existing.symbol == call.symbol and
                existing.direction == call.direction and
                datetime.fromisoformat(existing.generated_at) > cutoff):
                return True
        return False

    def _save_call(self, call: Call):
        self.open_calls[call.call_id] = call
        self._save_all_calls()

    def _save_all_calls(self):
        data = {cid: vars(c) for cid, c in self.open_calls.items()}
        self.call_log_path.write_text(json.dumps(data, indent=2, default=str))

    def _load_open_calls(self):
        if self.call_log_path.exists():
            try:
                data = json.loads(self.call_log_path.read_text())
                for cid, d in data.items():
                    if d.get('status') == 'OPEN':
                        self.open_calls[cid] = Call(**d)
            except Exception:
                pass
