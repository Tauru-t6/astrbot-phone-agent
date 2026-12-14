// Exercise the shipped inline controller with a small DOM and bridge adapter.
// No browser build pipeline or third-party packages are needed.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { webcrypto } = require('node:crypto');

const html = fs.readFileSync(path.join(__dirname,'../pages/phone-control/index.html'),'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)][0][1];
const defaults = {
  control_backend:'app', app_direct_urls:'http://phone.example:8260',
  allowed_user_ids:'owner', app_aliases_json:'{}', sleep_guard_packages:'video', sleep_guard_exempt_apps:'chat',
};
const status = config => ({success:true,control_backend:'app',config:config || defaults});
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes,no) => { resolve=yes; reject=no; });
  return {promise,resolve,reject};
}
function element(id,tag='') {
  const listeners = new Map();
  const attrs = {};
  const classes = new Set((tag.match(/class="([^"]*)"/)?.[1] || '').split(' '));
  return {
    id, value:tag.match(/value="([^"]*)"/)?.[1] || '', checked:tag.includes('checked'),
    disabled:false, hidden:false, textContent:'', innerHTML:'', dataset:{},
    className:[...classes].join(' '),
    classList:{add:name=>classes.add(name),remove:name=>classes.delete(name),contains:name=>classes.has(name)},
    setAttribute:(key,value)=>{attrs[key]=value;},removeAttribute:key=>{delete attrs[key];},
    addEventListener:(name,callback)=>{
      if(!listeners.has(name)) listeners.set(name,[]);
      listeners.get(name).push(callback);
    },
    dispatch(name) { for(const callback of listeners.get(name) || []) callback({preventDefault(){}}); },
  };
}
async function dashboard() {
  const elements = new Map();
  for(const match of html.matchAll(/<[^>]+\bid="([^"]+)"[^>]*>/g)) elements.set(match[1],element(match[1],match[0]));
  const events = new Map(), timers = new Map(), calls = [];
  let timerId=0;
  const transport = {
    get:async name=>name==='status'?status():{success:true},
    post:async ()=>({success:true}),
  };
  const document = {
    hidden:false,
    getElementById:id=>{assert.ok(elements.has(id),'element exists: '+id);return elements.get(id);},
    querySelectorAll:selector=>selector==='.notice'?[...elements.values()].filter(el=>el.className.includes('notice')):[],
    addEventListener:(event,callback)=>events.set(event,callback),
  };
  const context = vm.createContext({
    document,crypto:webcrypto,Uint8Array,console,
    window:{AstrBotPluginPage:{
      apiGet:(name,params)=>{calls.push({method:'get',name,params});return transport.get(name,params);},
      apiPost:(name,body)=>{calls.push({method:'post',name,body});return transport.post(name,body);},
    }},
    setTimeout:callback=>{const id=++timerId;timers.set(id,callback);return id;},
    clearTimeout:id=>timers.delete(id),
  });
  vm.runInContext(script,context,{filename:'phone-control/index.html'});
  await Promise.all(vm.runInContext('Array.from(pending.values())',context));
  calls.length=0;
  return {context,elements,document,events,timers,calls,transport,
    edit(id,value){elements.get(id).value=value;elements.get(id).dispatch('input');}};
}

test('audit escapes every untrusted column, object key and nested value',async()=>{
  const d=await dashboard();
  d.transport.get=async()=>({success:true,records:[{
    time:'<img src=x onerror=alert(1)>', operation:'<script>alert(2)</script>',
    '<svg onload=alert(3)>':{text:'<iframe src=x>'},
  }]});
  await d.context.loadAudit();
  const rendered=d.elements.get('auditBody').innerHTML;
  assert.doesNotMatch(rendered,/<(?:img|script|svg|iframe)\b/);
  for(const tag of ['img','script','svg','iframe']) assert.ok(rendered.includes('&lt;'+tag));
});

test('care diagnostic reads per-user quotas and distinguishes an absent snapshot',async()=>{
  const d=await dashboard();
  d.context.renderAutonomy({care:{}});
  assert.match(d.elements.get('careRows').innerHTML,/未收到关怀快照/);
  d.context.renderAutonomy({care:{autonomy_enabled:true,mode:'preview',daily_limit:5,users:{
    '<owner>':{sent_today:2,remaining:3,eval_today:7,recent:[{at:2,outcome:'failed',reason:'deliver_failed',detail:'<b>失败</b>'}]},
  }}});
  const rendered=d.elements.get('careRows').innerHTML;
  assert.match(rendered,/2\/5，剩 3/);
  assert.match(rendered,/7 次/);
  assert.match(rendered,/deliver_failed/);
  assert.match(rendered,/&lt;owner&gt;/);
  assert.doesNotMatch(rendered,/<owner>|<b>/);
});

test('background status refresh preserves settings and policy drafts across tabs',async()=>{
  const d=await dashboard();
  d.edit('allowed_user_ids','draft-owner');
  d.edit('sleep_guard_packages','draft-video');
  d.edit('app_shared_token','secret draft');
  await d.context.refresh();
  assert.equal(d.elements.get('allowed_user_ids').value,'draft-owner');
  assert.equal(d.elements.get('sleep_guard_packages').value,'draft-video');
  assert.equal(d.elements.get('app_shared_token').value,'secret draft');
});

test('settings and policy defaults submit only the fields in their own form',async()=>{
  const d=await dashboard();
  d.edit('allowed_user_ids','owner2');
  d.edit('sleep_guard_packages','draft-video');
  d.edit('sleep_guard_exempt_apps','draft-chat');
  await d.context.saveConfig();
  const settings=d.calls.find(call=>call.method==='post').body;
  assert.equal(settings.allowed_user_ids,'owner2');
  assert.equal('sleep_guard_packages' in settings,false);
  assert.equal('sleep_guard_exempt_apps' in settings,false);
  await d.elements.get('policyConfigSaveBtn').onclick();
  const policy=d.calls.filter(call=>call.method==='post')[1].body;
  assert.deepEqual({...policy},{sleep_guard_packages:'draft-video',sleep_guard_exempt_apps:'draft-chat'});
});

test('save deduplicates requests and keeps edits made while awaiting the server',async()=>{
  const d=await dashboard(), response=deferred();
  d.transport.post=()=>response.promise;
  d.edit('allowed_user_ids','first-edit');
  const first=d.context.saveConfig(), second=d.context.saveConfig();
  assert.equal(first,second);
  assert.equal(d.elements.get('saveBtn').disabled,true);
  await Promise.resolve();
  d.edit('allowed_user_ids','second-edit');
  response.resolve({success:true,config:{...defaults,allowed_user_ids:'first-edit'}});
  await first;
  assert.equal(d.calls.filter(call=>call.method==='post').length,1);
  assert.equal(d.elements.get('allowed_user_ids').value,'second-edit');
  assert.equal(d.elements.get('saveBtn').disabled,false);
});

test('late status response cannot revert a just-saved configuration',async()=>{
  const d=await dashboard(), response=deferred();
  d.transport.get=name=>name==='status'?response.promise:Promise.resolve({success:true});
  const read=d.context.refresh();
  await Promise.resolve();
  d.edit('allowed_user_ids','saved-owner');
  d.transport.post=async()=>({success:true,config:{...defaults,allowed_user_ids:'saved-owner'}});
  const save=d.context.saveConfig();
  await Promise.resolve();
  await Promise.resolve();
  response.resolve(status());
  await Promise.all([read,save]);
  assert.equal(d.elements.get('allowed_user_ids').value,'saved-owner');
});

test('transport rejection and unsuccessful API responses produce visible local errors',async()=>{
  const d=await dashboard();
  d.transport.get=async()=>{throw Error('network offline');};
  await d.context.loadReminders();
  assert.equal(d.elements.get('reminderListNotice').textContent,'network offline');
  assert.equal(d.elements.get('remindersBtn').disabled,false);
  d.transport.get=async()=>({success:false,error:'permission denied'});
  await d.context.loadAudit();
  assert.equal(d.elements.get('auditNotice').textContent,'permission denied');
});

test('same read has one in-flight request even with simultaneous manual refreshes',async()=>{
  const d=await dashboard(), response=deferred();
  d.transport.get=()=>response.promise;
  const first=d.context.loadReminders(), second=d.context.loadReminders();
  await Promise.resolve();
  assert.equal(d.calls.length,1);
  response.resolve({success:true,reminders:{}});
  await Promise.all([first,second]);
});

test('hidden tabs stop polling and resume with one timer',async()=>{
  const d=await dashboard();
  assert.equal(d.timers.size,1);
  d.document.hidden=true;
  d.events.get('visibilitychange')();
  assert.equal(d.timers.size,0);
  d.document.hidden=false;
  d.events.get('visibilitychange')();
  d.events.get('visibilitychange')();
  assert.equal(d.timers.size,1);
  d.elements.get('autoRefresh').checked=false;
  d.elements.get('autoRefresh').onchange();
  assert.equal(d.timers.size,0);
});

test('phone reminder retry reuses UUID after a lost response, then clears successful input',async()=>{
  const d=await dashboard();
  d.elements.get('reminder_text').value='喝水';
  d.elements.get('reminder_minutes').value='15';
  d.transport.post=async()=>{throw Error('lost response');};
  await d.context.createReminder();
  assert.equal(d.elements.get('reminder_text').value,'喝水');
  d.transport.post=async()=>({success:true,idempotent:true});
  await d.context.createReminder();
  const requests=d.calls.filter(call=>call.method==='post');
  assert.equal(requests.length,2);
  assert.equal(requests[0].name,'app/reminders');
  assert.equal(requests[0].body.request_id,requests[1].body.request_id);
  assert.match(requests[0].body.request_id,/^[a-f0-9-]{36}$/i);
  assert.equal(d.elements.get('reminder_text').value,'');
  assert.match(d.elements.get('reminderNotice').textContent,/手机提醒已创建/);
});

test('reminder validation rejects fractional and empty minutes without a server write',async()=>{
  const d=await dashboard();
  d.elements.get('reminder_text').value='休息';
  for(const invalid of ['1.5','','0','10081']) {
    d.elements.get('reminder_minutes').value=invalid;
    await d.context.createReminder();
  }
  assert.equal(d.calls.filter(call=>call.method==='post').length,0);
});

test('Health Connect and SQLite summaries render without losing zero or missing values',async()=>{
  const d=await dashboard();
  const latest={date:'2026-11-10',steps:120,sleep_minutes:0,heart_rate_avg:71,active_calories_kcal:150};
  d.context.renderStatus({...status(),health:{source:'health_connect',available:true,fresh:true,latest,sync:{finished_at:1794312000}}});
  const rendered=d.elements.get('healthRows').innerHTML;
  assert.match(rendered,/睡眠（分钟）<\/span><span class="value">0<\/span>/);
  assert.match(rendered,/平均心率<\/span><span class="value">71<\/span>/);
  assert.match(rendered,/活动热量（kcal）<\/span><span class="value">150<\/span>/);
  assert.match(d.elements.get('statusRows').innerHTML,/Health Connect/);
  assert.doesNotMatch(d.elements.get('healthDate').textContent,/1794312000/);
  d.transport.get=async()=>({success:true,health:{days:[latest]}});
  await d.context.loadHealth();
  assert.equal(d.elements.get('healthRows').innerHTML,rendered);
  d.transport.get=async()=>({success:true,health:{days:[{sleep_total_min:420,hr_avg:72}]}});
  await d.context.loadHealth();
  assert.match(d.elements.get('healthRows').innerHTML,/睡眠（分钟）<\/span><span class="value">420<\/span>/);
  assert.match(d.elements.get('healthRows').innerHTML,/平均心率<\/span><span class="value">72<\/span>/);
  assert.match(d.elements.get('healthRows').innerHTML,/血氧均值<\/span><span class="value">--<\/span>/);
});

test('map connection diagnostics read registered tools without requesting location',async()=>{
  const d=await dashboard();
  d.transport.get=async name=>name==='map/status'?{success:true,map:{
    status:'ready',reverse_geocode_available:true,coordinate_convert_available:false,
    sent_to_map:false,tools:[{name:'map_reverse_geocode'},{name:'map_search_places'}],
  }}:{success:true};
  await d.context.loadMapStatus();
  assert.deepEqual(d.calls.map(call=>call.name),['map/status']);
  assert.match(d.elements.get('mapRows').innerHTML,/百度地图逆地理编码已连接/);
  assert.match(d.elements.get('mapRows').innerHTML,/map_reverse_geocode/);
  assert.match(d.elements.get('mapRows').innerHTML,/不可用/);
  assert.match(d.elements.get('mapNotice').textContent,/WGS84\/GCJ02 不能直接用于百度国内逆地理编码/);
});

test('failed initial refresh ends loading placeholders and preserves an existing snapshot',async()=>{
  const d=await dashboard();
  vm.runInContext('hasStatusSnapshot = false',d.context);
  d.transport.get=async()=>{throw Error('offline');};
  await d.context.refresh();
  assert.equal(d.elements.get('healthState').textContent,'待确认');
  assert.match(d.elements.get('healthRows').innerHTML,/暂时无法读取/);
  d.transport.get=async()=>({...status(),health:{available:true,fresh:true,source:'health_connect',latest:{date:'2026-11-10',steps:123}}});
  await d.context.refresh();
  const snapshot=d.elements.get('healthRows').innerHTML;
  d.transport.get=async()=>{throw Error('offline');};
  await d.context.refresh();
  assert.equal(d.elements.get('healthRows').innerHTML,snapshot);
  assert.equal(d.elements.get('headerStatus').textContent,'状态读取失败');
});

test('pairing renders only local QR data and clears short-lived secrets when leaving',async()=>{
  const d=await dashboard();
  d.transport.post=async()=>({success:true,pairing:{expires_at:Date.now()/1000+120,code:'synthetic-one-time-code'},qr_image:'https://outside.example/collect'});
  await d.context.createPairing();
  assert.match(d.elements.get('pairPayload').value,/synthetic-one-time-code/);
  assert.equal(d.elements.get('pairQr').hidden,true);
  d.context.selectView('overview');
  assert.equal(d.elements.get('pairPayload').value,'');
  assert.equal(d.elements.get('pairQr').hidden,true);
});

test('pairing device list escapes attacker-controlled names',async()=>{
  const d=await dashboard();
  d.transport.get=async()=>({success:true,ready:true,devices:[{device_id:'"><img src=x onerror=1>',device_kind:'<script>x</script>',revoked:false}]});
  await d.context.loadPairing();
  const body=d.elements.get('pairDevices').innerHTML;
  assert.doesNotMatch(body,/<(?:img|script)\b/);
  assert.match(body,/&lt;img/);
});

test('a listed device is removed only after the owner confirms',async()=>{
  const rows=[
    {device_id:'phone-old',device_kind:'personal',revoked:true,paired:true,role:'personal',label:'我的手机',online:false},
    {device_id:'legacy-1',device_kind:'personal',paired:false,role:'unassigned',label:'新设备',online:false}];
  const d=await dashboard();
  let listed=rows;
  const buttons=[];
  // The list is rendered before its handlers are attached, so each pass binds
  // the ids that were just rendered.
  d.document.querySelectorAll=selector=>{
    if(selector!=='[data-forget-device]') return [];
    buttons.length=0;
    for(const match of d.elements.get('pairDevices').innerHTML.matchAll(/data-forget-device="([^"]+)"/g)) {
      const button=element('forget'); button.dataset.forgetDevice=match[1]; buttons.push(button);
    }
    return buttons;
  };
  d.transport.get=async name=>({success:true,ready:true,devices:name==='app/pairing'?listed:[]});
  const posts=[];
  d.transport.post=async(name,body)=>{posts.push({name,body});return {success:true};};
  await d.context.loadPairing();
  const body=d.elements.get('pairDevices').innerHTML;
  assert.match(body,/我的手机 · 主力机 · personal · 已撤销/);
  assert.match(body,/新设备 · 未分配 · personal · 旧方式连接/);
  // A phone that registered without pairing has no credential to revoke.
  assert.doesNotMatch(body,/data-revoke-device="legacy-1"/);
  assert.deepEqual(buttons.map(button=>button.dataset.forgetDevice),['phone-old','legacy-1']);
  d.context.window.confirm=()=>false;
  await buttons[0].onclick();
  assert.equal(posts.length,0);
  d.context.window.confirm=()=>true;
  listed=[];
  await buttons[0].onclick();
  assert.equal(posts.length,1);
  assert.equal(posts[0].name,'app/pairing/forget');
  assert.equal(posts[0].body.device_id,'phone-old');
  assert.match(d.elements.get('pairDevices').innerHTML,/还没有登记任何设备/);
});
