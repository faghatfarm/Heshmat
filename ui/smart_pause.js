/* Heshmat — Smart Pause controls (Voice & playback page + quick toggle in the reading transport).
   Every value is saved through the Python API and read by the Narrator for the next page it prepares. */
(()=>{
const FIELDS=[
  {key:'paragraph_pause_seconds',input:'spParagraph',out:'spParagraphValue',kind:'sec'},
  {key:'heading_pause_seconds',input:'spHeading',out:'spHeadingValue',kind:'sec'},
  {key:'unmarked_pause_seconds',input:'spList',out:'spListValue',kind:'sec'},
  {key:'long_pause_seconds',input:'spLong',out:'spLongValue',kind:'sec'},
  {key:'long_paragraph_chars',input:'spChars',out:'spCharsValue',kind:'chars'}
];
let settings=null,saving=Promise.resolve();
const fmt=(kind,v)=>kind==='chars'?`${Math.round(v)} characters`:`${Number(v).toFixed(1)} s`;

function paint(){
  if(!settings)return;
  const on=!!settings.smart_pauses_enabled;
  for(const f of FIELDS){
    const input=$(f.input);
    if(document.activeElement!==input)input.value=settings[f.key];
    $(f.out).textContent=fmt(f.kind,settings[f.key]);
    input.disabled=!on;
  }
  $('smartPauseFields').classList.toggle('is-disabled',!on);
  const sw=$('smartPauseSwitch');
  sw.classList.toggle('is-on',on);sw.setAttribute('aria-checked',String(on));
  sw.title=on?'Smart Pause on':'Smart Pause off';
  const quick=$('smartPauseQuick');
  quick.classList.toggle('is-on',on);quick.setAttribute('aria-pressed',String(on));
  quick.title=on?'Smart Pause: on (click to turn off)':'Smart Pause: off (click to turn on)';
  $('spReset').disabled=false;
}

async function load(){
  try{
    const r=await callApi('smart_pause_get');
    if(r&&r.ok){settings=r.settings;paint()}
  }catch(e){}
}

// Saves are queued so quick slider moves can never be applied out of order.
function save(key,value){
  saving=saving.then(async()=>{
    try{
      const r=await callApi('smart_pause_set',key,value);
      if(!r.ok)throw new Error(r.error||'Could not save the Smart Pause setting.');
      settings=r.settings;paint();
    }catch(e){toast(e.message);await load()}
  });
  return saving;
}

for(const f of FIELDS){
  const input=$(f.input);
  input.addEventListener('input',()=>{$(f.out).textContent=fmt(f.kind,Number(input.value))});
  input.addEventListener('change',()=>save(f.key,Number(input.value)));
}
function toggle(){
  if(!settings)return;
  const next=!settings.smart_pauses_enabled;
  settings={...settings,smart_pauses_enabled:next};paint();
  save('smart_pauses_enabled',next);
}
$('smartPauseSwitch').addEventListener('click',toggle);
$('smartPauseQuick').addEventListener('click',toggle);
$('spReset').addEventListener('click',async()=>{
  try{
    const r=await callApi('smart_pause_reset');
    if(!r.ok)throw new Error(r.error||'Could not reset Smart Pause.');
    settings=r.settings;paint();toast('Smart Pause settings reset to defaults.');
  }catch(e){toast(e.message)}
});
document.querySelector('.nav[data-page="audio"]').addEventListener('click',load);
window.addEventListener('pywebviewready',load);
if(apiReady())load();
})();
