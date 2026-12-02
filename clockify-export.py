#!/usr/bin/env python3
"""Export a Clockify workspace to export.json (read-only): workspace, users, clients,
projects, tasks and all time entries.

  clockify-export.py

The result feeds jibble-import.py and clockify2solidtime.py.
Credentials come from .env next to this file (or the environment):
  CLOCKIFY_API_KEY, CLOCKIFY_WORKSPACE_ID (optional if only one), CLOCKIFY_BASE_URL (optional)
"""
import hashlib, json, os, shutil, ssl, sys, time, urllib.request, urllib.error, urllib.parse
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
EXPORT, CACHE = (os.path.join(HERE, f) for f in ("export.json", ".cache"))
# MacPorts/python.org builds may ship without a CA bundle; fall back to the macOS one.
SSL_CTX = ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or
                                     ("/etc/ssl/cert.pem" if os.path.exists("/etc/ssl/cert.pem") else None))


def load_env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# Write to a temp file and rename, so an interrupt never leaves a truncated JSON file behind.
def write_json(path, obj, **kw):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, **kw)
    os.replace(tmp, path)


def need(name):
    v = os.environ.get(name)
    if not v:
        sys.exit(f"missing {name} (set it in {os.path.join(HERE, '.env')})")
    return v


def http(method, url, headers=None, body=None, form=False):
    data = None
    headers = dict(headers or {})
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
    headers.setdefault("Accept", "application/json")
    limited = 0  # 429s wait out the quota window (Clockify free plan: 30 requests/hour)
    attempt = 0
    while attempt < 8:
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=60, context=SSL_CTX) as r:
                raw = r.read()
                return r.status, dict(r.headers), (json.loads(raw) if raw.strip() else None)
        except urllib.error.HTTPError as e:
            raw = e.read().decode(errors="replace")
            if e.code == 429 and limited < 40:
                limited += 1
                # Clockify's free quota is hourly; Jibble's limit is per second.
                backoff = min(2 ** limited, 30) if "jibble.io" in url else min(60 * limited, 600)
                wait = float(e.headers.get("Retry-After") or backoff)
                hdrs = {k: v for k, v in e.headers.items() if "rate" in k.lower() or k.lower() == "retry-after"}
                print(f"  429 on {method} {url.split('?')[0]} {hdrs or ''}, waiting {wait:.0f}s", file=sys.stderr, flush=True)
                time.sleep(wait)
                continue
            if e.code in (502, 503, 504):
                attempt += 1
                time.sleep(min(2 ** attempt, 60))
                continue
            return e.code, dict(e.headers), raw
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            attempt += 1
            wait = min(2 ** attempt, 60)
            print(f"  network error on {method} {url.split('?')[0]}: {e}, retrying in {wait}s", file=sys.stderr)
            time.sleep(wait)
    return 599, {}, "gave up after retries"


# ---------------------------------------------------------------- Clockify

class Clockify:
    def __init__(self):
        self.base = (os.environ.get("CLOCKIFY_BASE_URL") or "https://api.clockify.me/api/v1").rstrip("/")
        self.h = {"X-Api-Key": need("CLOCKIFY_API_KEY")}

    def get(self, path, **q):
        return self.get_h(path, **q)[0]

    # Responses are cached on disk so a restarted export does not spend the hourly quota again;
    # a completed export clears the cache, so the next one fetches fresh data.
    def get_h(self, path, **q):
        url = f"{self.base}{path}?{urllib.parse.urlencode(q)}"
        cache = os.path.join(CACHE, hashlib.sha1(url.encode()).hexdigest() + ".json")
        if os.path.exists(cache):
            c = json.load(open(cache))
            return c["body"], c["lastPage"]
        st, h, body = http("GET", url, self.h)
        if st != 200:
            sys.exit(f"Clockify GET {path} -> {st}: {body}")
        last = {k.lower(): v for k, v in h.items()}.get("last-page")
        os.makedirs(CACHE, exist_ok=True)
        write_json(cache, {"url": url, "body": body, "lastPage": last})
        return body, last

    def pages(self, path, size=200, **q):
        page = 1
        while True:
            batch, last = self.get_h(path, page=page, **{"page-size": size}, **q)
            yield from batch
            if not batch or str(last).lower() == "true":
                return
            page += 1


def cmd_export():
    c = Clockify()
    wss = c.get("/workspaces")
    ws_id = os.environ.get("CLOCKIFY_WORKSPACE_ID")
    if not ws_id:
        if len(wss) != 1:
            sys.exit("several workspaces, set CLOCKIFY_WORKSPACE_ID to one of:\n" +
                     "\n".join(f"  {w['id']}  {w['name']}" for w in wss))
        ws_id = wss[0]["id"]
    ws = next((w for w in wss if w["id"] == ws_id), None)
    if not ws:
        sys.exit(f"workspace {ws_id} not found, CLOCKIFY_WORKSPACE_ID must be one of:\n" +
                 "\n".join(f"  {w['id']}  {w['name']}" for w in wss))
    print(f"workspace {ws['name']} ({ws_id})")
    w = f"/workspaces/{ws_id}"
    users = {}
    for status in ("ACTIVE", "INACTIVE", "PENDING", "DECLINED"):
        for u in c.pages(f"{w}/users", status=status, memberships="WORKSPACE"):
            users[u["id"]] = u
    clients = list(c.pages(f"{w}/clients"))
    projects = list(c.pages(f"{w}/projects", hydrated="true"))
    tasks = []
    for p in projects:
        if "tasks" in p:
            tasks += [dict(t, projectId=t.get("projectId") or p["id"]) for t in p.pop("tasks") or []]
        else:
            tasks += list(c.pages(f"{w}/projects/{p['id']}/tasks"))
    entries = []
    for u in users.values():
        got = list(c.pages(f"{w}/user/{u['id']}/time-entries", size=1000, start="1970-01-01T00:00:00Z"))
        print(f"  {u.get('email')}: {len(got)} entries")
        entries += got
    out = {"exportedAt": datetime.now(timezone.utc).isoformat(), "workspace": ws,
           "users": list(users.values()), "clients": clients, "projects": projects, "tasks": tasks,
           "timeEntries": entries}
    write_json(EXPORT, out, indent=1)
    shutil.rmtree(CACHE, ignore_errors=True)
    print(f"{len(users)} users, {len(clients)} clients, {len(projects)} projects, {len(tasks)} tasks, "
          f"{len(entries)} entries -> {EXPORT}")


if __name__ == "__main__":
    load_env()
    if sys.argv[1:]:
        sys.exit(__doc__)
    cmd_export()
