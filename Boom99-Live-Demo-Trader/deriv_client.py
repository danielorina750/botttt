"""Deriv current Options REST+WebSocket API transport."""
import asyncio
import json
import logging
from urllib.parse import urlparse
import aiohttp
import websockets

LOG = logging.getLogger('trader')
BASE_URL = 'https://api.derivws.com'


class DerivError(RuntimeError):
    pass


async def authenticated_ws_url(token, app_id, account_id):
    headers = {'Authorization': f'Bearer {token}', 'Deriv-App-ID': app_id}
    url = f'{BASE_URL}/trading/v1/options/accounts/{account_id}/otp'
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.post(url, headers=headers) as resp:
            data = await resp.json(content_type=None)
            if resp.status != 200 or 'data' not in data or not data['data'].get('url'):
                errors = data.get('errors') or []
                msg = errors[0].get('message', '') if errors else str(data)[:400]
                raise DerivError(f'OTP request rejected ({resp.status}): {msg}')
            result = data['data']['url']
            parsed = urlparse(result)
            if parsed.scheme != 'wss' or parsed.hostname not in {'api.derivws.com', 'staging-api.derivws.com'}:
                raise DerivError('Unexpected authenticated WebSocket host')
            if '/ws/demo' not in parsed.path:
                raise DerivError('Refusing non-demo WebSocket. Check DERIV_ACCOUNT_ID.')
            return result


async def list_demo_accounts(token, app_id):
    headers = {'Authorization': f'Bearer {token}', 'Deriv-App-ID': app_id}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        async with session.get(f'{BASE_URL}/trading/v1/options/accounts', headers=headers) as resp:
            result = await resp.json(content_type=None)
            if resp.status != 200:
                raise DerivError(f'Account lookup failed ({resp.status}): {str(result)[:300]}')
            return result


class WSClient:
    def __init__(self, ws):
        self.ws = ws
        self.ids = 0
        self.pending = {}
        self.events = asyncio.Queue(maxsize=1000)
        self.receiver_task = asyncio.create_task(self._receiver())

    async def _receiver(self):
        try:
            async for raw in self.ws:
                message = json.loads(raw)
                req_id = message.get('req_id')
                fut = self.pending.get(req_id)
                if fut is not None and not fut.done():
                    if message.get('error'):
                        fut.set_exception(DerivError(str(message['error'].get('message', message['error']))))
                    else:
                        fut.set_result(message)
                    continue
                if message.get('error'):
                    LOG.error('Stream error: %s', message['error'].get('message'))
                    await self.events.put({'msg_type': '_stream_error', 'error': message['error']})
                    continue
                if message.get('msg_type') in ('tick', 'proposal_open_contract'):
                    await self.events.put(message)
        except Exception as exc:
            LOG.error('WebSocket receiver stopped: %s', exc)
        finally:
            for fut in self.pending.values():
                if not fut.done():
                    fut.set_exception(DerivError('Connection lost; purchase status may be unknown'))
            await self.events.put({'msg_type': '_disconnected'})

    async def request(self, payload, timeout=18):
        self.ids += 1
        req_id = self.ids
        future = asyncio.get_running_loop().create_future()
        self.pending[req_id] = future
        try:
            await self.ws.send(json.dumps({**payload, 'req_id': req_id}))
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self.pending.pop(req_id, None)

    async def close(self):
        await self.ws.close()
        if not self.receiver_task.done():
            self.receiver_task.cancel()
            try:
                await self.receiver_task
            except asyncio.CancelledError:
                pass


async def open_client(url):
    ws = await websockets.connect(url, open_timeout=20, ping_interval=20,
                                  ping_timeout=20, max_size=2**20)
    return WSClient(ws)
