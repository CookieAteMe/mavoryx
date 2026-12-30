"""Optional one-frame check of the documented public USD-M test market routes."""
import asyncio
import json
from datetime import datetime, timezone

from websockets.asyncio.client import connect

ROUTES = (
    ("demo", "demo-fstream.binance.com", "/market/ws/btcusdt@markPrice@1s"),
    ("demo", "demo-fstream.binance.com", "/public/ws/btcusdt@depth5@100ms"),
    ("hummingbot_2.18.0", "stream.binancefuture.com", "/market/stream?streams=btcusdt@markPrice@1s"),
    ("sdk_common_4.11.1", "fstream.binancefuture.com", "/market/ws/btcusdt@markPrice@1s"),
)


async def sample(profile, host, path):
    row = dict(profile=profile, host=host, path=path, authenticated=False, order_action=False)
    try:
        async with connect(f"wss://{host}{path}", open_timeout=10, close_timeout=2) as ws:
            msg = json.loads(await asyncio.wait_for(ws.recv(), 7))
            data = msg.get('data', msg)
            expected = 'depthUpdate' if '@depth' in path else 'markPriceUpdate'
            row['frame'] = {k: data[k] for k in ('e', 's', 'E', 'p', 'i', 'r', 'T', 'U', 'u') if k in data}
            row['ok'] = (data.get('e') == expected and data.get('s') == 'BTCUSDT'
                         and all(k in data for k in (('b','a') if '@depth' in path else ('p','i','r'))))
    except Exception as exc:
        row.update(ok=False, error=type(exc).__name__)
    row['observed_at'] = datetime.now(timezone.utc).isoformat()
    return row


async def main():
    rows = [await sample(*route) for route in ROUTES]
    print(json.dumps({'scope': 'public_market_first_frame_only', 'rows': rows}, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
