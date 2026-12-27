#!/usr/bin/env python3
# Moments - jot a timestamped line into today's Trilium day note from a phone or PC.
# Copyright (C) 2026 David Hollingworth
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify it under the
# terms of the GNU Affero General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later version.
# It is distributed WITHOUT ANY WARRANTY; see the GNU AGPL for details.
#
# Python 3.8+ standard library only. See MOMENTS-INSTALL.md for set-up.
"""
How it works
  * Listens on 127.0.0.1:8787 and serves a one-box web page (installable on Android).
  * "Add" appends  <li><strong>HH:MM</strong> - text</li>  to a "Moments" list in today's
    day note, through Trilium's ETAPI. The token never leaves this process.
  * The Moments section goes directly below the Task Manager's "Tasks due" block (after
    its horizontal rule), or at the top of the note if there is no such block.
  * The page can only add a line and read today's list. It cannot read or change anything else.

Settings (environment variables)
  TRILIUM_URL         default http://127.0.0.1:8080
  ETAPI_TOKEN         the ETAPI token, or
  MOMENTS_TOKEN_FILE  path of a file holding the token (preferred; chmod 600)
  MOMENTS_HOST/PORT   default 127.0.0.1 / 8787
  MOMENTS_HEADING     default Moments
  TASKS_HEADING       default "Tasks due"
  TZ                  the time zone used for the date and the HH:MM stamp (e.g. Europe/Paris)
"""
import datetime
import html
import json
import math
import os
import re
import struct
import sys
import threading
import urllib.error
import urllib.request
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HEADING = os.environ.get('MOMENTS_HEADING', 'Moments')
TASKS_HEADING = os.environ.get('TASKS_HEADING', 'Tasks due')
MAX_LEN = 2000
_ANY_HEADING = re.compile(r'<h[1-6][\s>]', re.I)
_HR = re.compile(r'<hr\s*/?>', re.I)
_UL_END = re.compile(r'</ul>', re.I)


# ---------------------------------------------------------------- day-note editing (pure)
def _heading_re(text):
    return re.compile(r'<h3[^>]*>\s*' + re.escape(text) + r'\s*</h3>', re.I)


def render_item(hhmm, text):
    body = html.escape(text.strip(), quote=False)
    body = body.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '<br>')
    return '<li><strong>%s</strong> - %s</li>' % (hhmm, body)


def add_moment(content, hhmm, text, heading=HEADING, tasks_heading=TASKS_HEADING):
    """Return the day note's HTML with one more moment in it."""
    li = render_item(hhmm, text)
    m = _heading_re(heading).search(content)
    if m:                                               # the section exists: append to its list
        nxt = _ANY_HEADING.search(content, m.end())
        limit = nxt.start() if nxt else len(content)
        close = _UL_END.search(content, m.end(), limit)
        if close:
            return content[:close.start()] + li + content[close.start():]
        return content[:m.end()] + '<ul>' + li + '</ul>' + content[m.end():]
    block = '<h3>%s</h3><ul>%s</ul>' % (html.escape(heading), li)
    t = _heading_re(tasks_heading).search(content)
    if t:                                               # directly below the Tasks due block
        nxt = _ANY_HEADING.search(content, t.end())
        limit = nxt.start() if nxt else len(content)
        hr = _HR.search(content, t.end(), limit)
        pos = hr.end() if hr else limit
        return content[:pos] + block + content[pos:]
    return block + content                              # otherwise the very top


def list_moments(content, heading=HEADING):
    """[{'time': 'HH:MM', 'text': '...'}] from the Moments list of a day note."""
    m = _heading_re(heading).search(content)
    if not m:
        return []
    nxt = _ANY_HEADING.search(content, m.end())
    section = content[m.end(): nxt.start() if nxt else len(content)]
    out = []
    for li in re.findall(r'<li[^>]*>(.*?)</li>', section, re.S | re.I):
        t = re.match(r'\s*<strong>\s*(\d{1,2}:\d{2})\s*</strong>\s*[-\u2013\u2014]?\s*', li)
        when = t.group(1) if t else ''
        rest = li[t.end():] if t else li
        rest = re.sub(r'<br\s*/?>', '\n', rest, flags=re.I)
        rest = html.unescape(re.sub(r'<[^>]+>', '', rest)).strip()
        out.append({'time': when, 'text': rest})
    return out


# ---------------------------------------------------------------- Trilium ETAPI
class Etapi:
    def __init__(self, base, token):
        self.base = base.rstrip('/') + '/etapi'
        self.token = token

    def _call(self, method, path, body=None, ctype=None):
        req = urllib.request.Request(self.base + path, data=body, method=method)
        req.add_header('Authorization', self.token)
        if ctype:
            req.add_header('Content-Type', ctype)
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.read()

    def day_note_id(self, date):
        return json.loads(self._call('GET', '/calendar/days/' + date))['noteId']

    def get_content(self, note_id):
        return self._call('GET', '/notes/%s/content' % note_id).decode('utf-8')

    def put_content(self, note_id, content):
        self._call('PUT', '/notes/%s/content' % note_id, content.encode('utf-8'), 'text/plain; charset=utf-8')


LOCK = threading.Lock()


def today_and_now():
    n = datetime.datetime.now()
    return n.strftime('%Y-%m-%d'), n.strftime('%H:%M')


def moments_today(api):
    date, _ = today_and_now()
    return date, list_moments(api.get_content(api.day_note_id(date)))


def append_moment(api, text):
    date, hhmm = today_and_now()
    with LOCK:                                          # read-modify-write, one at a time
        nid = api.day_note_id(date)
        api.put_content(nid, add_moment(api.get_content(nid), hhmm, text))
    return moments_today(api)


# ---------------------------------------------------------------- icons (no image libraries needed)
def _png(size):
    """A blue rounded tile with a white clock-face ring, as PNG bytes."""
    bg, fg = (47, 125, 209), (255, 255, 255)
    rows = []
    c = (size - 1) / 2.0
    R, th = size * 0.30, size * 0.055
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            dx, dy = x - c, y - c
            d = math.hypot(dx, dy)
            a = 0.0
            a = max(a, 1.0 - min(1.0, abs(d - R) / th))                         # ring
            if abs(dx) < th * 0.8 and -R * 0.62 < dy < 0:                        # minute hand
                a = 1.0
            if abs(dy) < th * 0.8 and 0 < dx < R * 0.48:                         # hour hand
                a = 1.0
            px = tuple(int(bg[i] + (fg[i] - bg[i]) * a) for i in range(3))
            row += bytes(px)
        rows.append(bytes(row))
    raw = b''.join(rows)

    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0)) +
            chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


_ICON_CACHE = {}


def icon(size):
    if size not in _ICON_CACHE:
        _ICON_CACHE[size] = _png(size)
    return _ICON_CACHE[size]


# ---------------------------------------------------------------- the page
MANIFEST = json.dumps({
    'name': 'Moments', 'short_name': 'Moments', 'description': 'Quick journal lines for Trilium',
    'start_url': '/', 'scope': '/', 'display': 'standalone', 'background_color': '#1e1e1e', 'theme_color': '#2f7dd1',
    'icons': [{'src': '/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any maskable'},
              {'src': '/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any maskable'}]})

SERVICE_WORKER = "self.addEventListener('install',e=>self.skipWaiting());self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));self.addEventListener('fetch',()=>{});"

PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#2f7dd1"><link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon-192.png"><title>Moments</title>
<style>
:root{color-scheme:light dark;--bg:#fff;--fg:#1d1d1f;--mut:#6b6b73;--box:#f2f2f5;--line:#d8d8de;--acc:#2f7dd1}
@media (prefers-color-scheme:dark){:root{--bg:#1c1c1e;--fg:#ececf0;--mut:#9a9aa4;--box:#2a2a2d;--line:#3a3a3e}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:17px/1.45 system-ui,sans-serif;padding:max(14px,env(safe-area-inset-top)) 14px 40px}
main{max-width:640px;margin:0 auto}details{color:var(--mut);margin-top:6px}summary{padding:8px 0;cursor:pointer}details ul{color:var(--fg)}
textarea{width:100%;min-height:150px;resize:vertical;padding:12px;font:inherit;color:inherit;background:var(--box);border:1px solid var(--line);border-radius:12px}
.row{display:flex;gap:10px;align-items:center;margin:10px 0 18px}
button{font:inherit;font-weight:600;padding:12px 22px;border:0;border-radius:12px;background:var(--acc);color:#fff}button:disabled{opacity:.5}
#st{color:var(--mut);font-size:.9rem}#st.err{color:#d9534f}
ul{list-style:none;margin:0;padding:0}li{padding:10px 0;border-top:1px solid var(--line);white-space:pre-wrap}li b{color:var(--acc);margin-right:.5em}
.none{color:var(--mut)}
</style></head><body><main>
<textarea id="t" placeholder="What just happened?" autofocus maxlength="2000" aria-label="New moment"></textarea>
<div class="row"><button id="b">Add</button><span id="st"></span></div>
<details id="dt"><summary id="sm">Today</summary><ul id="l"></ul></details>
</main><script>
const $=id=>document.getElementById(id),t=$('t'),b=$('b'),st=$('st'),l=$('l');
function show(r){$('sm').textContent='Today ('+r.moments.length+')';l.replaceChildren();
 if(!r.moments.length){const li=document.createElement('li');li.className='none';li.textContent='Nothing yet today.';l.append(li);return}
 r.moments.forEach(m=>{const li=document.createElement('li'),s=document.createElement('b');s.textContent=m.time;li.append(s,document.createTextNode(m.text));l.append(li)})}
async function call(method,body){const r=await fetch('/api/moments',{method,headers:{'Content-Type':'application/json','X-Moments':'1'},body:body?JSON.stringify(body):undefined});
 const j=await r.json().catch(()=>({}));if(!r.ok)throw new Error(j.error||('Error '+r.status));return j}
async function load(){try{show(await call('GET'))}catch(e){st.textContent=e.message;st.className='err'}}
async function add(){const text=t.value.trim();if(!text)return;b.disabled=true;st.className='';st.textContent='Adding...';
 try{show(await call('POST',{text}));t.value='';st.textContent='Added.';t.focus()}catch(e){st.textContent=e.message;st.className='err'}b.disabled=false}
b.onclick=add;t.addEventListener('keydown',e=>{if(e.key==='Enter'&&(e.ctrlKey||e.metaKey))add()});
if('serviceWorker'in navigator)navigator.serviceWorker.register('/sw.js').catch(()=>{});
load();
</script></body></html>"""


# ---------------------------------------------------------------- HTTP server
def make_handler(api):
    class Handler(BaseHTTPRequestHandler):
        server_version = 'Moments'

        def log_message(self, fmt, *args):
            sys.stderr.write('%s %s\n' % (self.log_date_time_string(), fmt % args))

        def _send(self, code, body, ctype, extra=None):
            if isinstance(body, str):
                body = body.encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj), 'application/json; charset=utf-8')

        def _guard(self):
            """Browsers on other sites cannot send this: custom header + same-origin check."""
            if self.headers.get('X-Moments') != '1':
                self._json(403, {'error': 'Forbidden'})
                return False
            origin = self.headers.get('Origin')
            if origin and urlsplit(origin).netloc != self.headers.get('Host', ''):
                self._json(403, {'error': 'Forbidden'})
                return False
            return True

        def _reply(self):
            date, items = moments_today(api)
            self._json(200, {'date': date, 'moments': items})

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/':
                self._send(200, PAGE, 'text/html; charset=utf-8')
            elif path == '/manifest.webmanifest':
                self._send(200, MANIFEST, 'application/manifest+json')
            elif path == '/sw.js':
                self._send(200, SERVICE_WORKER, 'text/javascript', {'Service-Worker-Allowed': '/'})
            elif path in ('/icon-192.png', '/icon-512.png'):
                self._send(200, icon(192 if '192' in path else 512), 'image/png')
            elif path == '/api/moments':
                if not self._guard():
                    return
                try:
                    self._reply()
                except Exception as e:
                    self._trilium_error(e)
            else:
                self._json(404, {'error': 'Not found'})

        def do_POST(self):
            if urlsplit(self.path).path != '/api/moments':
                self._json(404, {'error': 'Not found'})
                return
            if not self._guard():
                return
            if not (self.headers.get('Content-Type') or '').startswith('application/json'):
                self._json(415, {'error': 'Send JSON'})
                return
            try:
                n = int(self.headers.get('Content-Length') or 0)
                if n > 20000:
                    self._json(413, {'error': 'Too long'})
                    return
                text = str(json.loads(self.rfile.read(n) or b'{}').get('text', '')).strip()
            except Exception:
                self._json(400, {'error': 'Bad request'})
                return
            if not text:
                self._json(400, {'error': 'Nothing to add'})
                return
            if len(text) > MAX_LEN:
                self._json(400, {'error': 'Too long (limit %d characters)' % MAX_LEN})
                return
            try:
                date, items = append_moment(api, text)
                self._json(200, {'date': date, 'moments': items})
            except Exception as e:
                self._trilium_error(e)

        def _trilium_error(self, e):
            sys.stderr.write('Trilium error: %r\n' % (e,))
            if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403):
                self._json(502, {'error': 'Trilium refused the token'})
            else:
                self._json(502, {'error': 'Could not reach Trilium'})
    return Handler


def load_token():
    path = os.environ.get('MOMENTS_TOKEN_FILE')
    if path:
        with open(path, encoding='utf-8') as f:
            return f.read().strip()
    return os.environ.get('ETAPI_TOKEN', '').strip()


def main():
    token = load_token()
    if not token:
        sys.exit('No ETAPI token: set MOMENTS_TOKEN_FILE (or ETAPI_TOKEN).')
    api = Etapi(os.environ.get('TRILIUM_URL', 'http://127.0.0.1:8080'), token)
    host, port = os.environ.get('MOMENTS_HOST', '127.0.0.1'), int(os.environ.get('MOMENTS_PORT', '8787'))
    srv = ThreadingHTTPServer((host, port), make_handler(api))
    sys.stderr.write('Moments listening on http://%s:%d\n' % (host, port))
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
