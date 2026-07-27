"""
NSE·BSE AI Call Engine — Main Service
Runs the scanner on schedule + exposes REST API to view calls.
"""

import os
from contextlib import asynccontextmanager
from datetime import datetime

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from services.scanner import Scanner

load_dotenv()
scanner = Scanner()


@asynccontextmanager
async def lifespan(app: FastAPI):
    print('\n📡 NSE·BSE AI Call Engine starting...')
    scanner.start()
    print(f'   WhatsApp alerts to: {os.getenv("WHATSAPP_TO_NUMBER", "NOT SET")}')
    print(f'   Confidence threshold: 75%+')
    print(f'   Scan frequency: every 15 min during market hours\n')
    yield
    scanner.scheduler.shutdown()


app = FastAPI(title='NSE·BSE Call Engine', version='1.0.0', lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])


@app.get('/health')
def health():
    return {
        'status': 'ok',
        'open_calls': len(scanner.open_calls),
        'scheduler_running': scanner.scheduler.running,
        'next_scan': str(scanner.scheduler.get_job('market_scan').next_run_time
                         if scanner.scheduler.get_job('market_scan') else 'N/A'),
    }


@app.get('/calls')
def get_calls(status: str = 'OPEN'):
    calls = [vars(c) for c in scanner.open_calls.values()
             if status == 'ALL' or c.status == status]
    return {'calls': calls, 'count': len(calls)}


@app.post('/calls/scan-now')
async def trigger_scan():
    """Manually trigger a scan (for testing)."""
    import asyncio
    asyncio.create_task(scanner.run_scan())
    return {'message': 'Scan triggered — WhatsApp alerts will arrive shortly'}


@app.post('/calls/morning-briefing')
async def trigger_briefing():
    await scanner.send_morning_briefing()
    return {'message': 'Morning briefing sent'}


@app.get('/calls/stats')
def get_stats():
    calls = list(scanner.open_calls.values())
    total = len(calls)
    t1    = sum(1 for c in calls if c.status == 'TARGET1_HIT')
    t2    = sum(1 for c in calls if c.status == 'TARGET2_HIT')
    sl    = sum(1 for c in calls if c.status == 'SL_HIT')
    hits  = t1 + t2
    return {
        'total_calls': total,
        'target_hit':  hits,
        'sl_hit':      sl,
        'open':        sum(1 for c in calls if c.status == 'OPEN'),
        'accuracy_pct': round(hits / total * 100, 1) if total > 0 else 0,
    }


if __name__ == '__main__':
    port = int(os.getenv('CALL_ENGINE_PORT', 8001))
    uvicorn.run('main:app', host='0.0.0.0', port=port, reload=False)
