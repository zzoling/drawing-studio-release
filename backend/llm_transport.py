"""Keep-alive Jupyter WS proxy pool, chunked payload staging, and SSE keepalive streaming for LLM."""
from __future__ import annotations

import asyncio
import base64
import json
import struct
import sys
import time
import uuid
import zlib
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

import httpx
from websockets.asyncio.client import connect as _default_connect

from .runtime import AdapterError

MAX_PROXY_KERNELS = 4
PROXY_KERNEL_VERIFIED_TTL = 30.0
PAYLOAD_ZLIB_MIN_BYTES = 4096
REMOTE_PAYLOAD_THRESHOLD_BYTES = 1_500_000
REMOTE_PAYLOAD_CHUNK_BYTES = 750_000
STREAM_QUEUE_MAXSIZE = 128
SSE_KEEPALIVE_INTERVAL = 15.0

HTTP_PROXY_CODE = '''
import base64 as _b64, json as _json, os as _os, requests as _requests, zlib as _zlib
_payload_path = globals().get('PAYLOAD_PATH')
if _payload_path:
    try:
        with open(_payload_path, 'rb') as _pf:
            _raw_spec = _pf.read()
    finally:
        try:
            _os.unlink(_payload_path)
        except OSError:
            pass
else:
    _raw_spec = _b64.b64decode(PAYLOAD)
if globals().get('PAYLOAD_ZLIB'):
    _raw_spec = _zlib.decompress(_raw_spec)
_d = _json.loads(_raw_spec)
_u = 'http://127.0.0.1:18080/' + _d['path'].lstrip('/')
_r = _requests.request(
    _d['method'],
    _u,
    params=_d.get('params'),
    json=_d.get('json'),
    data=_b64.b64decode(_d['data']) if _d.get('data') is not None else None,
    headers=_d.get('headers') or {},
    timeout=(20, _d['timeout']),
)
print('LLM_HTTP:' + _json.dumps({
    'status': _r.status_code,
    'headers': {k: v for k, v in _r.headers.items() if k.lower() in ('content-type', 'cache-control')},
    'body': _b64.b64encode(_r.content).decode('ascii'),
}), flush=True)
'''

STREAM_PROXY_CODE = '''
import base64 as _b64, json as _json, os as _os, requests as _requests, zlib as _zlib
_payload_path = globals().get('PAYLOAD_PATH')
if _payload_path:
    try:
        with open(_payload_path, 'rb') as _pf:
            _raw_spec = _pf.read()
    finally:
        try:
            _os.unlink(_payload_path)
        except OSError:
            pass
else:
    _raw_spec = _b64.b64decode(PAYLOAD)
if globals().get('PAYLOAD_ZLIB'):
    _raw_spec = _zlib.decompress(_raw_spec)
_d = _json.loads(_raw_spec)
_u = 'http://127.0.0.1:18080/' + _d['path'].lstrip('/')
with _requests.request(
    _d['method'],
    _u,
    json=_d.get('json'),
    headers=_d.get('headers') or {},
    stream=True,
    timeout=(20, _d['timeout']),
) as _r:
    print('LLM_HEAD:' + _json.dumps({
        'status': _r.status_code,
        'content_type': _r.headers.get('content-type', 'text/event-stream; charset=utf-8'),
    }), flush=True)
    for _chunk in _r.iter_content(chunk_size=None):
        if _chunk:
            print('LLM_DATA:' + _b64.b64encode(_chunk).decode('ascii'), flush=True)
print('LLM_END', flush=True)
'''


def _runtime_mod_attr(name: str, default):
    """Resolve monkeypatchable attributes from backend.llm_runtime when loaded."""
    mod = sys.modules.get('backend.llm_runtime')
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def _ws_is_open(ws) -> bool:
    if ws is None:
        return False
    state = getattr(ws, 'state', None)
    if state is not None:
        name = getattr(state, 'name', None)
        if name is not None:
            return name == 'OPEN'
        return state == 1
    if getattr(ws, 'closed', None) is not None:
        return not bool(ws.closed)
    return getattr(ws, 'close_code', None) is None


def _slot_kid(slot) -> str:
    return slot['kid'] if isinstance(slot, dict) else str(slot)


def _encode_proxy_payload(spec: dict) -> tuple[bytes, bool]:
    raw = json.dumps(spec).encode('utf-8')
    min_bytes = int(_runtime_mod_attr('PAYLOAD_ZLIB_MIN_BYTES', PAYLOAD_ZLIB_MIN_BYTES))
    if len(raw) >= min_bytes:
        compressed = zlib.compress(raw, level=1)
        if len(compressed) < len(raw):
            return compressed, True
    return raw, False


class _StreamBody:
    """Bounded SSE-keepalive async byte iterator with eager pump cancellation on aclose()."""

    def __init__(
        self,
        chunk_queue: asyncio.Queue,
        pump_task: asyncio.Task,
        *,
        content_type: str,
        keepalive_interval: float | None = None,
    ):
        self._queue = chunk_queue
        self._pump_task = pump_task
        self._is_sse = 'text/event-stream' in (content_type or '').lower()
        default_ka = _runtime_mod_attr('SSE_KEEPALIVE_INTERVAL', SSE_KEEPALIVE_INTERVAL)
        self._keepalive = float(default_ka if keepalive_interval is None else keepalive_interval)
        self._saw_eof = False
        self._closed = False

    def __aiter__(self):
        return self

    async def __anext__(self) -> bytes:
        if self._closed or self._saw_eof:
            raise StopAsyncIteration
        while True:
            try:
                if self._is_sse:
                    chunk = await asyncio.wait_for(self._queue.get(), timeout=self._keepalive)
                else:
                    chunk = await self._queue.get()
            except asyncio.TimeoutError:
                if self._pump_task.done() and self._queue.empty():
                    self._saw_eof = True
                    await self.aclose()
                    raise StopAsyncIteration from None
                return b': keep-alive\n\n'
            if chunk is None:
                self._saw_eof = True
                await self.aclose()
                raise StopAsyncIteration
            return chunk

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if not self._saw_eof and not self._pump_task.done():
                self._pump_task.cancel()
            await asyncio.gather(self._pump_task, return_exceptions=True)
        except BaseException:
            pass


def _pack(message: dict) -> bytes:
    body = json.dumps(message).encode()
    return b'\x00\x00\x00\x02\x00\x00\x00\x0c' + (12 + len(body)).to_bytes(4, 'big') + body


def _unpack(raw):
    if isinstance(raw, str):
        return json.loads(raw)
    if len(raw) < 8:
        raise AdapterError('无效Jupyter帧')
    count = int.from_bytes(raw[:4], 'big')
    if not 1 <= count <= (len(raw) - 4) // 4:
        raise AdapterError('无效Jupyter帧偏移')
    offsets = struct.unpack('>' + 'I' * count, raw[4:4 * (count + 1)])
    if offsets[0] < 4 * (count + 1) or list(offsets) != sorted(offsets) or offsets[-1] > len(raw):
        raise AdapterError('无效Jupyter帧范围')
    return json.loads(raw[offsets[0]:offsets[1] if count > 1 else len(raw)])


class LlmProxyTransportMixin:
    """Mixin providing keep-alive WS kernel pooling, chunked staging, and HTTP/SSE proxy transport."""

    def _init_proxy_transport(self):
        max_kernels = max(1, int(_runtime_mod_attr('MAX_PROXY_KERNELS', MAX_PROXY_KERNELS)))
        self._proxy_pool_lock = asyncio.Lock()
        self._proxy_sem = asyncio.Semaphore(max_kernels)
        self._proxy_idle: list[dict] = []
        self._proxy_all: set[str] = set()
        self._proxy_http_client: httpx.AsyncClient | None = None
        self._proxy_http_loop = None
        self._prewarm_task: asyncio.Task | None = None

    def _get_proxy_http_client(self) -> httpx.AsyncClient:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if (
            self._proxy_http_client is None
            or getattr(self._proxy_http_client, 'is_closed', False)
            or (loop is not None and self._proxy_http_loop is not loop)
        ):
            self._proxy_http_client = httpx.AsyncClient(timeout=20.0)
            self._proxy_http_loop = loop
        return self._proxy_http_client

    async def _close_slot_ws(self, slot):
        if not isinstance(slot, dict):
            return
        ws_cm = slot.pop('ws_cm', None)
        ws = slot.pop('ws', None)
        try:
            if ws_cm is not None and hasattr(ws_cm, '__aexit__'):
                await asyncio.wait_for(ws_cm.__aexit__(None, None, None), timeout=3.0)
            elif ws is not None and hasattr(ws, 'close'):
                await asyncio.wait_for(ws.close(), timeout=3.0)
        except Exception:
            pass

    def _schedule_close_proxy_pool(self):
        prewarm = self._prewarm_task
        self._prewarm_task = None
        if prewarm and not prewarm.done():
            prewarm.cancel()
        idle = list(self._proxy_idle)
        self._proxy_idle.clear()
        self._proxy_all.clear()
        client = self._proxy_http_client
        self._proxy_http_client = None
        self._proxy_http_loop = None
        if idle or client is not None:
            try:
                loop = asyncio.get_running_loop()
                async def _cleanup():
                    for s in idle:
                        await self._close_slot_ws(s)
                    if client is not None and not getattr(client, 'is_closed', False):
                        try:
                            await client.aclose()
                        except Exception:
                            pass
                loop.create_task(_cleanup())
            except RuntimeError:
                pass

    async def _close_proxy_pool(self):
        prewarm = self._prewarm_task
        self._prewarm_task = None
        if prewarm and not prewarm.done():
            prewarm.cancel()
            await asyncio.gather(prewarm, return_exceptions=True)
        async with self._proxy_pool_lock:
            idle = list(self._proxy_idle)
            self._proxy_idle.clear()
            self._proxy_all.clear()
        for s in idle:
            await self._close_slot_ws(s)
        client = self._proxy_http_client
        self._proxy_http_client = None
        self._proxy_http_loop = None
        if client is not None and not getattr(client, 'is_closed', False):
            try:
                await client.aclose()
            except Exception:
                pass

    def _schedule_prewarm(self, target_count: int | None = None):
        if self.handle.get('state') != 'ready' or not self.handle.get('endpoint'):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if self._prewarm_task is not None and not self._prewarm_task.done():
            return
        active_cfg = self._active_config() if hasattr(self, '_active_config') else (self._config or {})
        cfg_parallel = int((active_cfg or {}).get('parallel') or 1)
        max_kernels = max(1, int(_runtime_mod_attr('MAX_PROXY_KERNELS', MAX_PROXY_KERNELS)))
        goal = min(max_kernels, max(1, int(target_count or cfg_parallel)))

        async def _worker():
            try:
                for step in range(goal):
                    if self.handle.get('state') != 'ready' or not self.handle.get('endpoint'):
                        return
                    async with self._proxy_pool_lock:
                        cur_count = len(self._proxy_idle)
                    if cur_count >= goal:
                        return
                    if step > 0:
                        await asyncio.sleep(0.3)
                    url = self.handle.get('proxy_url')
                    token = self.handle.get('proxy_token')
                    if not (url and token and self.handle.get('proxy_expires_at', 0) > time.time() + 120):
                        url, token = await self._connection()
                    slot = await self._acquire_proxy_slot(url, token)
                    healthy = False
                    try:
                        await self._ensure_slot_ws(slot, url, token)
                        healthy = True
                    finally:
                        await asyncio.shield(self._release_proxy_slot(slot, healthy=healthy, url=url, token=token, allow_prewarm=False))
            except (Exception, asyncio.CancelledError):
                return

        self._prewarm_task = loop.create_task(_worker())

    async def _acquire_proxy_slot(self, url: str, token: str) -> dict:
        if '_acquire_proxy_kernel' in self.__dict__:
            kid = await self._acquire_proxy_kernel(url, token)
            return {'kid': kid, 'ws': None, 'ws_cm': None, 'session': uuid.uuid4().hex, 'url': url, 'token': token, 'verified_at': 0.0}

        params = {'colab-runtime-proxy-token': token, 'authuser': '0'}
        headers = {'X-Colab-Client-Agent': 'colab-cli', 'X-Colab-Runtime-Proxy-Token': token}
        client = self._get_proxy_http_client()

        while True:
            async with self._proxy_pool_lock:
                cand = self._proxy_idle.pop() if self._proxy_idle else None
            if cand is None:
                break
            slot = (
                cand
                if isinstance(cand, dict)
                else {'kid': str(cand), 'ws': None, 'ws_cm': None, 'session': uuid.uuid4().hex, 'url': url, 'token': token, 'verified_at': 0.0}
            )
            kid = slot['kid']
            same_conn = slot.get('url') == url and slot.get('token') == token
            verified_ttl = float(_runtime_mod_attr('PROXY_KERNEL_VERIFIED_TTL', PROXY_KERNEL_VERIFIED_TTL))
            if same_conn and (_ws_is_open(slot.get('ws')) or (time.monotonic() - float(slot.get('verified_at') or 0.0)) < verified_ttl):
                return slot
            if not same_conn:
                await self._close_slot_ws(slot)
                slot['url'] = url
                slot['token'] = token
            try:
                r = await client.get(url + '/api/kernels/' + quote(kid, safe=''), params=params, headers=headers, timeout=15.0)
                if r.status_code == 200:
                    slot['verified_at'] = time.monotonic()
                    return slot
            except httpx.HTTPError:
                pass
            await self._close_slot_ws(slot)
            async with self._proxy_pool_lock:
                self._proxy_all.discard(kid)

        r = await client.post(url + '/api/kernels', json={'name': 'python3'}, params=params, headers=headers, timeout=20.0)
        if r.status_code not in (200, 201):
            raise AdapterError(f'创建代理内核失败（HTTP {r.status_code}）')
        kid = r.json()['id']
        async with self._proxy_pool_lock:
            self._proxy_all.add(kid)
        return {'kid': kid, 'ws': None, 'ws_cm': None, 'session': uuid.uuid4().hex, 'url': url, 'token': token, 'verified_at': time.monotonic()}

    async def _ensure_slot_ws(self, slot: dict, url: str, token: str):
        ws = slot.get('ws')
        if _ws_is_open(ws) and slot.get('url') == url and slot.get('token') == token:
            return ws
        await self._close_slot_ws(slot)
        params = {'colab-runtime-proxy-token': token, 'authuser': '0'}
        ws_headers = {'X-Colab-Client-Agent': 'colab-cli', 'X-Colab-Runtime-Proxy-Token': token}
        if not slot.get('session'):
            slot['session'] = uuid.uuid4().hex
        ws_url = (
            url.replace('https://', 'wss://', 1).replace('http://', 'ws://', 1)
            + '/api/kernels/' + quote(slot['kid'], safe='')
            + '/channels?' + urlencode({**params, 'session_id': slot['session']})
        )
        ws_connect = _runtime_mod_attr('connect', _default_connect)
        cm = ws_connect(
            ws_url,
            additional_headers=ws_headers,
            open_timeout=30,
            ping_interval=15,
            ping_timeout=8,
            max_size=None,
        )
        ws = await cm.__aenter__()
        slot['ws_cm'] = cm
        slot['ws'] = ws
        slot['url'] = url
        slot['token'] = token
        slot['verified_at'] = time.monotonic()
        return ws

    async def _release_proxy_slot(self, slot: dict, *, healthy: bool, url: str, token: str, allow_prewarm: bool = True):
        kid = _slot_kid(slot)
        if '_release_proxy_kernel' in self.__dict__:
            if not healthy and isinstance(slot, dict):
                await self._close_slot_ws(slot)
            await self._release_proxy_kernel(kid, healthy=healthy, url=url, token=token)
            if allow_prewarm and not healthy and self.handle.get('state') == 'ready' and not self._proxy_idle:
                self._schedule_prewarm(1)
            return

        if not healthy:
            if isinstance(slot, dict):
                await self._close_slot_ws(slot)
            params = {'colab-runtime-proxy-token': token, 'authuser': '0'}
            headers = {'X-Colab-Client-Agent': 'colab-cli', 'X-Colab-Runtime-Proxy-Token': token}
            client = self._get_proxy_http_client()
            try:
                await client.post(url + '/api/kernels/' + quote(kid, safe='') + '/interrupt', params=params, headers=headers, timeout=8.0)
            except Exception:
                pass
            try:
                await client.delete(url + '/api/kernels/' + quote(kid, safe=''), params=params, headers=headers, timeout=8.0)
            except Exception:
                pass
            async with self._proxy_pool_lock:
                self._proxy_all.discard(kid)
                pool_empty = not self._proxy_idle
            if allow_prewarm and pool_empty and self.handle.get('state') == 'ready':
                self._schedule_prewarm(1)
            return

        if isinstance(slot, dict) and slot.get('ws') is not None and not _ws_is_open(slot.get('ws')):
            await self._close_slot_ws(slot)
        slot['verified_at'] = time.monotonic()
        returned = False
        max_kernels = max(1, int(_runtime_mod_attr('MAX_PROXY_KERNELS', MAX_PROXY_KERNELS)))
        async with self._proxy_pool_lock:
            if len(self._proxy_idle) < max_kernels:
                self._proxy_idle.append(slot)
                returned = True
            else:
                self._proxy_all.discard(kid)
        if not returned and isinstance(slot, dict):
            await self._close_slot_ws(slot)

    async def _acquire_proxy_kernel(self, url: str, token: str) -> str:
        slot = await self._acquire_proxy_slot(url, token)
        return slot['kid']

    async def _release_proxy_kernel(self, kid: str, *, healthy: bool, url: str, token: str):
        await self._release_proxy_slot({'kid': kid, 'ws': None, 'ws_cm': None}, healthy=healthy, url=url, token=token)

    async def _run_proxy_cell_slot(self, slot: dict, url: str, token: str, code: str, *, timeout: float) -> dict:
        session = slot.get('session') or uuid.uuid4().hex
        slot['session'] = session
        msgid = uuid.uuid4().hex
        message = {
            'header': {
                'msg_id': msgid, 'session': session, 'username': 'drawing-studio-llm-proxy',
                'date': datetime.now(timezone.utc).isoformat(), 'msg_type': 'execute_request', 'version': '5.3',
            },
            'parent_header': {}, 'metadata': {}, 'channel': 'shell',
            'content': {'code': code, 'silent': False, 'store_history': False, 'user_expressions': {}, 'allow_stdin': False, 'stop_on_error': True},
        }
        stdout, stderr, error, reply, idle = [], [], None, False, False
        async with asyncio.timeout(timeout):
            ws = await self._ensure_slot_ws(slot, url, token)
            await ws.send(_pack(message))
            async for raw in ws:
                m = _unpack(raw)
                if (m.get('parent_header') or {}).get('msg_id') != msgid:
                    continue
                kind, c = (m.get('header') or {}).get('msg_type'), m.get('content') or {}
                if kind == 'stream':
                    (stderr if c.get('name') == 'stderr' else stdout).append(c.get('text', ''))
                elif kind in ('execute_result', 'display_data'):
                    stdout.append(str(c.get('data', {}).get('text/plain', '')) + '\n')
                elif kind == 'error':
                    error = {'name': c.get('ename'), 'value': c.get('evalue')}
                elif kind == 'execute_reply':
                    reply = True
                    if c.get('status') == 'error':
                        error = {'name': c.get('ename'), 'value': c.get('evalue')}
                    elif c.get('status') not in {'ok'}:
                        error = {'name': 'ExecutionAborted', 'value': c.get('status')}
                elif kind == 'status' and c.get('execution_state') == 'idle':
                    idle = True
                if reply and idle:
                    break
        if not (reply and idle):
            raise AdapterError('LLM 代理 WebSocket 连接提前关闭')
        return {'stdout': ''.join(stdout), 'stderr': ''.join(stderr), 'executionError': error}

    async def _run_proxy_cell(self, kid: str, url: str, token: str, code: str, *, timeout: float) -> dict:
        slot = {'kid': kid, 'ws': None, 'ws_cm': None, 'session': uuid.uuid4().hex, 'url': url, 'token': token, 'verified_at': 0.0}
        try:
            return await self._run_proxy_cell_slot(slot, url, token, code, timeout=timeout)
        finally:
            await self._close_slot_ws(slot)

    async def _cleanup_remote_payload(self, slot: dict, url: str, token: str, remote_path: str | None) -> None:
        if not remote_path or not isinstance(slot, dict):
            return
        cleanup_code = (
            'import os as _os\n'
            'try:\n'
            f'    _os.unlink({remote_path!r})\n'
            'except OSError:\n'
            '    pass\n'
        )
        try:
            await self._run_proxy_cell_slot(slot, url, token, cleanup_code, timeout=15.0)
        except Exception:
            pass

    async def _prepare_proxy_code(
        self,
        slot: dict,
        url: str,
        token: str,
        raw_payload: bytes,
        use_zlib: bool,
        template: str,
    ) -> tuple[str, str | None]:
        threshold = int(_runtime_mod_attr('REMOTE_PAYLOAD_THRESHOLD_BYTES', REMOTE_PAYLOAD_THRESHOLD_BYTES))
        if len(raw_payload) <= threshold:
            encoded = base64.b64encode(raw_payload).decode('ascii')
            code = (
                f'PAYLOAD = {encoded!r}\n'
                f'PAYLOAD_ZLIB = {use_zlib!r}\n'
                'PAYLOAD_PATH = None\n'
                + template
            )
            return code, None

        remote_path = f'/tmp/ds_llm_payload_{uuid.uuid4().hex}.bin'
        raw_chunk_size = _runtime_mod_attr('REMOTE_PAYLOAD_CHUNK_BYTES', REMOTE_PAYLOAD_CHUNK_BYTES)
        chunk_size = max(1, int(raw_chunk_size))
        wrote_any = False
        try:
            for offset in range(0, len(raw_payload), chunk_size):
                part_b64 = base64.b64encode(raw_payload[offset:offset + chunk_size]).decode('ascii')
                mode = 'wb' if offset == 0 else 'ab'
                write_code = (
                    'import base64 as _b64\n'
                    f'with open({remote_path!r}, {mode!r}) as _pf:\n'
                    f'    _pf.write(_b64.b64decode({part_b64!r}))\n'
                )
                chunk_res = await self._run_proxy_cell_slot(slot, url, token, write_code, timeout=30.0)
                wrote_any = True
                if chunk_res.get('executionError'):
                    err = chunk_res['executionError']
                    raise AdapterError(f"LLM 分片写入失败：{err.get('value') or err.get('name')}")
        except Exception:
            if wrote_any:
                await self._cleanup_remote_payload(slot, url, token, remote_path)
            raise

        code = (
            'PAYLOAD = None\n'
            f'PAYLOAD_ZLIB = {use_zlib!r}\n'
            f'PAYLOAD_PATH = {remote_path!r}\n'
            + template
        )
        return code, remote_path

    async def proxy_http(self, method: str, path: str, *, payload: dict | None = None, query: dict | None = None, headers: dict | None = None, timeout: float = 300.0) -> tuple[int, dict, bytes]:
        if self.handle.get('state') != 'ready':
            raise AdapterError('大模型服务未就绪，请先在「大模型」页启动 GPU')
        self.touch_activity()
        self._active_requests += 1
        self._request_count += 1
        try:
            url, token = await self._connection()
            spec = {
                'method': str(method or 'GET').upper(),
                'path': path,
                'params': query,
                'json': payload,
                'headers': headers or {},
                'timeout': float(timeout),
            }
            raw_payload, use_zlib = _encode_proxy_payload(spec)
            async with self._proxy_sem:
                res = None
                for attempt in range(2):
                    slot = await self._acquire_proxy_slot(url, token)
                    healthy = False
                    sent = False
                    remote_path = None
                    try:
                        code, remote_path = await self._prepare_proxy_code(
                            slot, url, token, raw_payload, use_zlib, HTTP_PROXY_CODE,
                        )
                        session = slot.get('session') or uuid.uuid4().hex
                        slot['session'] = session
                        msgid = uuid.uuid4().hex
                        message = {
                            'header': {
                                'msg_id': msgid, 'session': session, 'username': 'drawing-studio-llm-proxy',
                                'date': datetime.now(timezone.utc).isoformat(), 'msg_type': 'execute_request', 'version': '5.3',
                            },
                            'parent_header': {}, 'metadata': {}, 'channel': 'shell',
                            'content': {'code': code, 'silent': False, 'store_history': False, 'user_expressions': {}, 'allow_stdin': False, 'stop_on_error': True},
                        }
                        stdout, stderr, error, reply, idle = [], [], None, False, False
                        async with asyncio.timeout(timeout + 20.0):
                            ws = await self._ensure_slot_ws(slot, url, token)
                            await ws.send(_pack(message))
                            sent = True
                            async for raw in ws:
                                m = _unpack(raw)
                                if (m.get('parent_header') or {}).get('msg_id') != msgid:
                                    continue
                                kind, c = (m.get('header') or {}).get('msg_type'), m.get('content') or {}
                                if kind == 'stream':
                                    (stderr if c.get('name') == 'stderr' else stdout).append(c.get('text', ''))
                                elif kind in ('execute_result', 'display_data'):
                                    stdout.append(str(c.get('data', {}).get('text/plain', '')) + '\n')
                                elif kind == 'error':
                                    error = {'name': c.get('ename'), 'value': c.get('evalue')}
                                elif kind == 'execute_reply':
                                    reply = True
                                    if c.get('status') == 'error':
                                        error = {'name': c.get('ename'), 'value': c.get('evalue')}
                                    elif c.get('status') not in {'ok'}:
                                        error = {'name': 'ExecutionAborted', 'value': c.get('status')}
                                elif kind == 'status' and c.get('execution_state') == 'idle':
                                    idle = True
                                if reply and idle:
                                    break
                        if not (reply and idle):
                            raise AdapterError('LLM 代理 WebSocket 连接提前关闭')
                        res = {'stdout': ''.join(stdout), 'stderr': ''.join(stderr), 'executionError': error}
                        healthy = error is None
                        break
                    except asyncio.CancelledError:
                        if remote_path and not sent:
                            await asyncio.shield(self._cleanup_remote_payload(slot, url, token, remote_path))
                        raise
                    except Exception:
                        if remote_path and not sent:
                            await asyncio.shield(self._cleanup_remote_payload(slot, url, token, remote_path))
                        if sent or attempt == 1:
                            raise
                        await asyncio.shield(self._release_proxy_slot(slot, healthy=False, url=url, token=token, allow_prewarm=False))
                        slot = None
                        continue
                    finally:
                        if slot is not None:
                            await asyncio.shield(self._release_proxy_slot(slot, healthy=healthy, url=url, token=token, allow_prewarm=sent))
            if res.get('executionError'):
                err = res['executionError']
                raise AdapterError(f"LLM 请求代理错误：{err.get('value') or err.get('name')}")
            line = next((ln for ln in res['stdout'].splitlines() if ln.startswith('LLM_HTTP:')), None)
            if not line:
                raise AdapterError('LLM 代理未返回有效响应')
            parsed = json.loads(line[len('LLM_HTTP:'):])
            self.touch_activity()
            return int(parsed.get('status') or 502), dict(parsed.get('headers') or {}), base64.b64decode(parsed.get('body') or '')
        finally:
            self._active_requests = max(0, self._active_requests - 1)

    async def open_stream(self, method: str, path: str, *, payload: dict | None = None, headers: dict | None = None, timeout: float = 600.0):
        """Start streaming an OpenAI request via keep-alive proxy WS; returns (status, content_type, _StreamBody)."""
        if self.handle.get('state') != 'ready':
            raise AdapterError('大模型服务未就绪，请先在「大模型」页启动 GPU')

        self.touch_activity()
        self._active_requests += 1
        self._request_count += 1
        handed_off = False
        sem_released = True
        try:
            url, token = await self._connection()
            spec = {
                'method': str(method or 'POST').upper(),
                'path': path,
                'json': payload,
                'headers': headers or {},
                'timeout': float(timeout),
            }
            raw_payload, use_zlib = _encode_proxy_payload(spec)

            await self._proxy_sem.acquire()
            sem_released = False
            slot = await self._acquire_proxy_slot(url, token)

            queue_maxsize = max(1, int(_runtime_mod_attr('STREAM_QUEUE_MAXSIZE', STREAM_QUEUE_MAXSIZE)))
            chunk_queue: asyncio.Queue = asyncio.Queue(maxsize=queue_maxsize)
            loop = asyncio.get_running_loop()
            head_future = loop.create_future()

            async def _pump():
                nonlocal sem_released, slot
                healthy = False
                sent_any = False
                try:
                    for attempt in range(2):
                        if slot is None:
                            slot = await self._acquire_proxy_slot(url, token)
                        buf = ''
                        reply = False
                        idle = False
                        sent = False
                        remote_path = None
                        try:
                            code, remote_path = await self._prepare_proxy_code(
                                slot, url, token, raw_payload, use_zlib, STREAM_PROXY_CODE,
                            )
                            session = slot.get('session') or uuid.uuid4().hex
                            slot['session'] = session
                            msgid = uuid.uuid4().hex
                            message = {
                                'header': {
                                    'msg_id': msgid, 'session': session, 'username': 'drawing-studio-llm-stream',
                                    'date': datetime.now(timezone.utc).isoformat(), 'msg_type': 'execute_request', 'version': '5.3',
                                },
                                'parent_header': {}, 'metadata': {}, 'channel': 'shell',
                                'content': {'code': code, 'silent': False, 'store_history': False, 'user_expressions': {}, 'allow_stdin': False, 'stop_on_error': True},
                            }
                            async with asyncio.timeout(timeout + 30.0):
                                ws = await self._ensure_slot_ws(slot, url, token)
                                await ws.send(_pack(message))
                                sent = True
                                sent_any = True
                                async for raw in ws:
                                    m = _unpack(raw)
                                    if (m.get('parent_header') or {}).get('msg_id') != msgid:
                                        continue
                                    kind, c = (m.get('header') or {}).get('msg_type'), m.get('content') or {}
                                    if kind == 'stream' and c.get('name') != 'stderr':
                                        buf += c.get('text', '')
                                        while '\n' in buf:
                                            ln, buf = buf.split('\n', 1)
                                            ln = ln.rstrip('\r')
                                            if ln.startswith('LLM_HEAD:'):
                                                info = json.loads(ln[len('LLM_HEAD:'):])
                                                if not head_future.done():
                                                    head_future.set_result((int(info.get('status') or 200), str(info.get('content_type') or 'text/event-stream; charset=utf-8')))
                                            elif ln.startswith('LLM_DATA:'):
                                                self.touch_activity()
                                                await chunk_queue.put(base64.b64decode(ln[len('LLM_DATA:'):]))
                                            elif ln == 'LLM_END':
                                                healthy = True
                                    elif kind == 'error':
                                        err_msg = f"{c.get('ename', 'Error')}: {c.get('evalue', '')}".strip(': ')
                                        if not head_future.done():
                                            head_future.set_exception(AdapterError(err_msg or 'LLM 流式请求异常'))
                                    elif kind == 'execute_reply':
                                        reply = True
                                        if c.get('status') == 'error' and not head_future.done():
                                            head_future.set_exception(AdapterError(c.get('evalue') or 'LLM 流式执行失败'))
                                        elif c.get('status') == 'ok':
                                            healthy = True
                                    elif kind == 'status' and c.get('execution_state') == 'idle':
                                        idle = True
                                    if reply and idle:
                                        break
                            if not (reply and idle):
                                healthy = False
                            break
                        except asyncio.CancelledError:
                            if remote_path and not sent:
                                await asyncio.shield(self._cleanup_remote_payload(slot, url, token, remote_path))
                            raise
                        except Exception:
                            if remote_path and not sent:
                                await asyncio.shield(self._cleanup_remote_payload(slot, url, token, remote_path))
                            if sent or attempt == 1:
                                raise
                            bad_slot = slot
                            slot = None
                            try:
                                await asyncio.shield(self._release_proxy_slot(bad_slot, healthy=False, url=url, token=token, allow_prewarm=False))
                            except BaseException:
                                pass
                            continue
                    if not head_future.done():
                        head_future.set_exception(AdapterError('LLM 流式响应未返回头信息'))
                except BaseException as exc:
                    if not head_future.done():
                        head_future.set_exception(exc)
                finally:
                    self._active_requests = max(0, self._active_requests - 1)
                    self.touch_activity()
                    rel_slot = slot
                    slot = None
                    if rel_slot is not None:
                        try:
                            await asyncio.shield(self._release_proxy_slot(rel_slot, healthy=healthy, url=url, token=token, allow_prewarm=sent_any))
                        except BaseException:
                            pass
                    if not sem_released:
                        sem_released = True
                        self._proxy_sem.release()
                    try:
                        chunk_queue.put_nowait(None)
                    except asyncio.QueueFull:
                        try:
                            chunk_queue.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                        try:
                            chunk_queue.put_nowait(None)
                        except BaseException:
                            pass
                    except BaseException:
                        pass

            pump_task = asyncio.create_task(_pump())
            handed_off = True
        except BaseException:
            if not sem_released:
                sem_released = True
                self._proxy_sem.release()
            if not handed_off:
                self._active_requests = max(0, self._active_requests - 1)
            raise

        try:
            status_code, content_type = await head_future
        except BaseException:
            if not pump_task.done():
                pump_task.cancel()
            await asyncio.gather(pump_task, return_exceptions=True)
            raise

        return status_code, content_type, _StreamBody(chunk_queue, pump_task, content_type=content_type)
