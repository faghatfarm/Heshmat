(()=>{
let state='stopped',timer=null,busy=false;
const play=$('narratorPlay'),stopBtn=$('narratorStop');
const labels={stopped:'Ready',buffering:'Preparing audio…',playing:'Playing',paused:'Paused'};
function show(r){
  state=r.state||'stopped';
  const active=state!=='stopped',running=active&&state!=='paused';
  play.textContent=running?'Ⅱ':'▶';
  play.title=running?'Pause':state==='paused'?'Resume':'Play from the current page';
  play.setAttribute('aria-label',play.title);
  stopBtn.disabled=!active;
  $('narratorState').textContent=labels[state];
  $('narratorInfo').textContent=active?(r.note||`Page ${r.page+1} of ${r.page_count}`):'Play starts from the page open in Reading.';
  $('narratorProgress').style.width=active?((r.page+1)/r.page_count*100)+'%':'0%';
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
document.querySelector('.nav[data-page="audio"]').addEventListener('click',poll);
})();
