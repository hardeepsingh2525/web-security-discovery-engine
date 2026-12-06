"""Application fixture server: a small authenticated app with a live API.

Deliberately exercises everything Phase 1+ must handle:

- session-based login (form POST, cookie), logout, session expiry → 401
- JSON POST, urlencoded form POST, multipart upload, GET with query params
- background polling noise (for later correlation baselines)
- an iframe page, a popup opener, a JS confirm() dialog, a file download
- deliberately "easy to miss" low-contrast action for later discovery testing

No frameworks: stdlib http.server, threading, in-memory session dict.
Run standalone: python tests/fixtures/app/server.py [port]
"""

from __future__ import annotations

import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

USERS = {
    "testuser": {"password": "testpass", "role": "employee"},
    "manager": {"password": "managerpass", "role": "manager"},
}
ROLE_OF_USER = {user: cfg["role"] for user, cfg in USERS.items()}

LOGIN_PAGE = """<!DOCTYPE html><html><head><title>Sign in</title></head><body>
<h1>Sign in</h1>
{error}
<form method="POST" action="/login">
  <input name="username" placeholder="Username">
  <input name="password" type="password" placeholder="Password">
  <button type="submit">Sign in</button>
</form>
</body></html>"""

LONG_PAGE = """<!DOCTYPE html><html><head><title>Long Exploration Page</title>
<style>
  #inner-scroll { height: 250px; overflow-y: auto; border: 1px solid #ccc; margin: 16px 0; }
  #virt-list { height: 300px; overflow-y: auto; position: relative; border: 1px solid #ccc; }
  .feed-item { height: 50px; border-bottom: 1px solid #eee; }
  section { padding: 8px; }
</style></head><body>
<h1>Long Exploration Page</h1>
<nav class="pager" aria-label="Pagination">
  <a href="#" rel="prev" aria-label="Previous page">Previous</a>
  <a href="#" aria-label="Page 1">1</a>
  <a href="#" aria-label="Page 2">2</a>
  <a href="#" rel="next" aria-label="Next page">Next</a>
</nav>
<section data-section="sec-1" style="height:600px"><h2 data-section-title="Section 1">Section 1</h2><button type="button" data-sec-btn="1">Section 1 action</button></section><section data-section="sec-2" style="height:600px"><h2 data-section-title="Section 2">Section 2</h2><button type="button" data-sec-btn="2">Section 2 action</button></section><section data-section="sec-3" style="height:600px"><h2 data-section-title="Section 3">Section 3</h2><button type="button" data-sec-btn="3">Section 3 action</button></section><section data-section="sec-4" style="height:600px"><h2 data-section-title="Section 4">Section 4</h2><button type="button" data-sec-btn="4">Section 4 action</button></section><section data-section="sec-5" style="height:600px"><h2 data-section-title="Section 5">Section 5</h2><button type="button" data-sec-btn="5">Section 5 action</button></section><section data-section="sec-6" style="height:600px"><h2 data-section-title="Section 6">Section 6</h2><button type="button" data-sec-btn="6">Section 6 action</button></section><section data-section="sec-7" style="height:600px"><h2 data-section-title="Section 7">Section 7</h2><button type="button" data-sec-btn="7">Section 7 action</button></section><section data-section="sec-8" style="height:600px"><h2 data-section-title="Section 8">Section 8</h2><button type="button" data-sec-btn="8">Section 8 action</button></section><section data-section="sec-9" style="height:600px"><h2 data-section-title="Section 9">Section 9</h2><button type="button" data-sec-btn="9">Section 9 action</button></section><section data-section="sec-10" style="height:600px"><h2 data-section-title="Section 10">Section 10</h2><button type="button" data-sec-btn="10">Section 10 action</button></section><section data-section="sec-11" style="height:600px"><h2 data-section-title="Section 11">Section 11</h2><button type="button" data-sec-btn="11">Section 11 action</button></section><section data-section="sec-12" style="height:600px"><h2 data-section-title="Section 12">Section 12</h2><button type="button" data-sec-btn="12">Section 12 action</button></section>
<section data-section="nested" style="height:400px">
  <h2 data-section-title="Nested scroll area">Nested scroll area</h2>
  <div id="inner-scroll">
    <div style="height:1200px">
      <button type="button" id="inner-a">Inner action A</button><br><br>
      <button type="button" id="inner-b">Inner action B</button><br><br>
      <button type="button" id="inner-c">Inner action C</button>
    </div>
  </div>
</section>
<section data-section="virtualized" style="height:400px">
  <h2 data-section-title="Virtualized list">Virtualized list</h2>
  <div id="virt-list">
    <div id="virt-spacer" style="height:4800px"></div>
    <div id="virt-window" style="position:absolute;top:0;left:0;right:0"></div>
  </div>
</section>
<section data-section="lazy" id="lazy-sentinel">
  <h2 data-section-title="Lazy section">Lazy section</h2>
  <div id="lazy-root"></div>
</section>
<section data-section="feed">
  <h2 data-section-title="Feed">Feed</h2>
  <div id="feed-root"></div>
</section>
<script>
const VIRT_TOTAL = 120, ITEM_H = 40;
function renderVirt() {
  const list = document.getElementById('virt-list');
  const start = Math.max(0, Math.floor(list.scrollTop / ITEM_H) - 2);
  const win = document.getElementById('virt-window');
  win.style.top = (start * ITEM_H) + 'px';
  const items = [];
  for (let i = start; i < Math.min(VIRT_TOTAL, start + 12); i++) {
    items.push('<div role="listitem" aria-label="Item ' + (i + 1) + '" style="height:40px">Item ' + (i + 1) + '</div>');
  }
  win.innerHTML = items.join('');
}
document.getElementById('virt-list').addEventListener('scroll', renderVirt);
renderVirt();

const io = new IntersectionObserver((entries) => {
  if (entries.some((e) => e.isIntersecting)) {
    setTimeout(() => {
      const b = document.createElement('button');
      b.type = 'button';
      b.setAttribute('data-lazy', '1');
      b.textContent = 'Lazy action';
      document.getElementById('lazy-root').appendChild(b);
    }, 300);
    io.disconnect();
  }
}, { rootMargin: '300px' });
io.observe(document.getElementById('lazy-sentinel'));

let feedCount = 0;
const FEED_CAP = 40;
function appendFeed() {
  const nearBottom = (window.innerHeight + window.scrollY) >= (document.body.scrollHeight - 500);
  const root = document.getElementById('feed-root');
  if (nearBottom && feedCount < FEED_CAP) {
    for (let i = 0; i < 5 && feedCount < FEED_CAP; i++, feedCount++) {
      const d = document.createElement('div');
      d.className = 'feed-item';
      d.setAttribute('role', 'listitem');
      d.setAttribute('aria-label', 'Feed item ' + (feedCount + 1));
      d.textContent = 'Feed item ' + (feedCount + 1);
      root.appendChild(d);
    }
  }
}
window.addEventListener('scroll', appendFeed);
appendFeed();
</script>
</body></html>"""

STUCK_PAGE = """<!DOCTYPE html><html><head><title>Stuck Page</title></head><body>
<h1>Stuck Page</h1>
<div style="height:2000px">
  <button type="button">Top action</button>
  <button type="button" style="margin-top:900px">Middle action</button>
</div>
<script>
window.addEventListener('scroll', () => {
  if (window.scrollY > 100) window.scrollTo(0, 0);
});
</script>
</body></html>"""

# Keyboard-only surface (KI-023): the only extra control is a command palette
# that exists in the DOM but becomes visible/focusable only on Ctrl/Cmd+K —
# invisible to ordinary discovery scans and reachable only by the keyboard.
PALETTE_PAGE = """<!DOCTYPE html><html><head><title>Palette Page</title></head><body>
<h1>Palette Page</h1>
<button type="button" id="plain-btn">Plain action</button>
<input type="text" name="plain-field" aria-label="Plain field">
<div id="palette" data-palette style="display:none">
  <input type="text" aria-label="Palette command input" id="palette-input">
  <button type="button" id="palette-run">Run command</button>
</div>
<script>
document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) {
    e.preventDefault();
    const p = document.getElementById('palette');
    p.style.display = 'block';
    document.getElementById('palette-input').focus();
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') document.getElementById('palette').style.display = 'none';
});
</script>
</body></html>"""

# Validation surface (KI-020/D-047): form A is `novalidate` (HTML5 blocking is
# disabled, so probes reach the server); form B keeps browser validation on
# (HTML5 rejects the probe before any request fires).
VALIDATION_PAGE = """<!DOCTYPE html><html><head><title>Validation</title></head><body>
<h1>Validation</h1>
<form id="frm-server" novalidate>
  <input name="title" required aria-label="Title">
  <input name="amount" type="number" min="1" max="100" aria-label="Amount">
  <input name="code" pattern="[A-Z]{3}" aria-label="Code">
  <button type="submit">Validate record</button>
</form>
<form id="frm-html5">
  <input name="ticket" pattern="[A-Z]{3}" required aria-label="Ticket">
  <button type="submit">Check ticket</button>
</form>
<script>
document.getElementById('frm-server').addEventListener('submit', (e) => {
  e.preventDefault();
  fetch('/api/validate', {method: 'POST', body: new URLSearchParams(new FormData(e.target))});
});
document.getElementById('frm-html5').addEventListener('submit', (e) => {
  e.preventDefault();
  fetch('/api/html5check', {method: 'POST', body: new URLSearchParams(new FormData(e.target))});
});
</script>
</body></html>"""

APP_PAGE = """<!DOCTYPE html><html><head><title>Resource Workspace</title></head><body>
<style>
  #custom-slider, #custom-icon { display: inline-block; width: 32px; height: 32px; background: #ddd; vertical-align: middle; margin-right: 8px; }
  #custom-editor { min-height: 24px; border: 1px solid #ccc; }
  #dyn-root div { display: inline-block; width: 28px; height: 28px; background: #eee; margin: 4px; }
  .admin-wrap { display: inline-block; position: relative; }
  #admin-menu { display: none; position: absolute; background: #fff; border: 1px solid #999; padding: 8px; }
  .admin-wrap:hover #admin-menu { display: block; }
  .modal-card { position: fixed; top: 80px; left: 40px; background: #fff; border: 2px solid #333; padding: 16px; z-index: 50; }
</style>
<h1>Resource Workspace</h1>
<nav>
  <a href="/logout" data-nav="logout">Sign out</a>
  <a href="#" data-nav="popup" onclick="window.open('/frame','wde_popup');return false;">Open popup</a>
  <a href="#" data-nav="download" onclick="location.href='/download-report';return false;">Download report</a>
</nav>
<section>
  <button id="btn-create" onclick="createResource()">Create Resource (JSON)</button>
  <button id="btn-submit-form" onclick="submitForm()">Submit Form (urlencoded)</button>
  <button id="btn-search" onclick="search()">Search</button>
  <button id="btn-dialog" onclick="confirm('Proceed with operation?')">Confirm action</button>
  <button id="btn-expire" onclick="expireSession()">Expire session</button>
</section>
<section>
  <form id="upload-form" enctype="multipart/form-data" method="POST" action="/api/upload">
    <input type="file" name="attachment">
    <button type="submit">Upload</button>
  </form>
</section>
<section id="output"><pre id="result">ready</pre></section>
<section id="custom-controls" data-section="custom">
  <h2 data-section-title="Custom controls">Custom controls</h2>
  <div id="custom-slider" role="slider" aria-label="Zoom level"></div>
  <span id="custom-text-btn" tabindex="0" onclick="void 0">Text-ish action</span>
  <div id="custom-icon" role="button" aria-label="Icon action" tabindex="0"></div>
  <div id="custom-editor" contenteditable="true" aria-label="Editor"></div>
  <details id="custom-details"><summary>More info</summary><p>Hidden details</p></details>
</section>
<section id="dyn-section" data-section="dynamic">
  <h2 data-section-title="Dynamic controls">Dynamic controls</h2>
  <button type="button" id="btn-add-dynamic" onclick="addDynamic()">Add dynamic control</button>
  <div id="dyn-root"></div>
</section>
<section id="workflow-section" data-section="workflow">
  <h2 data-section-title="Workflow">Workflow</h2>
  <button type="button" id="btn-open-workflow" onclick="openRequestModal()">Open Workflow</button>
  <button type="button" id="btn-delete" onclick="deleteRecord()">Delete record</button>
  <button type="button" id="btn-res-123" onclick="openResource(123)">Open resource 123</button>
  <button type="button" id="btn-res-457" onclick="openResource(457)">Open resource 457</button>
  <button type="button" id="btn-res-update" onclick="updateResource(123)">Update resource</button>
</section>
<div id="request-modal" role="dialog" aria-label="Create Request" class="modal-card" style="display:none">
  <h3 data-dialog-title="Create Request">Create Request</h3>
  <input name="request_name" placeholder="Request name"><br><br>
  <select name="priority" id="priority-select">
    <option value="low">low</option>
    <option value="normal">normal</option>
    <option value="high">high</option>
  </select><br><br>
  <button type="button" id="btn-submit-request" onclick="submitRequest()">Submit Request</button>
  <button type="button" id="btn-cancel-request" onclick="closeRequestModal()">Cancel</button>
</div>
<section id="tabs-section" data-section="tabs">
  <h2 data-section-title="Tabs">Tabs</h2>
  <div role="tablist">
    <button role="tab" id="tab-overview" aria-label="Overview tab" onclick="showTab('overview')">Overview</button>
    <button role="tab" id="tab-details" aria-label="Details tab" onclick="showTab('details')">Details</button>
  </div>
  <div id="panel-overview" role="tabpanel"><button type="button" id="btn-overview-action">Overview action</button></div>
  <div id="panel-details" role="tabpanel" style="display:none"><button type="button" id="btn-details-action">Details action</button></div>
</section>
<section id="forms-section" data-section="forms">
  <h2 data-section-title="Forms">Forms</h2>
  <form id="wizard-form">
    <fieldset data-step="1">
      <input name="wiz_name" required placeholder="Name">
      <select name="wiz_type" id="wiz-type">
        <option value="">choose</option>
        <option value="employee">employee</option>
        <option value="vendor">vendor</option>
      </select>
      <div id="cond-vendor" style="display:none"><input name="vendor_rate" placeholder="Vendor rate"></div>
      <button type="button" id="wiz-next">Next</button>
    </fieldset>
    <fieldset data-step="2" style="display:none">
      <input name="wiz_email" type="email" required placeholder="Email">
      <input name="wiz_site" type="url" placeholder="Website">
      <input name="wiz_qty" type="number" min="1" max="10" placeholder="Qty">
      <button type="button" id="wiz-back">Back</button>
      <button type="submit" id="wiz-submit">Submit wizard</button>
    </fieldset>
  </form>
  <div id="dropzone" data-dropzone="true" style="border:2px dashed #888;padding:12px;">Drop file here</div>
  <input id="autocomplete" name="account" placeholder="Account search" autocomplete="off">
  <ul id="ac-list"></ul>
  <ul id="sortable" data-sortable="true">
    <li data-sort="1">Sortable A</li>
    <li data-sort="2">Sortable B</li>
    <li data-sort="3">Sortable C</li>
  </ul>
</section>
<!--MANAGER_CONTROLS-->
<section id="assets-section" data-section="assets">
  <h2 data-section-title="Assets">Assets</h2>
  <button type="button" id="btn-add-asset" onclick="addAsset(123)">Add asset to 123</button>
</section>
<div class="admin-wrap">
  <a href="#" id="admin-nav" aria-label="Admin menu" onclick="return false;">Admin</a>
  <div id="admin-menu">
    <a href="#" aria-label="Admin settings" onclick="return false;">Admin settings</a><br>
    <a href="#" aria-label="Admin users" onclick="return false;">Admin users</a>
  </div>
</div>
<iframe src="/frame" id="app-frame" style="width:400px;height:120px"></iframe>
<script>
const result = (t) => document.getElementById('result').textContent = t;
let dynCounter = 0;
function addDynamic() {
  dynCounter += 1;
  const d = document.createElement('div');
  d.setAttribute('role', 'button');
  d.setAttribute('tabindex', '0');
  d.setAttribute('aria-label', 'Dynamic action ' + dynCounter);
  d.setAttribute('data-dyn', String(dynCounter));
  document.getElementById('dyn-root').appendChild(d);
  result('dyn:' + dynCounter);
}
async function createResource() {
  const r = await fetch('/api/resources', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({name:'Test Resource', type:'employee'})});
  result('create:' + r.status);
}
async function submitForm() {
  const r = await fetch('/api/submit', {method:'POST',
    headers:{'Content-Type':'application/x-www-form-urlencoded'},
    body: new URLSearchParams({field_one:'alpha', field_two:'beta'})});
  result('submit:' + r.status);
}
async function search() {
  const r = await fetch('/api/search?q=alpha&page=2');
  result('search:' + r.status);
}
async function expireSession() {
  await fetch('/api/expire', {method:'POST'});
  const r = await fetch('/api/poll');
  result('expired:' + r.status);
}
function openRequestModal() {
  document.getElementById('request-modal').style.display = 'block';
}
function closeRequestModal() {
  document.getElementById('request-modal').style.display = 'none';
}
async function submitRequest() {
  const name = document.querySelector('[name="request_name"]').value || 'wt-request';
  const priority = document.getElementById('priority-select').value;
  const r = await fetch('/api/workflow', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({name: name, priority: priority})});
  result('workflow:' + r.status);
  closeRequestModal();
}
async function approveRecord() {
  const r = await fetch('/api/resources/1/approve', {method:'POST'});
  result('approve:' + r.status);
}
async function addAsset(id) {
  const r = await fetch('/api/v2/resource/' + id + '/assets', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({asset_name: 'Asset for ' + id})});
  result('asset:' + r.status);
}
async function deleteRecord() {
  const r = await fetch('/api/resources/1', {method:'DELETE'});
  result('delete:' + r.status);
}
async function openResource(id) {
  const r = await fetch('/api/v2/resource/' + id);
  const data = await r.json();
  result('resource:' + r.status + ':' + data.id);
}
async function updateResource(id) {
  const r = await fetch('/api/v2/resource/' + id, {method:'POST',
    headers:{'Content-Type':'application/json'},
    body: JSON.stringify({op:'update', id: id})});
  result('update:' + r.status);
}
function showTab(which) {
  for (const t of ['overview', 'details']) {
    document.getElementById('panel-' + t).style.display = (t === which) ? 'block' : 'none';
    document.getElementById('tab-' + t).setAttribute('aria-selected', t === which ? 'true' : 'false');
  }
}
// wizard steps + conditional reveal
const wizSteps = Array.from(document.querySelectorAll('#wizard-form fieldset'));
let wizCur = 0;
function showWizStep(n) { wizSteps.forEach((fs, i) => fs.style.display = i === n ? 'block' : 'none'); wizCur = n; }
document.getElementById('wiz-next').addEventListener('click', () => showWizStep(wizCur + 1));
document.getElementById('wiz-back').addEventListener('click', () => showWizStep(wizCur - 1));
document.getElementById('wiz-type').addEventListener('change', function () {
  document.getElementById('cond-vendor').style.display = this.value === 'vendor' ? 'block' : 'none';
});
document.getElementById('wizard-form').addEventListener('submit', (e) => {
  e.preventDefault();
  fetch('/api/workflow', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({name: document.querySelector('[name=wiz_name]').value, stage: wizCur + 1})})
    .then(r => result('wizard:' + r.status));
});

// dropzone upload (multipart POST on drop)
const dz = document.getElementById('dropzone');
dz.addEventListener('dragover', e => e.preventDefault());
dz.addEventListener('drop', e => {
  e.preventDefault();
  const file = e.dataTransfer.files[0];
  const fd = new FormData();
  fd.append('attachment', file);
  fetch('/api/upload', {method:'POST', body: fd}).then(r => result('drop:' + r.status));
});

// autocomplete typeahead
const ac = document.getElementById('autocomplete');
const acList = document.getElementById('ac-list');
let acTimer = null;
ac.addEventListener('input', () => {
  clearTimeout(acTimer);
  acTimer = setTimeout(async () => {
    const q = ac.value;
    if (!q) { acList.innerHTML = ''; return; }
    const r = await fetch('/api/search?q=' + encodeURIComponent(q));
    const data = await r.json();
    acList.innerHTML = (data.results || []).map(x => '<div role="option" class="ac-item">' + x + '</div>').join('');
  }, 120);
});

// sortable reorder via HTML5 drag events
const sortable = document.getElementById('sortable');
sortable.addEventListener('dragover', e => e.preventDefault());
sortable.querySelectorAll('li').forEach(li => {
  li.draggable = true;
  li.addEventListener('dragstart', e => e.dataTransfer.setData('text/plain', li.dataset.sort));
  li.addEventListener('drop', e => {
    e.preventDefault(); e.stopPropagation();
    const from = e.dataTransfer.getData('text/plain');
    if (from) sortable.insertBefore(sortable.querySelector('[data-sort="' + from + '"]'), li);
  });
});

setInterval(() => fetch('/api/poll').catch(() => {}), 1500);
</script>
</body></html>"""

FRAME_PAGE = """<!DOCTYPE html><html><head><title>Embedded frame</title></head><body>
<button id="frame-btn" onclick="fetch('/api/poll').then(()=>document.getElementById('frame-state').textContent='polled')">Frame action</button>
<span id="frame-state">idle</span>
</body></html>"""

REPORT_CSV = "resource,type\nTest Resource,employee\n"


class AppState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.sessions: dict[str, str] = {}
        self.resources: list[dict] = []

    def create_session(self, user: str) -> str:
        token = secrets.token_urlsafe(16)
        with self._lock:
            self.sessions[token] = user
        return token

    def role_of(self, token: str | None) -> str | None:
        user = self.sessions.get(token or "") if token else None
        return ROLE_OF_USER.get(user)

    def valid(self, token: str | None) -> bool:
        return bool(token) and token in self.sessions

    def expire(self, token: str | None) -> None:
        with self._lock:
            self.sessions.pop(token, None)


class AppHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: AppState = None  # injected

    # -- plumbing -------------------------------------------------------------

    def log_message(self, *args) -> None:  # silence default stderr spam
        return

    def _send(self, body: bytes | str, status: int = 200, content_type: str = "text/html; charset=utf-8",
              extra_headers: dict | None = None) -> None:
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _cookie(self) -> str | None:
        header = self.headers.get("Cookie", "")
        for part in header.split(";"):
            if part.strip().startswith("wde_sid="):
                return part.strip().split("=", 1)[1]
        return None

    def _json(self, payload, status: int = 200) -> None:
        self._send(json.dumps(payload), status=status, content_type="application/json")

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(length) if length else b""

    # -- routes ----------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 (stdlib API)
        path = urlsplit(self.path).path
        if path == "/login":
            self._send(LOGIN_PAGE.format(error=""))
        elif path == "/":
            if not self.state.valid(self._cookie()):
                self._send("", status=302, extra_headers={"Location": "/login"})
                return
            html = APP_PAGE
            if self.state.role_of(self._cookie()) == "manager":
                manager_block = (
                    '<section id="manager-section" data-section="manager">'
                    '<h2 data-section-title="Manager controls">Manager controls</h2>'
                    '<button type="button" id="btn-approve" onclick="approveRecord()">Approve record</button>'
                    '</section>'
                )
                html = html.replace("<!--MANAGER_CONTROLS-->", manager_block)
            self._send(html)
        elif path == "/frame":
            self._send(FRAME_PAGE)
        elif path == "/long":
            self._send(LONG_PAGE)
        elif path == "/stuck":
            self._send(STUCK_PAGE)
        elif path == "/palette":
            self._send(PALETTE_PAGE)
        elif path == "/validation":
            self._send(VALIDATION_PAGE)
        elif path == "/logout":
            token = self._cookie()
            self.state.expire(token)
            self._send("", status=302, extra_headers={"Location": "/login",
                                                      "Set-Cookie": "wde_sid=; Max-Age=0"})
        elif path == "/download-report":
            self._send(REPORT_CSV, content_type="text/csv",
                       extra_headers={"Content-Disposition": "attachment; filename=report.csv"})
        elif path == "/api/poll":
            self._require_session() or self._json({"ok": True, "ts": "poll"})
        elif path == "/api/search":
            q = parse_qs(urlsplit(self.path).query).get("q", [""])[0]
            self._require_session() or self._json({"query": q,
                                                   "page": int(parse_qs(urlsplit(self.path).query).get("page", ["1"])[0]),
                                                   "results": [q + "-1", q + "-2"] if q else []})
        elif path == "/api/resources":
            self._require_session() or self._json({"resources": self.state.resources})
        elif path.startswith("/api/v2/resource/"):
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            resource_id = path.rsplit("/", 1)[-1]
            self._json({"id": resource_id, "name": "Resource " + resource_id})
        else:
            self._send("not found", status=404)

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        body = self._read_body()
        if path == "/login":
            form = parse_qs(body.decode())
            user = form.get("username", [""])[0]
            password = form.get("password", [""])[0]
            expected = USERS.get(user, {}).get("password")
            if expected is not None and password == expected:
                token = self.state.create_session(user)
                self._send("", status=302, extra_headers={"Location": "/",
                                                          "Set-Cookie": f"wde_sid={token}; Path=/"})
            else:
                self._send(LOGIN_PAGE.format(error="<p class='error'>Invalid credentials</p>"), status=200)
        elif path == "/api/resources":
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            try:
                payload = json.loads(body.decode())
            except json.JSONDecodeError:
                self._json({"error": "bad json"}, status=400)
                return
            self.state.resources.append(payload)
            self._json({"created": payload}, status=201)
        elif path == "/api/submit":
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            form = parse_qs(body.decode())
            self._json({"received": {k: v[0] for k, v in form.items()}}, status=201)
        elif path == "/api/upload":
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            self._json({"received_bytes": len(body), "content_type": self.headers.get("Content-Type", "")},
                       status=201)
        elif path == "/api/validate":
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            form = parse_qs(body.decode())
            try:
                amount = int(form.get("amount", ["0"])[0])
            except ValueError:
                amount = 0
            if not 1 <= amount <= 100:  # server-side enforcement of the declared range
                self._json({"error": "amount out of range"}, status=422)
                return
            # NOTE: `code` (declared pattern [A-Z]{3}) is deliberately NOT
            # enforced server-side — the probe's "accepted" finding
            self._json({"ok": True, "received": {k: v[0] for k, v in form.items()}}, status=201)
        elif path == "/api/html5check":
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            self._json({"ok": True}, status=201)
        elif path == "/api/workflow":
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            try:
                payload = json.loads(body.decode())
            except json.JSONDecodeError:
                self._json({"error": "bad json"}, status=400)
                return
            self._json({"workflow": payload, "priority": payload.get("priority")}, status=201)
        elif path.startswith("/api/v2/resource/") and path.count("/") == 4:
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            try:
                payload = json.loads(body.decode())
            except json.JSONDecodeError:
                self._json({"error": "bad json"}, status=400)
                return
            self._json({"updated": payload.get("id"), "op": payload.get("op")}, status=200)
        elif path == "/api/resources/1/approve":
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            if self.state.role_of(self._cookie()) != "manager":
                self._json({"error": "forbidden: manager role required"}, status=403)
                return
            self._json({"approved": "1"}, status=200)
        elif path.startswith("/api/v2/resource/") and path.endswith("/assets"):
            if not self.state.valid(self._cookie()):
                self._json({"error": "unauthorized"}, status=401)
                return
            try:
                payload = json.loads(body.decode())
            except json.JSONDecodeError:
                self._json({"error": "bad json"}, status=400)
                return
            self._json({"asset": payload, "parent": path.split("/")[4]}, status=201)
        elif path == "/api/expire":
            self.state.expire(self._cookie())
            self._json({"expired": True})
        else:
            self._send("not found", status=404)

    def do_DELETE(self) -> None:  # noqa: N802 (stdlib API)
        path = urlsplit(self.path).path
        if not self.state.valid(self._cookie()):
            self._json({"error": "unauthorized"}, status=401)
            return
        if path.startswith("/api/resources/"):
            self._json({"deleted": path.rsplit("/", 1)[-1]}, status=200)
            return
        self._send("not found", status=404)

    def _require_session(self) -> bool:
        """Return True when the response was already sent (unauthorized)."""
        if not self.state.valid(self._cookie()):
            self._json({"error": "unauthorized"}, status=401)
            return True
        return False


class AppFixtureServer:
    """Threaded authenticated-application fixture."""

    def __init__(self, port: int = 0) -> None:
        handler = type("BoundHandler", (AppHandler,), {"state": AppState()})
        self._httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def login_url(self) -> str:
        return f"{self.base_url}/login"

    def __enter__(self) -> AppFixtureServer:
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


if __name__ == "__main__":  # manual run: python tests/fixtures/app/server.py 8123
    import sys

    with AppFixtureServer(int(sys.argv[1]) if len(sys.argv) > 1 else 8123) as server:
        print(f"fixture app on {server.base_url} (users={sorted(USERS)})")
        threading.Event().wait()
