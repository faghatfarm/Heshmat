"""Isolated CPU Kokoro engine. Reads existing Heshbil model files without modifying them."""
from __future__ import annotations
import base64, json, os, queue, subprocess, sys, threading, time
from pathlib import Path

VOICE_CHOICES = [
 {"key":"edge_guy","name":"Classic Guy","label":"Classic · Guy (online)","engine":"edge","voice":"en-US-GuyNeural","language":"English"},
 {"key":"heart","name":"Heart","label":"Heart · female, US","engine":"kokoro","voice":"af_heart","lang":"en-us","language":"English"},
 {"key":"bella","name":"Bella","label":"Bella · female, US","engine":"kokoro","voice":"af_bella","lang":"en-us","language":"English"},
 {"key":"nicole","name":"Nicole","label":"Nicole · female, US","engine":"kokoro","voice":"af_nicole","lang":"en-us","language":"English"},
 {"key":"liam","name":"Liam","label":"Liam · male, US","engine":"kokoro","voice":"am_liam","lang":"en-us","language":"English"},
 {"key":"michael","name":"Michael","label":"Michael · male, US","engine":"kokoro","voice":"am_michael","lang":"en-us","language":"English"},
 {"key":"onyx","name":"Onyx","label":"Onyx · male, US","engine":"kokoro","voice":"am_onyx","lang":"en-us","language":"English"},
 {"key":"puck","name":"Puck","label":"Puck · male, US","engine":"kokoro","voice":"am_puck","lang":"en-us","language":"English"},
 {"key":"fable","name":"Fable","label":"Fable · male, UK","engine":"kokoro","voice":"bm_fable","lang":"en-gb","language":"English"},
]
VOICE_BY_KEY={v["key"]:v for v in VOICE_CHOICES}
CPU_PROFILES={
 "Silent (1 CPU thread + power saving)":(1,True),
 "Quiet (2 CPU threads)":(2,False),
 "Balanced (4 CPU threads)":(4,False),
 "Fast (all CPU threads)":(0,False),
}
DEFAULT_CPU_PROFILE="Quiet (2 CPU threads)"
MODELS={"standard":("kokoro-v1.0.onnx",200_000_000),"light":("kokoro-v1.0.int8.onnx",50_000_000)}
VOICE_FILE=("voices-v1.0.bin",10_000_000)

def _python_candidates(project,heshbil):
 paths=[project/".kokoro_env/Scripts/python.exe",heshbil/".kokoro_env/Scripts/python.exe",
        Path.home()/".kokoro_env/Scripts/python.exe",heshbil/".venv/Scripts/python.exe",
        project/".venv/Scripts/python.exe",Path(sys.executable)]
 seen=set()
 for p in paths:
  if str(p).casefold() not in seen and p.is_file():
   seen.add(str(p).casefold()); yield p

def _has_packages(python):
 try:
  r=subprocess.run([str(python),"-c","import kokoro_onnx, onnxruntime, numpy"],
      capture_output=True,timeout=6,creationflags=0x08000000 if os.name=="nt" else 0)
  return r.returncode==0
 except Exception:return False

class KokoroEngine:
 def __init__(self,heshbil_data_dir,heshmat_data_dir):
  self.heshbil=Path(heshbil_data_dir); self.data=Path(heshmat_data_dir)
  self.root=Path(__file__).resolve().parent; self.voices=self.heshbil/"voices"
  self.worker=self.root/"kokoro_worker.py"; self.quality="standard"; self.profile=DEFAULT_CPU_PROFILE
  self.python=None; self.proc=None; self.messages=None; self.lock=threading.RLock()
  self.next_id=1; self.active_model=None
 def _model(self):
  return self.voices/MODELS[self.quality][0]
 def status(self):
  model=self._model(); vf=self.voices/VOICE_FILE[0]
  model_ok=model.is_file() and model.stat().st_size>=MODELS[self.quality][1]
  voice_ok=vf.is_file() and vf.stat().st_size>=VOICE_FILE[1]
  py_ok=any(_has_packages(p) for p in _python_candidates(self.root,self.heshbil))
  return {"ready":bool(model_ok and voice_ok and py_ok and self.worker.is_file()),
          "model_ready":bool(model_ok and voice_ok),"python_ready":bool(py_ok),
          "model":model.name,"voices_path":str(self.voices)}
 def configure(self,quality=None,profile=None):
  quality=quality if quality in MODELS else self.quality
  profile=profile if profile in CPU_PROFILES else self.profile
  if quality!=self.quality or profile!=self.profile:
   self.shutdown(); self.quality=quality; self.profile=profile
 def _find_python(self):
  if self.python and self.python.is_file() and _has_packages(self.python):return self.python
  for p in _python_candidates(self.root,self.heshbil):
   if _has_packages(p):self.python=p;return p
  raise RuntimeError("Kokoro packages are not installed in .kokoro_env, the Heshbil environment, or Heshmat .venv.")
 def _alive(self):return self.proc is not None and self.proc.poll() is None
 def _reader(self,proc,q):
  try:
   for line in proc.stdout:
    try:
     if line.lstrip().startswith("{"):q.put(json.loads(line))
    except ValueError:pass
  finally:q.put(None)
 def _start(self):
  if self._alive() and self.active_model==self._model():return
  self.shutdown()
  model=self._model(); voices=self.voices/VOICE_FILE[0]
  if not model.is_file() or model.stat().st_size<MODELS[self.quality][1]:
   raise RuntimeError(f"Kokoro model missing/incomplete: {model}.")
  if not voices.is_file() or voices.stat().st_size<VOICE_FILE[1]:
   raise RuntimeError(f"Kokoro voice data missing/incomplete: {voices}.")
  py=self._find_python(); threads,eco=CPU_PROFILES[self.profile]
  if not threads:threads=os.cpu_count() or 4
  self.data.mkdir(parents=True,exist_ok=True)
  log=open(self.data/"kokoro_worker.log","a",encoding="utf-8")
  log.write(f"\n=== {time.ctime()} Kokoro start ===\n");log.flush()
  self.proc=subprocess.Popen([str(py),str(self.worker),str(model),str(voices),str(threads),"eco" if eco else "normal"],
   stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True,encoding="utf-8",bufsize=1,
   creationflags=0x08000000 if os.name=="nt" else 0)
  log.close();self.messages=queue.Queue()
  threading.Thread(target=self._reader,args=(self.proc,self.messages),daemon=True).start()
  try:msg=self.messages.get(timeout=240)
  except queue.Empty:self.shutdown();raise RuntimeError("Kokoro startup timed out. Check .heshmat/kokoro_worker.log.")
  if msg is None or msg.get("fatal") or not msg.get("ready"):
   detail=(msg or {}).get("fatal","Worker exited during startup.")
   self.shutdown();raise RuntimeError("Kokoro initialization failed: "+str(detail)[-800:])
  self.active_model=model
 def _send_request(self,payload,timeout=300):
  self._start();rid=self.next_id;self.next_id+=1
  self.proc.stdin.write(json.dumps(dict(payload,id=rid),ensure_ascii=False)+"\n");self.proc.stdin.flush()
  deadline=time.monotonic()+timeout
  while True:
   left=deadline-time.monotonic()
   if left<=0:self.shutdown();raise RuntimeError("Kokoro speech generation timed out.")
   try:m=self.messages.get(timeout=min(left,1))
   except queue.Empty:
    if not self._alive():self.shutdown();raise RuntimeError("Kokoro worker exited.")
    continue
   if m is None:self.shutdown();raise RuntimeError("Kokoro worker closed unexpectedly.")
   if m.get("id")==rid:return m
 def synthesize(self,text,voice,speed,lang):
  import numpy as np
  with self.lock:
   m=self._send_request({"text":str(text),"voice":voice,"speed":float(speed),"lang":lang,"stream":False})
   if m.get("error"):raise RuntimeError(str(m["error"])[-700:])
   if m.get("skip"):raise RuntimeError("Kokoro returned no audio.")
   return np.frombuffer(base64.b64decode(m["pcm"]),dtype="<i2").astype(np.float32)/32768.0,int(m.get("rate",24000))
 def synthesize_stream(self,text,voice,speed,lang):
  import numpy as np
  with self.lock:
   self._start();rid=self.next_id;self.next_id+=1;done=False
   try:
    self.proc.stdin.write(json.dumps({"id":rid,"text":str(text),"voice":voice,"speed":float(speed),"lang":lang,"stream":True})+"\n")
    self.proc.stdin.flush();deadline=time.monotonic()+300
    while True:
     left=deadline-time.monotonic()
     if left<=0:self.shutdown();raise RuntimeError("Kokoro streaming timed out.")
     try:m=self.messages.get(timeout=min(left,1))
     except queue.Empty:
      if not self._alive():self.shutdown();raise RuntimeError("Kokoro worker exited during streaming.")
      continue
     if m is None:self.shutdown();raise RuntimeError("Kokoro worker closed during streaming.")
     if m.get("id")!=rid:continue
     if m.get("chunk"):
      audio=np.frombuffer(base64.b64decode(m["pcm"]),dtype="<i2").astype(np.float32)/32768.0
      if audio.size:yield audio,int(m.get("rate",24000))
     elif m.get("done") or m.get("cancelled"):done=True;break
     elif m.get("error"):done=True;raise RuntimeError(str(m["error"])[-700:])
   finally:
    if not done and self._alive():
     try:self.proc.stdin.write(json.dumps({"op":"cancel","id":rid})+"\n");self.proc.stdin.flush()
     except Exception:pass
 def shutdown(self):
  p,self.proc=self.proc,None;self.messages=None;self.active_model=None
  if p is None:return
  try:
   if p.poll() is None:p.stdin.write('{"op":"quit"}\n');p.stdin.flush();p.wait(timeout=2)
  except Exception:
   try:p.kill()
   except Exception:pass
  for pipe in (p.stdin,p.stdout):
   try:pipe.close()
   except Exception:pass
