import glob
import os
import shutil
import subprocess
import tempfile
import textwrap
import threading
import time
import uuid

import yt_dlp
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel
from yt_dlp.utils import download_range_func

app = FastAPI()
JOBS = {}
WORK = tempfile.mkdtemp()
MAX_LEN = 90  # seconds per clip
SEM = threading.Semaphore(2)  # two clips at a time on a free server
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


class Req(BaseModel):
    url: str
    start: float
    end: float
    vertical: bool = True
    caption: str = ""


def run(jid, r):
    job = JOBS[jid]
    d = os.path.join(WORK, jid)
    os.makedirs(d, exist_ok=True)
    try:
        with SEM:
            job["status"] = "downloading"
            opts = {
                "outtmpl": os.path.join(d, "src.%(ext)s"),
                "format": "bv*[height<=720]+ba/b[height<=720]/b",
                "download_ranges": download_range_func(None, [(r.start, r.end)]),
                "force_keyframes_at_cuts": True,
                "merge_output_format": "mp4",
                "noplaylist": True,
                "quiet": True,
            }
            cookies = os.environ.get("YT_COOKIES")
            if cookies:
                cp = os.path.join(d, "cookies.txt")
                with open(cp, "w") as f:
                    f.write(cookies)
                opts["cookiefile"] = cp
            with yt_dlp.YoutubeDL(opts) as y:
                y.download([r.url])
            src = glob.glob(os.path.join(d, "src.*"))[0]

            job["status"] = "processing"
            if r.vertical:
                base = (
                    "[0:v]split=2[a][b];"
                    "[a]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,boxblur=20:5[bg];"
                    "[b]scale=720:1280:force_original_aspect_ratio=decrease[fg];"
                    "[bg][fg]overlay=(W-w)/2:(H-h)/2"
                )
            else:
                base = "[0:v]scale='min(1280,iw)':-2"
            text = r.caption.strip()[:60]
            if text:
                tf = os.path.join(d, "cap.txt")
                with open(tf, "w") as f:
                    f.write(textwrap.fill(text, 18))
                base += (
                    f",drawtext=fontfile={FONT}:textfile={tf}:fontcolor=white:"
                    "fontsize=w/14:borderw=4:bordercolor=black:"
                    "x=(w-text_w)/2:y=h*0.1:line_spacing=8"
                )
            out = os.path.join(d, "clip.mp4")
            subprocess.run(
                ["ffmpeg", "-y", "-i", src, "-filter_complex", base + "[v]",
                 "-map", "[v]", "-map", "0:a?", "-c:v", "libx264",
                 "-preset", "veryfast", "-crf", "26", "-c:a", "aac",
                 "-movflags", "+faststart", out],
                check=True, capture_output=True,
            )
            job["file"] = out
            job["status"] = "done"
    except Exception as e:  # report a short reason to the page
        job["status"] = "error"
        job["error"] = str(e)[-300:]


def cleaner():
    while True:
        time.sleep(300)
        for jid in list(JOBS):
            if time.time() - JOBS[jid]["t"] > 1800:
                shutil.rmtree(os.path.join(WORK, jid), ignore_errors=True)
                JOBS.pop(jid, None)


threading.Thread(target=cleaner, daemon=True).start()


@app.post("/api/jobs")
def create(r: Req):
    if not r.url.startswith(("http://", "https://")):
        raise HTTPException(400, "Paste a full link starting with https://")
    if r.end <= r.start or r.start < 0:
        raise HTTPException(400, "End time must be after start time.")
    if r.end - r.start > MAX_LEN:
        raise HTTPException(400, f"Clips can be up to {MAX_LEN} seconds.")
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {"status": "queued", "t": time.time()}
    threading.Thread(target=run, args=(jid, r), daemon=True).start()
    return {"id": jid}


@app.get("/api/jobs/{jid}")
def status(jid: str):
    j = JOBS.get(jid)
    if not j:
        raise HTTPException(404, "Job not found")
    return {"status": j["status"], "error": j.get("error", "")}


@app.get("/api/jobs/{jid}/file")
def file(jid: str):
    j = JOBS.get(jid)
    if not j or j["status"] != "done":
        raise HTTPException(404, "Clip not ready")
    return FileResponse(j["file"], media_type="video/mp4", filename="clip.mp4")


@app.get("/", response_class=HTMLResponse)
def home():
    return PAGE


PAGE = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Clipper</title>
<style>
:root{--bg:#0e0e11;--card:#1a1a20;--line:#2c2c35;--text:#f3f1ee;--mute:#9a97a3;--acc:#ff7a1a;--ok:#3ddc84;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,-apple-system,sans-serif}
main{max-width:520px;margin:0 auto;padding:18px 16px 40px}
h1{font-size:28px;margin:4px 0 2px}
.sub{color:var(--mute);margin:0 0 16px}
.row{display:flex;gap:10px;margin-top:12px}
.f{flex:1;min-width:0;background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.f label{display:block;color:var(--mute);font-size:13px}
.f input,.f select{width:100%;background:none;border:0;color:var(--text);font-size:18px;font-weight:600;outline:none}
.f select option{background:#1a1a20}
.lf{display:flex;align-items:center;gap:6px;padding:6px 6px 6px 12px}
.lf input{font-size:16px;font-weight:500}
#p{background:none;border:0;color:var(--acc);padding:8px;display:flex}
#go{width:100%;margin-top:14px;background:var(--acc);color:#1a0d00;border:0;border-radius:14px;padding:15px;font-size:17px;font-weight:700}
#go:disabled{opacity:.5}
#m{margin-top:12px;color:var(--mute);min-height:1.5em}
#out{display:none;margin-top:18px;border-top:1px solid var(--line);padding-top:16px}
video{width:100%;max-height:70vh;background:#000;border-radius:14px}
#dl{display:block;text-align:center;margin-top:12px;background:var(--ok);color:#06210f;text-decoration:none;border-radius:14px;padding:14px;font-weight:700}
</style></head><body><main>
<h1>Clipper</h1>
<p class="sub">Paste a video link. Pick the moment. Get a Short.</p>
<div class="f lf"><input id="u" type="url" inputmode="url" placeholder="Paste a video link" aria-label="Video link">
<button id="p" type="button" aria-label="Paste link"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="8" y="3" width="8" height="4" rx="1"/><path d="M16 5h2a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h2"/></svg></button></div>
<div class="row">
<div class="f"><label for="s">Start (sec)</label><input id="s" type="number" min="0" step="0.1" value="0"></div>
<div class="f"><label for="e">End (sec)</label><input id="e" type="number" min="0" step="0.1" value="30"></div></div>
<div class="row">
<div class="f"><label for="fmt">Format</label><select id="fmt"><option value="v">Shorts 9:16</option><option value="o">Original</option></select></div>
<div class="f"><label for="c">Caption (optional)</label><input id="c" maxlength="60" placeholder="Wait for it..."></div></div>
<button id="go" type="button">Make clip</button>
<div id="m" role="status"></div>
<div id="out"><video id="r" controls playsinline></video><a id="dl" download="clip.mp4">Download clip</a></div>
</main>
<script>
const $=i=>document.getElementById(i);
$('p').onclick=async()=>{try{$('u').value=(await navigator.clipboard.readText()).trim()}catch(x){$('m').textContent='Paste was blocked. Long-press the box and paste.'}};
$('go').onclick=async()=>{
  const body={url:$('u').value.trim(),start:+$('s').value,end:+$('e').value,vertical:$('fmt').value==='v',caption:$('c').value.trim()};
  $('go').disabled=true;$('out').style.display='none';$('m').textContent='Sending...';
  try{
    const r=await fetch('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const j=await r.json(); if(!r.ok) throw new Error(j.detail||'Request failed');
    const names={queued:'Waiting in line...',downloading:'Downloading the moment...',processing:'Making your Short...'};
    while(true){
      await new Promise(z=>setTimeout(z,2000));
      const s=await (await fetch('/api/jobs/'+j.id)).json();
      if(s.status==='done'){const u='/api/jobs/'+j.id+'/file';$('r').src=u;$('dl').href=u;$('out').style.display='block';$('m').textContent='Your clip is ready.';break}
      if(s.status==='error') throw new Error(s.error);
      $('m').textContent=names[s.status]||'Working...';
    }
  }catch(x){$('m').textContent='Failed: '+x.message}
  $('go').disabled=false;
};
</script></body></html>"""
