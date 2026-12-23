#!/usr/bin/env python3
"""Live web dashboard for the Gemma 4 12B QLoRA training run.

Run with:  uvicorn monitor.app:app --host 127.0.0.1 --port 8790
(or use packaging/kotoba-monitor.service).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = ROOT / "logs"
TRAIN_JSONL = LOG_DIR / "train_phone_log.jsonl"
TRAIN_OUT = LOG_DIR / "train_phone.out"
CONVERT_LOG = LOG_DIR / "gen_multilang.log"
PENPEN = Path("/run/media/infinitek/PenPen")

app = FastAPI(title="Kotoba training monitor")


def _proc_running(needle: str) -> dict:
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode(errors="ignore")
        except Exception:
            continue
        if needle in cmd and "monitor/app.py" not in cmd:
            try:
                stat = Path(f"/proc/{pid}/stat").read_text().split()
                rss_kb = 0
                for line in Path(f"/proc/{pid}/status").read_text().splitlines():
                    if line.startswith("VmRSS:"):
                        rss_kb = int(line.split()[1])
                        break
                return {"running": True, "pid": int(pid), "rss_gb": round(rss_kb / 1e6, 2), "state": stat[2]}
            except Exception:
                return {"running": True, "pid": int(pid)}
    return {"running": False}


def _read_jsonl(path: Path) -> list[dict]:
    out = []
    if not path.exists():
        return out
    try:
        with open(path, encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    except Exception:
        pass
    return out


def _tail(path: Path, n_bytes: int = 16000, max_lines: int = 50) -> list[str]:
    if not path.exists():
        return []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - n_bytes))
            data = f.read().decode("utf-8", errors="ignore")
    except Exception:
        return []
    lines = []
    for chunk in data.replace("\r", "\n").split("\n"):
        s = chunk.strip()
        if not s:
            continue
        if "Loading weights:" in s or "it/s]" in s and "Fetching" in s:
            continue
        lines.append(s)
    return lines[-max_lines:]


def _gpu_stats() -> dict:
    used = total = None
    for p in Path("/sys/class/drm").glob("card*/device/mem_info_vram_used"):
        try:
            u = int(p.read_text().strip())
            t = int((p.parent / "mem_info_vram_total").read_text().strip())
            if total is None or u > (used or 0):
                used, total = u, t
        except Exception:
            continue
    if used is None or not total:
        return {}
    return {"used_gb": round(used / 1e9, 2), "total_gb": round(total / 1e9, 2),
            "pct": round(100 * used / total, 1)}


def _mem_stats() -> dict:
    info = {}
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            info[k] = int(v.strip().split()[0]) * 1024
        return {
            "total_gb": round(info.get("MemTotal", 0) / 1e9, 1),
            "available_gb": round(info.get("MemAvailable", 0) / 1e9, 1),
            "used_gb": round((info.get("MemTotal", 0) - info.get("MemAvailable", 0)) / 1e9, 1),
        }
    except Exception:
        return {}


def _disk_stats(path: Path) -> dict:
    try:
        st = os.statvfs(path)
        total = st.f_blocks * st.f_frsize
        free = st.f_bavail * st.f_frsize
        return {"total_gb": round(total / 1e9, 1), "free_gb": round(free / 1e9, 1),
                "used_pct": round(100 * (total - free) / total, 1)}
    except Exception:
        return {}


def _tail_clean(path: Path, max_lines: int = 12) -> list[str]:
    return _tail(path, n_bytes=4000, max_lines=max_lines)


@app.get("/api/status")
def status():
    entries = _read_jsonl(TRAIN_JSONL)
    starts = [e for e in entries if e.get("event") == "start"]
    if starts:
        idx = max(i for i, e in enumerate(entries) if e.get("event") == "start")
        entries = entries[idx:]
        start = entries[0]
    else:
        start = {}
    steps = [e for e in entries if e.get("event") == "step"]
    evals = [e for e in entries if e.get("event") == "eval"]
    dones = [e for e in entries if e.get("event") == "done"]
    last = steps[-1] if steps else {}
    total_steps = int(start.get("total_steps") or 0)
    step = int(last.get("step") or 0)

    avg_sec = None
    if len(steps) >= 2 and steps[-1].get("elapsed_min") and steps[0].get("elapsed_min"):
        dmin = (steps[-1]["elapsed_min"] - steps[0]["elapsed_min"])
        dstep = steps[-1]["step"] - steps[0]["step"]
        if dstep > 0 and dmin > 0:
            avg_sec = 60.0 * dmin / dstep
    if avg_sec is None and last.get("sec_per_step"):
        avg_sec = float(last["sec_per_step"])
    eta_min = round(avg_sec * (total_steps - step) / 60.0, 1) if (avg_sec and total_steps and step) else None
    elapsed_min = last.get("elapsed_min")
    if elapsed_min is None and avg_sec and step:
        elapsed_min = round(avg_sec * step / 60.0, 1)

    best_eval = min((e.get("eval_loss") for e in evals if e.get("eval_loss") is not None), default=None)
    proc = _proc_running("train/train_lora.py")
    conv_proc = _proc_running("convert_hf_to_gguf.py")
    try:
        mtime = TRAIN_JSONL.stat().st_mtime if TRAIN_JSONL.exists() else None
    except Exception:
        mtime = None
    stale_sec = round(time.time() - mtime, 1) if mtime else None

    return {
        "now": round(time.time(), 1),
        "running": proc.get("running", False),
        "process": proc,
        "stale_sec": stale_sec,
        "done": bool(dones),
        "start": start,
        "total_steps": total_steps,
        "step": step,
        "progress_pct": round(100.0 * step / total_steps, 2) if total_steps else 0,
        "loss": last.get("loss"),
        "lr": last.get("lr"),
        "sec_per_step": round(avg_sec, 1) if avg_sec else last.get("sec_per_step"),
        "eta_min": eta_min,
        "elapsed_min": elapsed_min,
        "tok_per_s": last.get("tok_per_s"),
        "vram_gb": last.get("vram_gb"),
        "best_eval": best_eval,
        "eval_loss": evals[-1].get("eval_loss") if evals else None,
        "eval_step": evals[-1].get("step") if evals else None,
        "steps": [{"step": e.get("step"), "epoch": e.get("epoch"), "loss": e.get("loss"), "lr": e.get("lr"),
                   "elapsed_min": e.get("elapsed_min"), "sec_per_step": e.get("sec_per_step")} for e in steps],
        "evals": [{"step": e.get("step"), "eval_loss": e.get("eval_loss"),
                   "best": e.get("best"), "elapsed_min": e.get("elapsed_min")} for e in evals],
        "log_tail": _tail(TRAIN_OUT, max_lines=60),
        "convert": {"running": conv_proc.get("running", False), "tail": _tail_clean(CONVERT_LOG, 4)},
        "gpu": _gpu_stats(),
        "memory": _mem_stats(),
        "penpen": _disk_stats(PENPEN),
        "root": _disk_stats(Path("/")),
    }


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kotoba · Phone 2B training</title>
<style>
:root{--bg:#0b0f14;--panel:#121923;--line:#1f2b3a;--text:#e6edf3;--muted:#8b9bb0;--accent:#5eead4;--accent2:#f59e0b;--danger:#fb7185;--good:#34d399}
*{box-sizing:border-box}
body{margin:0;background:radial-gradient(1200px 600px at 10% -10%,#16303a 0%,var(--bg) 55%);color:var(--text);font:14px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
.wrap{max-width:1250px;margin:0 auto;padding:20px}
header{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-bottom:16px;flex-wrap:wrap}
h1{font-size:18px;margin:0;letter-spacing:.02em;font-weight:650}
.sub{color:var(--muted);font-size:12px;margin-top:2px}
.pills{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.pill{padding:5px 10px;border:1px solid var(--line);border-radius:999px;font-size:12px;color:var(--muted);background:#0d141d}
.pill.run{color:#052e2b;background:var(--accent);border-color:var(--accent);font-weight:700}
.pill.done{color:#052e2b;background:var(--good);border-color:var(--good);font-weight:700}
.pill.warn{color:#3b2500;background:var(--accent2);border-color:var(--accent2);font-weight:700}
.grid{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin-bottom:12px}
.card{background:linear-gradient(180deg,#131c27,#0f1620);border:1px solid var(--line);border-radius:12px;padding:12px 14px;min-width:0}
.card .k{color:var(--muted);font-size:11px;text-transform:uppercase;letter-spacing:.07em}
.card .v{font-size:22px;font-weight:700;margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.card .n{color:var(--muted);font-size:11px;margin-top:2px}
.span2{grid-column:span 2}.span3{grid-column:span 3}.span4{grid-column:span 4}.span6{grid-column:span 6}
.progress{height:12px;border-radius:999px;background:#0a1017;border:1px solid var(--line);overflow:hidden;margin-top:10px}
.bar{height:100%;background:linear-gradient(90deg,#2dd4bf,#38bdf8);width:0%;transition:width .6s ease}
.row{display:flex;justify-content:space-between;gap:10px;color:var(--muted);font-size:12px;margin-top:6px}
.two{display:grid;grid-template-columns:1.7fr 1fr;gap:10px;margin-bottom:12px}
canvas{width:100%;height:300px;display:block}
pre.log{margin:0;white-space:pre-wrap;word-break:break-word;font-size:12px;line-height:1.5;color:#c8d3e0;max-height:300px;overflow:auto;background:#0a1017;border:1px solid var(--line);border-radius:10px;padding:10px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{text-align:left;padding:6px 4px;border-bottom:1px solid #172231;color:#cbd5e1}
th{color:var(--muted);font-weight:500}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;vertical-align:middle}
.dot.ok{background:var(--good)}.dot.off{background:var(--danger)}
.muted{color:var(--muted)}
@media(max-width:900px){.grid{grid-template-columns:repeat(2,1fr)}.span3,.span4{grid-column:span 2}.two{grid-template-columns:1fr}}
</style>
</head>
<body>
<div class="wrap">
<header>
  <div><h1>Kotoba · Phone 2B · multi-language tool calling</h1><div class="sub" id="sub">loading…</div></div>
  <div class="pills">
    <span class="pill" id="pill-status">…</span>
    <span class="pill" id="pill-gpu">GPU …</span>
    <span class="pill" id="pill-penpen">PenPen …</span>
  </div>
</header>

<div class="card span6" style="margin-bottom:12px">
  <div class="row" style="margin-top:0"><span>progress</span><span id="prog-text">–</span></div>
  <div class="progress"><div class="bar" id="bar"></div></div>
  <div class="row"><span id="prog-left">–</span><span id="prog-right">–</span></div>
</div>

<div class="grid">
  <div class="card"><div class="k">Step</div><div class="v" id="v-step">–</div><div class="n" id="n-step">of –</div></div>
  <div class="card"><div class="k">Train loss</div><div class="v" id="v-loss">–</div><div class="n" id="n-loss">–</div></div>
  <div class="card"><div class="k">Eval loss</div><div class="v" id="v-eval">–</div><div class="n" id="n-eval">–</div></div>
  <div class="card"><div class="k">LR</div><div class="v" id="v-lr">–</div><div class="n" id="n-lr">–</div></div>
  <div class="card"><div class="k">Speed</div><div class="v" id="v-speed">–</div><div class="n" id="n-speed">–</div></div>
  <div class="card"><div class="k">Elapsed</div><div class="v" id="v-elapsed">–</div><div class="n" id="n-elapsed">–</div></div>
  <div class="card span3"><div class="k">ETA</div><div class="v" id="v-eta">–</div><div class="n" id="n-eta">–</div></div>
  <div class="card span3"><div class="k">VRAM (torch / GPU sysfs)</div><div class="v" id="v-vram">–</div><div class="n" id="n-vram">–</div></div>
</div>

<div class="two">
  <div class="card">
    <div class="k">Loss curve</div>
    <canvas id="chart" width="900" height="300"></canvas>
    <div class="row"><span><span class="dot ok"></span>train loss</span><span><span class="dot" style="background:var(--accent2)"></span>eval loss</span></div>
  </div>
  <div class="card">
    <div class="k">Evals</div>
    <table><thead><tr><th>step</th><th>eval loss</th><th>best</th></tr></thead><tbody id="evals"></tbody></table>
    <div class="k" style="margin-top:16px">System</div>
    <div id="sys" class="muted" style="font-size:12px;line-height:1.8"></div>
  </div>
</div>

<div class="two">
  <div class="card">
    <div class="k">Training log tail</div>
    <pre class="log" id="log">…</pre>
  </div>
  <div class="card">
    <div class="k">Dataset generation / notes</div>
    <pre class="log" id="conv" style="max-height:140px">…</pre>
    <div class="k" style="margin-top:16px">Run</div>
    <div id="runinfo" class="muted" style="font-size:12px;line-height:1.8"></div>
  </div>
</div>
</div>
<script>
const $ = id => document.getElementById(id);
let lastData = null;

function fmtMin(m){
  if(m==null) return '–';
  if(m < 60) return m.toFixed(1) + ' min';
  const h = Math.floor(m/60), mm = Math.round(m%60);
  return h + 'h ' + mm + 'm';
}
function fmtNum(x, d=3){ return (x==null || isNaN(x)) ? '–' : Number(x).toFixed(d); }

function drawChart(steps, evals, total){
  const c = $('chart');
  const dpr = window.devicePixelRatio || 1;
  const rect = c.getBoundingClientRect();
  const W = Math.max(300, rect.width), H = 300;
  if(c.width !== Math.round(W*dpr) || c.height !== Math.round(H*dpr)){
    c.width = Math.round(W*dpr); c.height = Math.round(H*dpr);
  }
  const ctx = c.getContext('2d');
  ctx.setTransform(dpr,0,0,dpr,0,0);
  ctx.clearRect(0,0,W,H);
  const pad = {l:48, r:14, t:14, b:26};
  const pw = W-pad.l-pad.r, ph = H-pad.t-pad.b;
  const pts = steps.filter(s=>s.loss!=null);
  const evs = evals.filter(e=>e.eval_loss!=null);
  if(!pts.length){
    ctx.fillStyle='#64748b'; ctx.font='13px ui-monospace'; ctx.fillText('waiting for first step…', pad.l, pad.t+20);
    return;
  }
  const xs = Math.max(total||1, ...pts.map(p=>p.step), ...evs.map(e=>e.step));
  const ys = [...pts.map(p=>p.loss), ...evs.map(e=>e.eval_loss)];
  let ymin = Math.min(...ys), ymax = Math.max(...ys);
  const yrange = Math.max(0.05, ymax-ymin);
  ymin = Math.max(0, ymin - yrange*0.12); ymax = ymax + yrange*0.12;
  const X = s => pad.l + (s/xs)*pw;
  const Y = v => pad.t + (1-(v-ymin)/(ymax-ymin))*ph;
  ctx.strokeStyle='#1b2837'; ctx.lineWidth=1; ctx.fillStyle='#7c8da3'; ctx.font='11px ui-monospace';
  for(let i=0;i<=4;i++){
    const v = ymin + (ymax-ymin)*i/4, y = Y(v);
    ctx.beginPath(); ctx.moveTo(pad.l,y); ctx.lineTo(pad.l+pw,y); ctx.stroke();
    ctx.fillText(v.toFixed(2), 6, y+4);
  }
  for(let i=0;i<=4;i++){
    const v = xs*i/4, x = X(v);
    ctx.beginPath(); ctx.moveTo(x,pad.t); ctx.lineTo(x,pad.t+ph); ctx.stroke();
    ctx.fillText(String(Math.round(v)), x-10, H-8);
  }
  // loss line
  const grad = ctx.createLinearGradient(0,pad.t,0,pad.t+ph);
  grad.addColorStop(0,'rgba(94,234,212,.35)'); grad.addColorStop(1,'rgba(94,234,212,0)');
  ctx.beginPath(); pts.forEach((p,i)=>{ const x=X(p.step), y=Y(p.loss); i?ctx.lineTo(x,y):ctx.moveTo(x,y); });
  ctx.strokeStyle='#5eead4'; ctx.lineWidth=2; ctx.stroke();
  ctx.lineTo(X(pts[pts.length-1].step), pad.t+ph); ctx.lineTo(X(pts[0].step), pad.t+ph); ctx.closePath();
  ctx.fillStyle=grad; ctx.fill();
  // last point
  const lp = pts[pts.length-1];
  ctx.beginPath(); ctx.arc(X(lp.step), Y(lp.loss), 4, 0, Math.PI*2); ctx.fillStyle='#5eead4'; ctx.fill();
  // eval line
  if(evs.length){
    ctx.beginPath(); evs.forEach((e,i)=>{ const x=X(e.step), y=Y(e.eval_loss); i?ctx.lineTo(x,y):ctx.moveTo(x,y); });
    ctx.strokeStyle='#f59e0b'; ctx.lineWidth=2; ctx.stroke();
    evs.forEach(e=>{ ctx.beginPath(); ctx.arc(X(e.step), Y(e.eval_loss), 4, 0, Math.PI*2); ctx.fillStyle='#f59e0b'; ctx.fill(); });
  }
}

async function tick(){
  try{
    const r = await fetch('/api/status', {cache:'no-store'});
    const d = await r.json();
    lastData = d;
    $('sub').textContent = `updated ${new Date(d.now*1000).toLocaleTimeString()} · ${d.start?.args?.lr ? 'lr '+d.start.args.lr : ''} · rank ${d.start?.args?.rank ?? '–'} · grad accum ${d.start?.args?.grad_accum ?? '–'}`;
    const pill = $('pill-status');
    if(d.done){ pill.className='pill done'; pill.textContent='done'; }
    else if(d.running && d.stale_sec!=null && d.stale_sec<1800){ pill.className='pill run'; pill.textContent='training'; }
    else if(d.running){ pill.className='pill warn'; pill.textContent='training · logging?'; }
    else { pill.className='pill warn'; pill.textContent='not running'; }
    if(d.gpu && d.gpu.used_gb!=null){ $('pill-gpu').textContent = `GPU ${d.gpu.used_gb}/${d.gpu.total_gb} GB (${d.gpu.pct}%)`; }
    if(d.penpen && d.penpen.free_gb!=null){ $('pill-penpen').textContent = `PenPen ${d.penpen.free_gb} GB free`; }

    const total = d.total_steps || 0, step = d.step || 0;
    $('bar').style.width = Math.min(100, d.progress_pct||0) + '%';
    $('prog-text').textContent = `${step} / ${total} steps (${fmtNum(d.progress_pct,1)}%)`;
    $('prog-left').textContent = total ? `${total-step} steps left` : '';
    $('prog-right').textContent = d.eta_min!=null ? `ETA ${fmtMin(d.eta_min)}` : '';
    $('v-step').textContent = step || '–'; $('n-step').textContent = `of ${total||'–'} · epoch ${d.steps.at(-1)?.epoch ?? '–'}`;
    $('v-loss').textContent = fmtNum(d.loss,4); $('n-loss').textContent = d.steps.length ? `${d.steps.length} logged points` : '';
    $('v-eval').textContent = fmtNum(d.eval_loss,4); $('n-eval').textContent = d.best_eval!=null ? `best ${fmtNum(d.best_eval,4)}${d.eval_step?' @ '+d.eval_step:''}` : 'not evaluated yet';
    $('v-lr').textContent = d.lr!=null ? Number(d.lr).toExponential(2) : '–'; $('n-lr').textContent = 'cosine + warmup';
    $('v-speed').textContent = d.sec_per_step!=null ? d.sec_per_step+'s' : '–'; $('n-speed').textContent = d.tok_per_s!=null ? d.tok_per_s+' tok/s · '+ (d.steps.at(-1)?.sec_per_step ?? '–') +'s last log' : '';
    $('v-elapsed').textContent = fmtMin(d.elapsed_min); $('n-elapsed').textContent = d.running ? `pid ${d.process?.pid ?? '–'} · rss ${d.process?.rss_gb ?? '–'} GB` : '';
    $('v-eta').textContent = fmtMin(d.eta_min); $('n-eta').textContent = d.eta_min!=null ? `finishes ~${new Date(Date.now()+d.eta_min*60000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}` : '';
    $('v-vram').textContent = d.vram_gb!=null ? Number(d.vram_gb).toFixed(2)+' GB' : '–';
    $('n-vram').textContent = d.gpu?.used_gb!=null ? `GPU total used ${d.gpu.used_gb} / ${d.gpu.total_gb} GB` : '';

    const tb = $('evals');
    tb.innerHTML = d.evals.length ? d.evals.map(e=>`<tr><td>${e.step}</td><td>${fmtNum(e.eval_loss,4)}</td><td>${fmtNum(e.best,4)}</td></tr>`).join('') : '<tr><td colspan="3" class="muted">no eval yet</td></tr>';
    $('sys').innerHTML = `RAM ${d.memory?.used_gb ?? '–'} / ${d.memory?.total_gb ?? '–'} GB (${d.memory?.available_gb ?? '–'} avail)<br>root free ${d.root?.free_gb ?? '–'} GB · PenPen free ${d.penpen?.free_gb ?? '–'} GB<br>log update age ${d.stale_sec ?? '–'} s`;
    $('runinfo').innerHTML = `model <span class="muted">${d.start?.args?.model ?? '–'}</span><br>train ${d.start?.train ?? '–'} · eval ${d.start?.eval ?? '–'} · epochs ${d.start?.epochs ?? '–'}<br>trainable ${d.start?.trainable ? (d.start.trainable/1e6).toFixed(1)+'M' : '–'} (${d.start?.trainable_pct ?? '–'}%)`;

    const logEl = $('log');
    const atBottom = logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 30;
    logEl.textContent = (d.log_tail||[]).join('\n') || 'waiting for log…';
    if(atBottom) logEl.scrollTop = logEl.scrollHeight;
    $('conv').textContent = (d.convert?.tail||[]).join('\n') || 'no conversion log';

    drawChart(d.steps||[], d.evals||[], d.total_steps||0);
  }catch(e){
    $('pill-status').className='pill warn'; $('pill-status').textContent='connection error';
    $('sub').textContent = 'monitor API unreachable: ' + e;
  }
}
tick(); setInterval(tick, 3000);
window.addEventListener('resize', ()=>{ if(lastData) drawChart(lastData.steps||[], lastData.evals||[], lastData.total_steps||0); });
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index():
    return HTML
