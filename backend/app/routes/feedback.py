"""
feedback.py — hlášení chyb a zpětná vazba od uživatelů → GitHub Issues.

POST /api/feedback
  kind     bug | idea | other | job_error
  message  text od uživatele
  context  volitelné: job_id, download_id, download_kind, log (řádky z UI),
           bbox, params, app_version, lang, url, user_agent

Konfigurace (Railway):
  GITHUB_FEEDBACK_TOKEN  fine-grained token jen na tento repozitář,
                         oprávnění Issues: Read and write
  GITHUB_FEEDBACK_REPO   owner/repo (výchozí pkubecek/omapmaker-webapp)

Bez tokenu (lokální vývoj) se hlášení jen uloží jako JSON do
<OMAPMAKER_JOBS_DIR>/feedback/ a vypíše do logu.

Repozitář je veřejný → do issue nikdy nejdou kontaktní údaje uživatele,
jeho text se neutralizuje proti @zmínkám a log jde do bloku kódu.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..core.job_store import JOBS_DIR

router = APIRouter()

GITHUB_TOKEN = os.environ.get("GITHUB_FEEDBACK_TOKEN", "").strip()
GITHUB_REPO = os.environ.get("GITHUB_FEEDBACK_REPO", "pkubecek/omapmaker-webapp").strip()

KINDS = {
    "bug": ("Chyba", "bug"),
    "idea": ("Nápad", "enhancement"),
    "other": ("Zpětná vazba", "feedback"),
    "job_error": ("Chyba úlohy", "bug"),
}
DOWNLOAD_KINDS = {"cuzk", "poland", "auto"}
_ID_RE = re.compile(r"^[0-9a-f]{6,32}$")

MAX_MESSAGE = 5000
MAX_LOG = 20000

# jednoduchý limit proti spamu: N hlášení za okno na IP
_RATE_N, _RATE_WINDOW = 5, 600
_rate: dict[str, list[float]] = {}
_rate_lock = threading.Lock()


class FeedbackContext(BaseModel):
    job_id: str | None = None
    download_id: str | None = None
    download_kind: str | None = None
    error: str | None = None
    log: list[str] | None = None
    bbox: dict | None = None
    params: dict | None = None
    app_version: str | None = None
    lang: str | None = None
    url: str | None = None
    user_agent: str | None = None


class FeedbackRequest(BaseModel):
    kind: str = "other"
    message: str = Field(default="", max_length=MAX_MESSAGE * 2)
    context: FeedbackContext | None = None
    website: str | None = None  # honeypot — člověk ho nevidí, bot vyplní


def _rate_ok(ip: str) -> bool:
    now = time.time()
    with _rate_lock:
        hits = [t for t in _rate.get(ip, []) if now - t < _RATE_WINDOW]
        if len(hits) >= _RATE_N:
            _rate[ip] = hits
            return False
        hits.append(now)
        _rate[ip] = hits
        return True


def _neutralize(text: str) -> str:
    """Bez @zmínek a #odkazů na issues (GitHub by notifikoval / prolinkoval)."""
    text = text.replace("@", "@​")
    return re.sub(r"(?<![\w&])#(\d)", "#​\\1", text)


def _fence(text: str) -> str:
    """Blok kódu, který text nemůže předčasně ukončit."""
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    f = "`" * max(3, longest + 1)
    return f"{f}text\n{text}\n{f}"


def _read_json(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _server_context(ctx: FeedbackContext) -> dict:
    """Doplní stav úlohy / stahování ze serveru (pokud ještě existuje)."""
    out = {}
    if ctx.job_id and _ID_RE.match(ctx.job_id):
        d = os.path.join(JOBS_DIR, ctx.job_id)
        job = _read_json(os.path.join(d, "job.json"))
        if job:
            out["job"] = {k: job.get(k) for k in ("status", "progress", "step", "error")}
        params = _read_json(os.path.join(d, "params.json"))
        if params:
            out["job_params"] = params
    if (ctx.download_id and _ID_RE.match(ctx.download_id)
            and ctx.download_kind in DOWNLOAD_KINDS):
        st = _read_json(os.path.join(JOBS_DIR, ctx.download_kind, ctx.download_id, "status.json"))
        if st:
            out["download"] = {k: st.get(k) for k in ("status", "progress", "step", "error")}
    return out


def _build_issue(req: FeedbackRequest, server_ctx: dict) -> tuple[str, str, list[str]]:
    label_cs, gh_label = KINDS[req.kind]
    message = req.message.strip()[:MAX_MESSAGE]
    ctx = req.context or FeedbackContext()
    error = (ctx.error or "").strip()[:2000]
    first = re.sub(r"\s+", " ", message or error)[:70] or "(bez textu)"
    title = f"[{label_cs}] {_neutralize(first)}"

    lines = [f"**Typ:** {label_cs}", ""]
    if message:
        lines += ["### Popis od uživatele", "", _neutralize(message), ""]
    if error:
        lines += ["### Chybová hláška", "", _fence(error), ""]
    meta = []
    if ctx.app_version:
        meta.append(f"- Verze aplikace: `{ctx.app_version[:20]}`")
    if ctx.lang:
        meta.append(f"- Jazyk: `{ctx.lang[:5]}`")
    if ctx.job_id:
        meta.append(f"- Úloha: `{ctx.job_id[:40]}`")
    if ctx.download_id:
        meta.append(f"- Stahování: `{(ctx.download_kind or '?')[:10]}/{ctx.download_id[:40]}`")
    if ctx.user_agent:
        meta.append(f"- Prohlížeč: `{ctx.user_agent[:200].replace('`', '')}`")
    if ctx.url:
        meta.append(f"- Adresa: `{ctx.url[:200].replace('`', '')}`")
    meta.append(f"- Čas: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    lines += ["### Kontext", ""] + meta + [""]

    if server_ctx.get("job") or server_ctx.get("download"):
        lines += ["### Stav na serveru", "",
                  _fence(json.dumps({k: v for k, v in server_ctx.items()
                                     if k in ("job", "download")}, ensure_ascii=False, indent=2)), ""]
    data = {}
    if ctx.bbox:
        data["bbox"] = ctx.bbox
    params = server_ctx.get("job_params") or ctx.params
    if params:
        data["params"] = params
    if data:
        lines += ["<details><summary>Oblast a parametry</summary>", "",
                  _fence(json.dumps(data, ensure_ascii=False, indent=2)[:8000]), "", "</details>", ""]
    if ctx.log:
        log = "\n".join(str(l) for l in ctx.log)[-MAX_LOG:]
        lines += ["<details><summary>Log z aplikace</summary>", "", _fence(log), "", "</details>", ""]
    lines += ["---", "_Odesláno z formuláře v OMapMakeru._"]
    labels = sorted({"feedback", gh_label})
    return title, "\n".join(lines), labels


def _github_post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(
        f"https://api.github.com/repos/{GITHUB_REPO}/{path}",
        data=json.dumps(payload).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {GITHUB_TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "omapmaker-feedback",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def _create_issue(title: str, body: str, labels: list[str]) -> str:
    try:
        return _github_post("issues", {"title": title, "body": body, "labels": labels})["html_url"]
    except urllib.error.HTTPError as e:
        # 422 = štítek neexistuje / bez práva štítkovat → zkusit bez štítků
        if e.code != 422:
            raise
        return _github_post("issues", {"title": title, "body": body})["html_url"]


def _store_local(title: str, body: str, labels: list[str]) -> str:
    d = os.path.join(JOBS_DIR, "feedback")
    os.makedirs(d, exist_ok=True)
    fid = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    with open(os.path.join(d, f"{fid}.json"), "w", encoding="utf-8") as f:
        json.dump({"title": title, "labels": labels, "body": body}, f, ensure_ascii=False, indent=2)
    return fid


@router.post("/feedback")
async def send_feedback(body: FeedbackRequest, request: Request):
    if body.website:  # honeypot vyplněn → tvářit se úspěšně, nic neodeslat
        return {"ok": True, "issue_url": None}
    if body.kind not in KINDS:
        raise HTTPException(400, "Neznámý typ hlášení")
    has_ctx = bool(body.context and (body.context.job_id or body.context.download_id or body.context.log))
    if len(body.message.strip()) < 5 and not has_ctx:
        raise HTTPException(400, "Text je příliš krátký")

    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
          or (request.client.host if request.client else "?"))
    if not _rate_ok(ip):
        raise HTTPException(429, "Příliš mnoho hlášení, zkuste to za pár minut")

    server_ctx = _server_context(body.context) if body.context else {}
    title, text, labels = _build_issue(body, server_ctx)

    if not GITHUB_TOKEN:
        fid = _store_local(title, text, labels)
        print(f"[feedback] uloženo lokálně ({fid}): {title}")
        return {"ok": True, "issue_url": None, "stored": fid}
    try:
        import asyncio
        url = await asyncio.to_thread(_create_issue, title, text, labels)
    except Exception as e:
        print(f"[feedback] GitHub selhal: {e} — ukládám lokálně")
        fid = _store_local(title, text, labels)
        return {"ok": True, "issue_url": None, "stored": fid}
    print(f"[feedback] issue: {url}")
    return {"ok": True, "issue_url": url}
