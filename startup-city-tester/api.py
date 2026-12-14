"""Startup City API: starts real tests, stores reports, answers questions, serves the city page.

Run:  python api.py   ->  open http://127.0.0.1:8000
Env:  ANTHROPIC_API_KEY (required), ALLOW_SKIP_VERIFY=1 (local testing only),
      MAX_RUNS_PER_DAY (default 20), TESTER_MODEL
"""
import json, os, re, threading, time, uuid
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

import tester

ROOT = Path(__file__).parent
RUNS = ROOT / "runs"; RUNS.mkdir(exist_ok=True)
ALLOW_SKIP = os.environ.get("ALLOW_SKIP_VERIFY") == "1"
MAX_PER_DAY = int(os.environ.get("MAX_RUNS_PER_DAY", "20"))
MODEL = os.environ.get("TESTER_MODEL", tester.MODEL)
AGENTS = {"Riya", "Dev", "Meera", "Arjun", "Eco", "Zoya"}
SEM = threading.Semaphore(2)          # at most 2 browsers at once
JOBS, LOCK, DAY = {}, threading.Lock(), {"d": None, "n": 0}
ID_RE = re.compile(r"^[a-f0-9]{12}$")
app = FastAPI()


class RunIn(BaseModel):
    url: str
    verify_token: Optional[str] = None
    skip_verify: bool = False


class AskIn(BaseModel):
    agent: str = "Riya"
    question: str


def worker(rid, url):
    job = JOBS[rid]
    try:
        with SEM:
            out = RUNS / rid; out.mkdir(exist_ok=True)
            job["status"] = "opening your site"
            obs, images = tester.observe(url, out)
            job["status"] = "agents are writing the report"
            rep = tester.write_report(obs, images, MODEL)
            rep["observations"] = obs
            rep["feed"] = tester.make_feed(rep)
            (out / "report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
            job["status"] = "done"
    except Exception as e:
        job["status"], job["error"] = "error", f"{type(e).__name__}: {str(e)[:200]}"


def load_report(rid):
    if not ID_RE.match(rid):
        raise HTTPException(404, "not found")
    p = RUNS / rid / "report.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


@app.get("/api/health")
def health():
    return {"ok": True}


@app.post("/api/runs")
def create_run(body: RunIn):
    try:
        tester.check_url(body.url)
    except SystemExit as e:
        raise HTTPException(400, str(e.code))
    if body.skip_verify:
        if not ALLOW_SKIP:
            raise HTTPException(403, "Ownership token required on this server.")
    elif not (body.verify_token and tester.verify_ownership(body.url, body.verify_token)):
        raise HTTPException(403, "Ownership not verified (meta tag startup-city-verify or /.well-known/startup-city.txt).")
    with LOCK:
        today = str(date.today())
        if DAY["d"] != today:
            DAY["d"], DAY["n"] = today, 0
        if DAY["n"] >= MAX_PER_DAY:
            raise HTTPException(429, "Daily test limit reached.")
        DAY["n"] += 1
    rid = uuid.uuid4().hex[:12]
    JOBS[rid] = {"status": "queued", "error": None}
    threading.Thread(target=worker, args=(rid, body.url), daemon=True).start()
    return {"id": rid}


@app.get("/api/runs/{rid}")
def get_run(rid: str):
    if not ID_RE.match(rid):
        raise HTTPException(404, "not found")
    job = JOBS.get(rid)
    rep = load_report(rid)
    if job and job["status"] != "done":
        return {"status": job["status"], "error": job.get("error")}
    if rep:
        rep.pop("observations", None)
        return {"status": "done", "report": rep}
    raise HTTPException(404, "not found")


@app.post("/api/runs/{rid}/ask")
def ask_run(rid: str, body: AskIn):
    rep = load_report(rid)
    if not rep:
        raise HTTPException(404, "report not ready")
    if body.agent not in AGENTS:
        raise HTTPException(400, "unknown agent")
    q = body.question.strip()[:500]
    if not q:
        raise HTTPException(400, "empty question")
    try:
        return {"answer": tester.answer(rep, body.agent, q, MODEL)}
    except Exception as e:
        raise HTTPException(502, f"AI error: {type(e).__name__}")


@app.get("/")
def city():
    return FileResponse(ROOT / "city.html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)
