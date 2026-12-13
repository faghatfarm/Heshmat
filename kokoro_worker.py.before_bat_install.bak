"""CPU-only Kokoro worker process; JSON-line control, in-memory PCM audio."""
import sys,os,json,base64,asyncio,traceback,threading,queue
import numpy as np

def send(obj):
 sys.stdout.write(json.dumps(obj,ensure_ascii=False)+"\n");sys.stdout.flush()

def main():
 if len(sys.argv)<4:send({"fatal":"Missing worker arguments"});return 2
 model,voices=sys.argv[1],sys.argv[2];threads=max(1,int(sys.argv[3]));eco=len(sys.argv)>4 and sys.argv[4]=="eco"
 try:
  if eco and os.name=="nt":
   try:
    import ctypes
    from ctypes import wintypes
    class PT(ctypes.Structure):_fields_=[("Version",wintypes.ULONG),("ControlMask",wintypes.ULONG),("StateMask",wintypes.ULONG)]
    v=PT(1,1,1);ctypes.windll.kernel32.SetProcessInformation(ctypes.windll.kernel32.GetCurrentProcess(),4,ctypes.byref(v),ctypes.sizeof(v))
   except Exception:pass
  import onnxruntime as ort
  from kokoro_onnx import Kokoro
  opts=ort.SessionOptions();opts.intra_op_num_threads=threads;opts.inter_op_num_threads=1
  for key in ("session.intra_op.allow_spinning","session.inter_op.allow_spinning"):
   try:opts.add_session_config_entry(key,"0")
   except Exception:pass
  session=ort.InferenceSession(model,sess_options=opts,providers=["CPUExecutionProvider"])
  engine=Kokoro.from_session(session,voices)
  engine.create("Hello.",voice="af_heart",speed=1.0,lang="en-us")
  send({"ready":True})
 except BaseException:send({"fatal":traceback.format_exc()[-1200:]});return 2
 incoming=queue.Queue();cancelled=set();guard=threading.Lock()
 def read():
  for line in sys.stdin:
   try:r=json.loads(line.strip())
   except Exception:continue
   if r.get("op")=="cancel":
    with guard:cancelled.add(r.get("id"))
   else:
    incoming.put(r)
    if r.get("op")=="quit":return
  incoming.put(None)
 def is_cancelled(rid):
  with guard:return rid in cancelled
 threading.Thread(target=read,daemon=True).start()
 while True:
  req=incoming.get()
  if req is None or req.get("op")=="quit":return 0
  rid=req.get("id")
  try:
   if req.get("stream"):
    async def stream_it():
     try:
      stream=engine.create_stream(req["text"],voice=req["voice"],speed=float(req["speed"]),lang=req["lang"])
      try:
       async for samples,rate in stream:
        if is_cancelled(rid):break
        audio=np.asarray(samples,dtype=np.float32).reshape(-1)
        if audio.size:
         pcm=(np.clip(audio,-1,1)*32767).astype("<i2").tobytes()
         send({"id":rid,"chunk":True,"rate":int(rate),"pcm":base64.b64encode(pcm).decode("ascii")})
      finally:
       try:await stream.aclose()
       except Exception:pass
      send({"id":rid,"cancelled" if is_cancelled(rid) else "done":True})
     except Exception:send({"id":rid,"error":traceback.format_exc()[-900:]})
     finally:
      with guard:cancelled.discard(rid)
    asyncio.run(stream_it())
   else:
    samples,rate=engine.create(req["text"],voice=req["voice"],speed=float(req["speed"]),lang=req["lang"])
    audio=np.asarray(samples,dtype=np.float32).reshape(-1)
    if not audio.size:send({"id":rid,"skip":True})
    else:
     pcm=(np.clip(audio,-1,1)*32767).astype("<i2").tobytes()
     send({"id":rid,"rate":int(rate),"pcm":base64.b64encode(pcm).decode("ascii")})
  except Exception:send({"id":rid,"error":traceback.format_exc()[-900:]})

if __name__=="__main__":raise SystemExit(main())
