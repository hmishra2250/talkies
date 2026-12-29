// Production dashboard acceptance using Node's built-in WebSocket and Chromium CDP.
// Device signals and failed downloads are fixtures. All screenshots use production HTML/CSS/JS.
const fs = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');
const [socket, url, output] = process.argv.slice(2);
const pending = new Map();
let next = 0;
const ws = new WebSocket(socket);
const opened = new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
ws.onmessage = ({data}) => {
  const message = JSON.parse(data), request = pending.get(message.id);
  if (request) { pending.delete(message.id); message.error ? request.reject(new Error(JSON.stringify(message.error))) : request.resolve(message.result); }
};
function call(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const id = ++next;
    pending.set(id, {resolve, reject});
    ws.send(JSON.stringify({id, method, params, ...(sessionId ? {sessionId} : {})}));
  });
}
async function main() {
  await opened;
  const {targetId} = await call('Target.createTarget', {url:'about:blank'});
  const {sessionId} = await call('Target.attachToTarget', {targetId, flatten:true});
  const send = (method, params) => call(method, params, sessionId);
  const evaluate = async expression => {
    const response = await send('Runtime.evaluate', {expression, awaitPromise:true, returnByValue:true});
    if (response.exceptionDetails) throw new Error(JSON.stringify(response.exceptionDetails));
    return response.result.value;
  };
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', {source:"window.acceptanceErrors=[]; addEventListener('error', e=>acceptanceErrors.push(e.message)); addEventListener('unhandledrejection', e=>acceptanceErrors.push(String(e.reason)));"});
  await send('Emulation.setDeviceMetricsOverride', {width:1100,height:1100,deviceScaleFactor:1,mobile:false});
  await send('Page.navigate', {url});
  const end = Date.now()+15000;
  while (!(await evaluate('typeof S !== "undefined" && S.setup && S.speech && Boolean(region("setup"))'))) {
    assert(Date.now() < end, 'setup did not load');
    await new Promise(r => setTimeout(r, 75));
  }
  // Health polls continue between the click, assertions and screenshot. Keep the
  // simulated service in effect for the entire scene, including the retry at 0%.
  await evaluate(`(() => {
    window.acceptanceHealth={...S.service};
    const demoGet=getJson;
    getJson=async (path,options) => {
      const response=await demoGet(path,options);
      return path==='/api/health' && window.sceneService ? {...response,service:window.sceneService} : response;
    };
  })()`);
  const cases = [
    ['fresh','model','missing'], ['model-cached','model','cached'], ['permissions-denied','access','ready'],
    ['model-downloading','model','downloading'], ['model-failed','model','failed'],
    ['model-retried','model','retry'], ['model-ready','model','ready'], ['permissions-revoked','access','ready'], ['microphone','microphone','ready'],
    ['talk-key','key','ready'], ['first-dictation','try','landed'],
    ['choose-example','try','example'], ['check-paste','try','external'], ['paste-help','try','help'],
  ];
  const results=[];
  for (const skin of ['mac','gnome']) for (const [theme, scale] of [['light',1],['light',1.5],['dark',1],['dark',1.5]]) {
    await send('Emulation.setEmulatedMedia', {features:[{name:'prefers-color-scheme',value:theme}]});
    await send('Emulation.setDeviceMetricsOverride', {width:Math.round(1100/scale),height:Math.round(1100/scale),deviceScaleFactor:scale,mobile:false});
    for (const [name,step,model] of cases) {
      await evaluate(`(async()=>{
        root.dataset.skin=${JSON.stringify(skin)};

        S.setupOpen=true;S.page='home';S.step=${JSON.stringify(step)};
        S.setup={...S.setup,state:'started',steps:[],access:[{key:'input_monitoring',state:'allowed'},{key:'accessibility',state:'allowed'},{key:'microphone',state:'allowed'}],talk_key:{on:true,works:true,needs_restart:false}};
        if(${JSON.stringify(skin)}==='gnome') {S.setup.platform='linux';S.setup.access=[{key:'keyboards',state:'allowed'},{key:'paste',state:'allowed'}];}
        S.service={...acceptanceHealth,model_ready:true,model:'parakeet-tdt-0.6b-v3',model_needed:null,model_upgrade:null,model_download:null};
        S.modelAsked=false;S.modelRefused='';S.speechPending=null;
        S.liveSetup={ok:true,key_down:false,key_presses:0,recording:'',busy:false,latest:0,meter:{state:'listening',level:0.4,heard:true}};
        S.trial={...NO_TRIAL};
        S.speech={...S.speech,cached_models:[]};
        if(${JSON.stringify(model)}==='cached') {
          S.speech.model='auto';
          S.speech.cached_models=[{label:'Whisper small',value:'whisper:small',bytes:480000000}];
        }
        if(['missing','cached'].includes(${JSON.stringify(model)})) {S.service.model_ready=false;S.service.model_needed='parakeet-tdt-0.6b-v3';}
        if(${JSON.stringify(model)}==='downloading') {S.service.model_ready=false;S.service.model_download={state:'downloading',model:'parakeet-tdt-0.6b-v3',percent:42,done:420000000,total:1000000000};}
        if(['failed','retry'].includes(${JSON.stringify(model)})) {S.service.model_ready=false;S.service.model_download={state:'failed',model:'parakeet-tdt-0.6b-v3',error:'Connection interrupted',total:1000000000};}
        if(['permissions-denied','permissions-revoked'].includes(${JSON.stringify(name)})) {S.setup.access.forEach(a=>a.state='needed');if(${JSON.stringify(name)}==='permissions-revoked')S.setup.steps=['microphone','key'];}
        if(${JSON.stringify(model)}==='landed') {S.setup.steps=['microphone','key'];S.trial={...NO_TRIAL,phase:'landed',text:'Let’s meet on Wednesday at four.',item:{id:1,text:'Let’s meet on Wednesday at four.',status:'done',raw_text:'Um, let’s meet on Tuesday, no, Wednesday at four.'}};}
        if(['example','external','help'].includes(${JSON.stringify(model)})) S.speech.language='en';
        if(['external','help'].includes(${JSON.stringify(model)})) {
          S.setup.steps=['microphone','key','try'];
          S.trial.elsewhere={id:42,mode:'dictation',status:'pasted',text:'Please review the draft.',app_name:'Mail'};
        }
        window.sceneService={...S.service};
        drawSetup();updateSetup();renderStatus();
        if(${JSON.stringify(model)}==='example') {
          const sample=document.querySelector('[data-action="setup-example"][data-line="3"]');
          await onClick({target:sample});
          const box=document.querySelector('[data-input="setup-try"]');
          if(document.activeElement!==box||!box.placeholder.includes('review this function'))throw Error('Choose a sample and return focus to the practice field');
        }
        if(${JSON.stringify(model)}==='help') await onClick({target:document.querySelector('[data-action="setup-external-no"]')});
        if(${JSON.stringify(model)}==='retry') {
          const realSend=sendJson;
          let asked=0;
          sendJson=async(p,m,b)=>{
            if(p!=='/api/model/download')return realSend(p,m,b);
            asked++;
            window.sceneService={...S.service,model_ready:false,model_download:{state:'downloading',model:'parakeet-tdt-0.6b-v3',percent:0,done:0,total:1000000000}};
            return {ok:true,...window.sceneService};
          };
          try{await onClick({target:document.querySelector('[data-action="model-download"]')});}finally{sendJson=realSend;}
          if(asked!==1)throw Error('Retry must request one download');
          if(S.service.model_download?.state!=='downloading')throw Error('Retry did not enter download state');updateSetup();
        }
        if(${JSON.stringify(model)}==='landed'){const f=document.querySelector('[data-input="setup-try"]');f.value=S.trial.text;f.dispatchEvent(new Event('input',{bubbles:true}));}
      })()`);
      const checks=await evaluate(`(()=>{
        for(const animation of document.getAnimations())if(Number.isFinite(animation.effect?.getComputedTiming().endTime))animation.finish();
        const pane=document.querySelector('#setup-pane');
        const action=pane?.querySelector('[data-region="step-on"] button');
        const visible=!!pane&&pane.getBoundingClientRect().height>80;
        let focusable=!!action&&!action.disabled&&action.tabIndex>=0;
        if(action){action.focus();action.scrollIntoView({block:'nearest'});focusable=focusable&&document.activeElement===action;}
        const rect=action?.getBoundingClientRect();
        return {visible,focusable,footer:nodes.sideFoot.innerText,actionVisible:!!rect&&rect.left>=0&&rect.right<=innerWidth&&rect.top>=0&&rect.bottom<=innerHeight,bodyWidth:document.documentElement.scrollWidth,windowWidth:innerWidth,title:pane?.querySelector('h3')?.textContent,text:pane?.innerText,trial:document.querySelector('[data-input="setup-try"]')?.value,errors:acceptanceErrors};
      })()`);
      assert(checks.visible && checks.focusable && checks.actionVisible, JSON.stringify({name,skin,theme,checks}));
      assert.equal(checks.bodyWidth,checks.windowWidth,'horizontal page overflow');
      assert.deepEqual(checks.errors,[]);
      if(model==='cached') {
        assert(!checks.footer.includes('Download the speech model'));
        assert(checks.text.includes('Use this model') && !checks.text.includes('After a one-time download'));
      }
      if(model==='ready'||model==='landed') assert(!checks.footer.includes('Downloading the speech model'));
      if(model==='failed') assert(checks.text.includes('Try again')&&checks.text.includes('Connection interrupted'));
      if(model==='downloading') assert(checks.text.includes('42%'));
      if(model==='retry') assert(checks.text.includes('0%')&&!checks.text.includes('is ready for dictation'));
      if(model==='external'||model==='help') {
        assert(checks.text.includes('Did your words appear in Mail?'));
        assert(!checks.text.includes('You confirmed'));
        if(model==='help') assert(checks.text.includes('Review permissions'));
      }
      if(model==='landed') assert.equal(checks.trial,'Let’s meet on Wednesday at four.');
      const filename=[skin,theme,scale,name].join('-')+'.png';
      const shot=await send('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});
      await fs.writeFile(path.join(output,filename),Buffer.from(shot.data,'base64'));
      results.push({scene:name,skin,theme,textScale:scale,screenshot:filename,...checks});
    }
  }
  await fs.writeFile(path.join(output,'summary.json'),JSON.stringify({scope:'Production dashboard with controlled device, model and text-delivery fixtures. OS permissions, audio recognition and native paste require packaged-app acceptance.',passed:results.length,results},null,2));
  console.log(results.length+' onboarding screenshots checked');
}
main().then(()=>ws.close(),error=>{console.error(error);ws.close();process.exitCode=1;});
