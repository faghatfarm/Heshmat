from pathlib import Path
from datetime import datetime
import shutil, py_compile

ROOT=Path(__file__).resolve().parent
REQUIRED=("backend.py","main.py","narrator_service.py","ui/index.html","ui/narrator.js","ui/styles.css","kokoro_engine.py","kokoro_worker.py")

def abort(message):
    print("ERROR:",message)
    raise SystemExit(1)

def replace_one(source,old,new,label):
    n=source.count(old)
    if n!=1:
        abort(f"{label}: expected one exact match, found {n}. No source files have been changed.")
    return source.replace(old,new,1)

def main():
    missing=[x for x in REQUIRED if not (ROOT/x).is_file()]
    if missing:
        abort("Run this script from the Heshmat project root. Missing: "+", ".join(missing))
    edits={}

    p=ROOT/"backend.py";s=p.read_text(encoding="utf-8")
    edits[p]=replace_one(s,
      'if key not in {"theme", "pdf_theme_mode", "narrator_highlight"}:',
      'if key not in {"theme", "pdf_theme_mode", "narrator_highlight", "voice_key", "kokoro_method", "kokoro_model", "kokoro_cpu_power"}:',
      "settings whitelist")

    p=ROOT/"main.py";s=p.read_text(encoding="utf-8")
    edits[p]=replace_one(s,'        api.narrator_stop()\n        api.ocr_shutdown()',
      '        api.narrator_stop()\n        api.narrator_shutdown_voice_engine()\n        api.ocr_shutdown()',"shutdown")

    p=ROOT/"narrator_service.py";s=p.read_text(encoding="utf-8")
    if "from kokoro_engine import KokoroEngine" in s:
        abort("Voice integration already appears to be installed.")
    s=replace_one(s,
      'from pdf_text import extract_native_page_text\n\nVOICES = {"en": "en-US-GuyNeural", "fa": "fa-IR-FaridNeural"}',
      'from pdf_text import extract_native_page_text\nfrom kokoro_engine import KokoroEngine, VOICE_CHOICES, VOICE_BY_KEY, CPU_PROFILES, DEFAULT_CPU_PROFILE\n\nVOICES = {"en": "en-US-GuyNeural", "fa": "fa-IR-FaridNeural"}',
      "narrator imports")
    s=replace_one(s,
      '        self.backend, self.synth, self.player_factory = backend, synth, player_factory\n        # ocr: OcrService (OCR text + one-page-ahead background OCR); smart: SmartPauseStore.',
      '''        self.backend, self.synth, self.player_factory = backend, synth, player_factory
        settings = backend.get_settings()
        self.voice_key = str(settings.get("voice_key", "edge_guy"))
        if self.voice_key not in VOICE_BY_KEY: self.voice_key = "edge_guy"
        self.kokoro_method = settings.get("kokoro_method", "engine")
        if self.kokoro_method not in ("engine", "stream"): self.kokoro_method = "engine"
        self.kokoro_model = settings.get("kokoro_model", "standard")
        if self.kokoro_model not in ("standard", "light"): self.kokoro_model = "standard"
        self.kokoro_cpu_power = settings.get("kokoro_cpu_power", DEFAULT_CPU_PROFILE)
        if self.kokoro_cpu_power not in CPU_PROFILES: self.kokoro_cpu_power = DEFAULT_CPU_PROFILE
        self._kokoro = KokoroEngine(backend.heshbil_data_dir, backend.heshmat_data_dir)
        self._kokoro.configure(self.kokoro_model, self.kokoro_cpu_power)
        self._kokoro_broken = False
        self._preview = False
        # ocr: OcrService (OCR text + one-page-ahead background OCR); smart: SmartPauseStore.''',
      "narrator constructor")
    s=replace_one(s,
      '            self.stop()\n            try:\n                from narrator import LivePlayer, Narration',
      '            self.stop()\n            self._kokoro.configure(self.kokoro_model, self.kokoro_cpu_power)\n            self._kokoro_broken = False\n            try:\n                from narrator import LivePlayer, Narration',
      "play engine configuration")
    s=replace_one(s,
      '''                session = Narration(
                    paragraphs, 0, self.synth,
                    lambda text: VOICES["fa" if is_persian(text) else "en"],
                    lambda: self.speed, player_factory=self.player_factory or LivePlayer,
                    volume=self.volume, wait_for_more=True, segment_cues=cues)''',
      '''                self._preview = False
                session = Narration(
                    paragraphs, 0, self._synthesize, self._voice_id_for,
                    lambda: self.speed, player_factory=self.player_factory or LivePlayer,
                    engine_failed=self._engine_failed,
                    stream_synth=(self._stream_synthesize if self.kokoro_method == "stream" else None),
                    volume=self.volume, wait_for_more=True, segment_cues=cues)''',
      "narration session wiring")
    s=replace_one(s,
      '    def set_option(self, name, value):\n        with self._lock:\n            if name == "speed":',
      '''    def _voice_id_for(self, text):
        if is_persian(text): return VOICES["fa"]
        choice = VOICE_BY_KEY.get(self.voice_key, VOICE_BY_KEY["edge_guy"])
        if choice["engine"] == "kokoro" and not self._kokoro_broken:
            return f"kokoro:{choice['voice']}:{choice['lang']}"
        return VOICES["en"]

    def _synthesize(self, text, voice_id, speed):
        if str(voice_id).startswith("kokoro:"):
            _tag, voice, lang = str(voice_id).split(":", 2)
            return self._kokoro.synthesize(text, voice, speed, lang)
        return self.synth(text, voice_id, speed)

    def _stream_synthesize(self, text, voice_id, speed):
        if not str(voice_id).startswith("kokoro:"):
            raise RuntimeError("Kokoro streaming was requested for a non-Kokoro voice.")
        _tag, voice, lang = str(voice_id).split(":", 2)
        yield from self._kokoro.synthesize_stream(text, voice, speed, lang)

    def _engine_failed(self, exc, voice_id):
        if str(voice_id).startswith("kokoro:"):
            self._kokoro_broken = True
            self._note = "Kokoro failed; continuing with Classic Guy."
            return True
        return False

    def voice_settings(self):
        return {"ok": True, "voices": VOICE_CHOICES, "voice_key": self.voice_key,
                "kokoro_method": self.kokoro_method, "kokoro_model": self.kokoro_model,
                "kokoro_cpu_power": self.kokoro_cpu_power, "kokoro": self._kokoro.status(),
                "persian_voice": "Farid · fa-IR-FaridNeural"}

    def preview_voice(self):
        with self._lock:
            self.stop()
            self._kokoro.configure(self.kokoro_model, self.kokoro_cpu_power)
            try:
                from narrator import LivePlayer, Narration
                self._preview = True
                self._kokoro_broken = False
                self._page_count = 1
                self._pages = [0]
                self._pdf_mode = False
                session = Narration(
                    ["Hello. This is a preview of the selected Heshmat voice."], 0,
                    self._synthesize, self._voice_id_for, lambda: self.speed,
                    player_factory=self.player_factory or LivePlayer,
                    engine_failed=self._engine_failed,
                    stream_synth=(self._stream_synthesize if self.kokoro_method == "stream" else None),
                    volume=self.volume, wait_for_more=False)
                session.start()
                self._session = session
                return self.status()
            except Exception as exc:
                self._preview = False
                return {"ok": False, "error": str(exc)}

    def shutdown_voice_engine(self):
        self._kokoro.shutdown()
        return {"ok": True}

    def set_option(self, name, value):
        with self._lock:
            if name == "speed":''',
      "voice synthesis and preview methods")
    s=replace_one(s,
      '''            elif name == "volume":
                self.volume = max(0.0, min(1.0, float(value)))
                if self._session:
                    self._session.set_volume(self.volume)
            else:
                return {"ok": False, "error": "Unsupported option."}''',
      '''            elif name == "volume":
                self.volume = max(0.0, min(1.0, float(value)))
                if self._session: self._session.set_volume(self.volume)
            elif name == "voice":
                key = str(value)
                if key not in VOICE_BY_KEY: return {"ok": False, "error": "Unknown voice selection."}
                self.voice_key = key; self._kokoro_broken = False
                self.backend.save_setting("voice_key", key)
            elif name == "engine_mode":
                mode = str(value)
                if mode not in ("standard", "streaming"): return {"ok": False, "error": "Unknown generation mode."}
                self.kokoro_method = "stream" if mode == "streaming" else "engine"
                self.backend.save_setting("kokoro_method", self.kokoro_method)
            elif name == "model_quality":
                quality = str(value)
                if quality not in ("standard", "light"): return {"ok": False, "error": "Unknown model quality."}
                self.kokoro_model = quality
                if self._session is None: self._kokoro.configure(quality, self.kokoro_cpu_power)
                self.backend.save_setting("kokoro_model", quality)
            elif name == "cpu_power":
                profile = str(value)
                if profile not in CPU_PROFILES: return {"ok": False, "error": "Unknown CPU profile."}
                self.kokoro_cpu_power = profile
                if self._session is None: self._kokoro.configure(self.kokoro_model, profile)
                self.backend.save_setting("kokoro_cpu_power", profile)
            else:
                return {"ok": False, "error": "Unsupported option."}''',
      "voice options")
    s=replace_one(s,
      '    def narrator_highlight(self, enabled=None): return self._narrator.set_highlight(enabled)\n\n    def open_book(self, book_id):',
      '''    def narrator_highlight(self, enabled=None): return self._narrator.set_highlight(enabled)
    def narrator_voice_settings(self): return self._narrator.voice_settings()
    def narrator_preview_voice(self): return self._narrator.preview_voice()
    def narrator_shutdown_voice_engine(self): return self._narrator.shutdown_voice_engine()

    def open_book(self, book_id):''',
      "voice API endpoints")
    edits[p]=s

    p=ROOT/"ui/index.html";s=p.read_text(encoding="utf-8")
    old='''          <div class="sectionrow">
            <h3>Voice</h3>
            <span class="count">Edge TTS · online</span>
          </div>

          <div class="voiceitem">
            <div>
              <strong>English</strong>
              <small>Guy · en-US-GuyNeural</small>
            </div>
          </div>

          <div class="voiceitem">
            <div>
              <strong>Persian</strong>
              <small>Farid · fa-IR-FaridNeural</small>
            </div>
          </div>

          <div class="divider"></div>'''
    new='''          <div class="sectionrow"><h3>Voice</h3><span class="count" id="voiceEngineStatus">Checking voice engine…</span></div>
          <div class="voice-setting-row">
            <label for="voiceChoice">English voice</label>
            <div class="voice-choice-controls">
              <select class="smallselect voice-select" id="voiceChoice" aria-label="English narration voice">
                <option value="edge_guy">Classic · Guy (online)</option>
                <option value="heart">Heart · female, US</option><option value="bella">Bella · female, US</option>
                <option value="nicole">Nicole · female, US</option><option value="liam">Liam · male, US</option>
                <option value="michael">Michael · male, US</option><option value="onyx">Onyx · male, US</option>
                <option value="puck">Puck · male, US</option><option value="fable">Fable · male, UK</option>
              </select>
              <button class="btn small" id="voicePreview" type="button">▶ Preview</button>
            </div>
          </div>
          <div class="voiceitem"><div><strong>Persian</strong><small>Farid · fa-IR-FaridNeural · selected automatically for Persian text</small></div></div>
          <div class="footerhint" id="voiceFilesStatus">Checking the existing Heshbil voice files…</div>
          <div class="divider"></div>
          <div class="sectionrow"><h3>Engine</h3><span class="count">Kokoro · local</span></div>
          <div class="voice-setting-row"><label for="kokoroMode">Generation mode</label>
            <select class="smallselect" id="kokoroMode"><option value="standard">Standard</option><option value="streaming">Streaming</option></select></div>
          <div class="voice-setting-row"><label for="kokoroQuality">Voice model</label>
            <select class="smallselect" id="kokoroQuality"><option value="standard">Standard quality</option><option value="light">Light (smaller model)</option></select></div>
          <div class="voice-setting-row"><label for="kokoroCpuPower">CPU performance</label>
            <select class="smallselect" id="kokoroCpuPower">
              <option>Silent (1 CPU thread + power saving)</option><option>Quiet (2 CPU threads)</option>
              <option>Balanced (4 CPU threads)</option><option>Fast (all CPU threads)</option>
            </select></div>
          <div class="footerhint" id="kokoroModeHint">Standard prepares a complete segment. Streaming plays batches as Kokoro generates them. Engine settings apply to the next playback session.</div>
          <div class="divider"></div>'''
    edits[p]=replace_one(s,old,new,"Audio Voice section")

    p=ROOT/"ui/narrator.js";s=p.read_text(encoding="utf-8")
    old="option('narratorVolume','narratorVolumeValue','volume',v=>Math.round(v*100)+'%');\ndocument.querySelector('.nav[data-page=\"audio\"]').addEventListener('click',poll);\n})();"
    new='''option('narratorVolume','narratorVolumeValue','volume',v=>Math.round(v*100)+'%');
async function loadVoiceSettings(){
 try{
  const r=await callApi('narrator_voice_settings');if(!r?.ok)return;
  $('voiceChoice').value=r.voice_key||'edge_guy';
  $('kokoroMode').value=r.kokoro_method==='stream'?'streaming':'standard';
  $('kokoroQuality').value=r.kokoro_model||'standard';
  $('kokoroCpuPower').value=r.kokoro_cpu_power||'Quiet (2 CPU threads)';
  const k=r.kokoro||{};
  $('voiceEngineStatus').textContent=k.ready?'Kokoro ready':'Kokoro not ready';
  $('voiceFilesStatus').textContent=k.ready
   ?`Kokoro models detected · ${k.model} · shared Heshbil files`
   :(!k.model_ready?`Kokoro model files not found in ${k.voices_path||'the Heshbil voices folder'}.`
     :'Kokoro Python packages were not found in the isolated environments.');
 }catch(e){$('voiceEngineStatus').textContent='Voice status unavailable'}
}
async function setVoiceOption(name,value){
 try{const r=await callApi('narrator_set',name,value);if(!r?.ok)throw new Error(r?.error||'Could not save setting.');toast('Voice setting saved.')}
 catch(e){toast(e.message)}
}
$('voiceChoice').addEventListener('change',()=>setVoiceOption('voice',$('voiceChoice').value));
$('kokoroMode').addEventListener('change',()=>setVoiceOption('engine_mode',$('kokoroMode').value));
$('kokoroQuality').addEventListener('change',()=>setVoiceOption('model_quality',$('kokoroQuality').value));
$('kokoroCpuPower').addEventListener('change',()=>setVoiceOption('cpu_power',$('kokoroCpuPower').value));
$('voicePreview').addEventListener('click',async()=>{
 if(state!=='stopped'){toast('Stop narration before previewing a voice.');return}
 try{const r=await callApi('narrator_preview_voice');if(r?.state)show(r);else if(r?.error)toast(r.error)}
 catch(e){toast(e.message)}
});
window.addEventListener('pywebviewready',loadVoiceSettings);
document.querySelector('.nav[data-page="audio"]').addEventListener('click',()=>{poll();loadVoiceSettings()});
})();'''
    edits[p]=replace_one(s,old,new,"Audio UI handlers")

    p=ROOT/"ui/styles.css";s=p.read_text(encoding="utf-8")
    if "/* Heshmat voice and engine settings */" not in s:
        s+='''

/* Heshmat voice and engine settings */
.voice-setting-row{display:grid;grid-template-columns:145px minmax(0,1fr);align-items:center;gap:12px;padding:8px 0;border-bottom:1px solid var(--line);font-size:11px}
.voice-setting-row label{color:var(--ink)}
.voice-choice-controls{display:flex;align-items:center;gap:7px;min-width:0}
.voice-select{flex:1;min-width:0}
.voice-setting-row .smallselect{max-width:100%;min-width:0}
.btn.small{height:30px;padding:0 10px;white-space:nowrap}
#voiceFilesStatus,#kokoroModeHint{line-height:1.55}
@media(max-width:720px){.voice-setting-row{grid-template-columns:1fr;gap:5px}.voice-choice-controls{width:100%}}
.darkmode .voice-setting-row{border-color:var(--line)}
.darkmode .voice-setting-row .smallselect{background:var(--panel);color:var(--ink);border-color:var(--line2)}
.sepiaMode .voice-setting-row .smallselect{background:var(--panel);color:var(--ink)}
'''
    edits[p]=s

    for p,s in edits.items():
        if p.suffix==".py": compile(s,str(p),"exec")
    backup=ROOT/"voice_integration_backups"/datetime.now().strftime("%Y%m%d_%H%M%S")
    backup.mkdir(parents=True,exist_ok=True)
    for p,s in edits.items():
        shutil.copy2(p,backup/p.name)
        p.write_text(s,encoding="utf-8",newline="\n")
    for name in ("backend.py","main.py","narrator_service.py"):
        py_compile.compile(str(ROOT/name),doraise=True)
    print("SUCCESS: Heshmat Voice and Engine settings installed.")
    print("Updated:",", ".join(p.name for p in edits))
    print("Backups:",backup)
    print("Audio Export, GPU settings, requirements.txt, and Heshbil files were not changed.")

if __name__=="__main__":
    main()
