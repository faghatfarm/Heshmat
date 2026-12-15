(()=>{
let state='stopped',timer=null,busy=false,shownWarning='',voiceTimer=null;
const play=$('narratorPlay'),stopBtn=$('narratorStop');
const labels={stopped:'Ready',buffering:'Preparing audio…',playing:'Playing',paused:'Paused'};
function show(r){
  state=r.state||'stopped';
  const active=state!=='stopped',running=active&&state!=='paused';
  play.textContent=running?'Ⅱ':'▶';
  play.classList.toggle('is-pause',running);
  play.title=running?'Pause':state==='paused'?'Resume':'Play from the current page';
  play.setAttribute('aria-label',play.title);
  stopBtn.disabled=!active;
  $('narratorState').textContent=labels[state];
  $('narratorInfo').textContent=!active?'Play starts from the page open in Reading.':r.preview?'Voice preview':(r.warning||r.note||`Page ${r.page+1} of ${r.page_count}`);
  $('narratorProgress').style.width=active&&!r.preview?((r.page+1)/r.page_count*100)+'%':'0%';
  if(r.warning&&r.warning!==shownWarning)toast(r.warning);
  shownWarning=r.warning||'';
  if(r.error)toast(r.error);
  clearTimeout(timer);
  if(active)timer=setTimeout(poll,500);
  document.dispatchEvent(new CustomEvent('heshmat:narrator',{detail:{state}}));
}
async function poll(){if(busy)return;try{const r=await callApi('narrator_status');if(!busy)show(r)}catch(e){toast(e.message)}}
async function act(name,...args){
  if(busy)return;busy=true;clearTimeout(timer);play.disabled=true;
  try{const r=await callApi(name,...args);if(r.state)show(r);else{show({state:'stopped'});toast(r.error)}}
  catch(e){toast(e.message)}
  finally{busy=false;play.disabled=false}
}
play.onclick=()=>{
  if(state!=='stopped')act('narrator_toggle_pause');
  else if(!activeBook)toast('Open a book first.');
  else{$('narratorState').textContent=labels.buffering;act('narrator_play',currentPage)}
};
stopBtn.onclick=()=>act('narrator_stop');
function option(id,out,name,format){
  const input=$(id);
  input.oninput=()=>{$(out).textContent=format(input.value/100)};
  input.onchange=()=>callApi('narrator_set',name,input.value/100).catch(e=>toast(e.message));
}
option('narratorSpeed','narratorSpeedValue','speed',v=>v.toFixed(2).replace(/0$/,'')+'×');
option('narratorVolume','narratorVolumeValue','volume',v=>Math.round(v*100)+'%');
function showVoiceStatus(r){
  const k=r.kokoro||{},d=k.download||{};
  $('voiceEngineStatus').textContent=k.ready?'Kokoro ready':'Kokoro not ready';
  $('voiceFilesStatus').textContent=d.active?`Downloading ${d.file}: ${d.percent}%`
    :k.ready?`Kokoro model found · ${k.model} · ${k.model_folder}`
    :[d.error,k.reason].filter(Boolean).join(' ');
  const button=$('voiceDownload');
  button.hidden=!(k.missing&&k.missing.length);
  button.disabled=!!d.active;
  button.textContent=d.active?'Downloading…':`Download missing files (about ${k.download_mb} MB)`;
  clearTimeout(voiceTimer);
  if(d.active)voiceTimer=setTimeout(loadVoiceSettings,1000);
}
async function loadVoiceSettings(){
 try{
  const r=await callApi('narrator_voice_settings');if(!r?.ok)return;
  $('voiceChoice').value=r.voice_key||'edge_guy';
  $('kokoroMode').value=r.kokoro_method==='stream'?'streaming':'standard';
  $('kokoroQuality').value=r.kokoro_model||'standard';
  $('kokoroCpuPower').value=r.kokoro_cpu_power||'Quiet (2 CPU threads)';
  showVoiceStatus(r);
 }catch(e){$('voiceEngineStatus').textContent='Voice status unavailable'}
}
async function setVoiceOption(name,value){
 try{const r=await callApi('narrator_set',name,value);if(!r?.ok)throw new Error(r?.error||'Could not save setting.');toast('Voice setting saved.')}
 catch(e){toast(e.message)}
 await loadVoiceSettings();
}
$('voiceDownload').addEventListener('click',async()=>{
 try{const r=await callApi('narrator_download_voices');if(r?.ok)showVoiceStatus(r)}
 catch(e){toast(e.message)}
});
$('voiceChoice').addEventListener('change',()=>setVoiceOption('voice',$('voiceChoice').value));
$('kokoroMode').addEventListener('change',()=>setVoiceOption('engine_mode',$('kokoroMode').value));
$('kokoroQuality').addEventListener('change',()=>setVoiceOption('model_quality',$('kokoroQuality').value));
$('kokoroCpuPower').addEventListener('change',()=>setVoiceOption('cpu_power',$('kokoroCpuPower').value));
$('voicePreview').addEventListener('click',async()=>{
 if(state!=='stopped'){toast('Stop narration before previewing a voice.');return}
 shownWarning='';
 try{const r=await callApi('narrator_preview_voice');if(r?.state)show(r);else if(r?.error)toast(r.error)}
 catch(e){toast(e.message)}
});
window.addEventListener('pywebviewready',loadVoiceSettings);
document.querySelector('.nav[data-page="audio"]').addEventListener('click',()=>{poll();loadVoiceSettings()});
})();
