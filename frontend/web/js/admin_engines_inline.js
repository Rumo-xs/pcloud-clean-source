/* admin_engines_inline.js - 从 admin_engines.html 抽取的内联 JS */
/* 抽取时间: 2026-08-04 */
/* 原内联 JS 行数: 482 行 */
/* 注意：保留全局作用域，因 HTML 中 onclick 等内联事件需访问全局函数 */

var enginesData=[],translateData={},logs=[];
function log(msg){logs.push(msg);var l=document.getElementById('log-panel');if(l)l.innerHTML=logs.slice(-30).map(function(m){return'<div class="log-line">'+m+'</div>'}).join('');}
function refreshAll(){loadEngines();loadTranslateModels();}
function switchTab(tab){
 document.querySelectorAll('.tab-btn').forEach(function(b){b.classList.toggle('active',b.textContent.indexOf(tab==='asr'?'语音':'翻译')>-1)});
 document.getElementById('asr-panel').classList.toggle('hidden',tab!=='asr');
 document.getElementById('translate-panel').classList.toggle('hidden',tab!=='translate');
}
function loadEngines(){
 fetch('/api/admin/engine')
 .then(function(r){
  if (!r.ok) {
    return r.json().then(function(err) { throw new Error(err.error || 'HTTP ' + r.status); });
  }
  return r.json();
 })
 .then(function(d){
  enginesData=d.engines||[];
  var hw=d.hardware||{};
  document.getElementById('st-gpu').textContent=hw.gpu_name||'无GPU';
  document.getElementById('st-device').innerHTML=hw.gpu_type!=='none'?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> GPU':'<img src="/icons/ic_info.svg" alt="" class="icon-sm"> CPU';
  document.getElementById('st-engines').textContent=(d.installed||[]).join(', ')||'无';
  renderASRPanel();
 })
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 加载引擎列表失败: '+escHtml(e.message))});
}
function renderASRPanel(){
 var panel=document.getElementById('asr-panel');
 var html='<div class="sub-tab-bar">';
 html+='<button class="sub-tab-btn active" onclick="switchASRTab(\'local\')"><img src="/icons/ic_package.svg" alt="" class="icon-sm"> 本地引擎</button>';
 html+='<button class="sub-tab-btn" onclick="switchASRTab(\'cloud\')"><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> 云端 ASR</button>';
 html+='</div>';
 html+='<div id="asr-local-panel">';
 if(enginesData.length===0){
  html+='<div class="engine-card"><div class="engine-card-header"><span class="engine-card-desc" style="padding:20px;text-align:center;color:var(--text3);display:block;">暂无可用的引擎信息。<br>如果持续显示此状态，请查看日志了解详细错误。</span></div></div>';
 }
 for(var i=0;i<enginesData.length;i++){
  var e=enginesData[i];
  var modelsObj={};
  if(Array.isArray(e.models)){
   e.models.forEach(function(m){modelsObj[m.name]=m;});
  }else if(e.models){
   modelsObj=e.models;
  }
  var models=Object.keys(modelsObj).sort();
  html+='<div class="engine-card">';
  html+='<div class="engine-card-header">';
  html+='<div><span class="engine-card-name">'+escHtml(e.display)+'</span>';
  html+=' <span class="engine-card-pkg">['+escHtml(e.id)+']</span></div>';
  if(e.installed){
   html+='<span class="engine-badge installed"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> 已安装</span>';
  }else{
   html+='<span class="engine-badge not-installed"><img src="/icons/ic_check2.svg" alt="" class="icon-sm"> 未安装</span>';
  }
  html+='</div>';
  html+='<div class="engine-card-desc">'+escHtml(e.desc)+'</div>';

  if(models.length>0){
   html+='<div class="model-grid">';
   for(var j=0;j<models.length;j++){
    var m=models[j];
    var info=modelsObj[m]||{};
    var dl=modelsObj[m].downloaded;
    html+='<div class="model-chip'+(dl?' downloaded':'')+'">';
    html+='<span class="chip-name">'+escHtml(m)+'</span>';
    html+='<span class="chip-info">'+escHtml(info.size||'?')+'</span>';
    html+='<span class="chip-status '+(dl?'has':'no')+'">'+(dl?'<img src="/icons/ic_check.svg" alt="" class="icon-sm">':'<img src="/icons/ic_check2.svg" alt="" class="icon-sm">')+'</span>';
    html+='</div>';
   }
   html+='</div>';
  }

  html+='<div class="model-actions">';
  if(!e.installed){
   html+='<button class="btn-engine primary" onclick="installEngine(\''+escAttr(e.id)+'\')"><img src="/icons/ic_package.svg" alt="" class="icon-sm"> 安装引擎</button>';
  }else{
   html+='<button class="btn-engine danger" onclick="uninstallEngine(\''+escAttr(e.id)+'\')"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 卸载引擎</button>';
   if(models.length>0){
    for(var k=0;k<models.length;k++){
     var mk=models[k];
     if(modelsObj[mk].downloaded){
      html+='<button class="btn-engine danger" onclick="deleteModel(\''+escAttr(e.id)+'\',\''+escAttr(mk)+'\')"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除 '+escHtml(mk)+'</button>';
     }else{
      html+='<button class="btn-engine" onclick="downloadModel(\''+escAttr(e.id)+'\',\''+escAttr(mk)+'\')"><img src="/icons/ic_download.svg" alt="" class="icon-sm"> 下载 '+escHtml(mk)+'</button>';
     }
    }
   }
  }
  html+='<button class="btn-engine" onclick="reinstallEngine(\''+escAttr(e.id)+'\')" title="强制重装"><img src="/icons/ic_refresh.svg" alt="" class="icon-sm"> 重装</button>';
  html+='</div>';
  html+='</div>';
 }
 html+='</div>';
 html+='<div id="asr-cloud-panel" class="hidden"></div>';
 panel.innerHTML=html||'<div class="empty-state"><div class="empty-state-text">无可用的引擎信息</div></div>';
 loadAsrCloudConfig();
}

function switchASRTab(tab){
 document.querySelectorAll('#asr-panel .sub-tab-btn').forEach(function(b){
  b.classList.toggle('active',(tab==='local'&&b.textContent.indexOf('本地')>-1)||(tab==='cloud'&&b.textContent.indexOf('云端')>-1));
 });
 document.getElementById('asr-local-panel').classList.toggle('hidden',tab!=='local');
 document.getElementById('asr-cloud-panel').classList.toggle('hidden',tab!=='cloud');
}

var asrProviders=[],asrConfig={asr_mode:'local',enabled:false,provider:'qwen_asr',configs:{}};
function loadAsrCloudConfig(){
 fetch('/api/admin/asr/cloud/providers').then(function(r){return r.json()}).then(function(d){
  if(d.success){asrProviders=d.providers||[];}
 }).catch(function(e){log('加载ASR服务商列表失败: '+e.message)});
 fetch('/api/admin/asr/cloud/config').then(function(r){return r.json()}).then(function(d){
  if(d.success){
   asrConfig.asr_mode=d.asr_mode||'local';
   asrConfig.enabled=d.enabled;
   asrConfig.provider=d.provider;
   asrConfig.configs=d.configs||{};
   renderAsrCloudPanel();
  }
 }).catch(function(e){log('加载ASR配置失败: '+e.message)});
}
function renderAsrCloudPanel(){
 var panel=document.getElementById('asr-cloud-panel');
 if(!panel)return;
 var html='<div class="api-toggle-row">';
 html+='<div><div class="api-toggle-label">启用云端 ASR 识别</div><div class="api-toggle-desc">开启后语音识别优先使用云端 API，失败自动降级到本地引擎</div></div>';
 html+='<div class="switch'+(asrConfig.enabled?' active':'')+'" onclick="toggleAsrEnabled()"></div>';
 html+='</div>';
 html+='<label style="font-size:11px;color:var(--text3);margin-bottom:4px;display:block">选择云端 ASR 服务商</label>';
 html+='<select class="api-provider-select" id="asr-provider-select" onchange="onAsrProviderChange()">';
 for(var i=0;i<asrProviders.length;i++){
  var p=asrProviders[i];
  var sel=asrConfig.provider===p.key?' selected':'';
  html+='<option value="'+escAttr(p.key)+'"'+sel+'>'+escHtml(p.name)+' - '+escHtml(p.desc)+'</option>';
 }
 html+='</select>';
 var curProvider=asrProviders.find(function(p){return p.key===asrConfig.provider});
 if(curProvider){
  html+='<div style="font-size:11px;color:var(--text3);margin-bottom:8px">免费额度: '+escHtml(curProvider.free_quota||'-')+'</div>';
 }
 var curConfigs=asrConfig.configs[asrConfig.provider]||[];
 html+='<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">';
 html+='<span style="font-size:12px;font-weight:600">ASR 配置 ('+curConfigs.length+' 组)</span>';
 html+='<button class="btn-api-add" onclick="addAsrConfig()">+ 添加配置</button>';
 html+='</div>';
 html+='<div class="api-key-list" id="asr-key-list">';
 for(var j=0;j<curConfigs.length;j++){
  var cfg=curConfigs[j];
  html+=renderAsrConfigItem(j,cfg,curProvider);
 }
 if(curConfigs.length===0){
  html+='<div style="text-align:center;padding:20px;color:var(--text3);font-size:12px">暂无配置，点击上方"添加配置"开始</div>';
 }
 html+='</div>';
 html+='<div style="display:flex;gap:8px;margin-top:12px">';
 html+='<button class="btn-api-test" onclick="saveAsrConfig()" style="flex:1"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> 保存配置</button>';
 html+='<button class="btn-api-test" onclick="testAsrConnection()"><img src="/icons/ic_link.svg" alt="" class="icon-sm"> 测试连接</button>';
 html+='</div>';
 panel.innerHTML=html;
}
function renderAsrConfigItem(idx,cfg,providerInfo){
 var html='<div class="api-key-item" data-idx="'+idx+'">';
 html+='<div class="aki-header">';
 html+='<span class="aki-name">配置 #'+(idx+1)+'</span>';
 html+='<div class="aki-actions">';
 html+='<button class="btn-api-test" onclick="testSingleAsrConfig('+idx+')">测试</button>';
 html+='<button class="btn-api-del" onclick="deleteAsrConfig('+idx+')">删除</button>';
 html+='</div></div>';
 if(providerInfo){
  for(var i=0;i<providerInfo.auth_fields.length;i++){
   var f=providerInfo.auth_fields[i];
   var val=cfg[f.key]||f.default||'';
   var ph=f.placeholder||'';
   html+='<label>'+escHtml(f.label)+(f.required?' *':'')+'</label>';
   html+='<input type="'+(f.type||'text')+'" placeholder="'+escAttr(ph)+'" value="'+escAttr(val)+'" data-field="'+escAttr(f.key)+'" oninput="onAsrFieldChange('+idx+',\''+escAttr(f.key)+'\',this.value)">';
  }
 }
 html+='</div>';
 return html;
}
function onAsrProviderChange(){
 asrConfig.provider=document.getElementById('asr-provider-select').value;
 renderAsrCloudPanel();
}
function toggleAsrEnabled(){
 asrConfig.enabled=!asrConfig.enabled;
 asrConfig.asr_mode=asrConfig.enabled?'cloud':'local';
 renderAsrCloudPanel();
 saveAsrConfig(true);
}
function addAsrConfig(){
 if(!asrConfig.configs[asrConfig.provider]){asrConfig.configs[asrConfig.provider]=[];}
 asrConfig.configs[asrConfig.provider].push({});
 renderAsrCloudPanel();
}
function deleteAsrConfig(idx){
 if(!confirm('确定删除此 ASR 配置？'))return;
 asrConfig.configs[asrConfig.provider].splice(idx,1);
 renderAsrCloudPanel();
}
function onAsrFieldChange(idx,field,value){
 if(!asrConfig.configs[asrConfig.provider]){asrConfig.configs[asrConfig.provider]=[];}
 if(!asrConfig.configs[asrConfig.provider][idx]){asrConfig.configs[asrConfig.provider][idx]={};}
 asrConfig.configs[asrConfig.provider][idx][field]=value;
}
function saveAsrConfig(silent){
 fetch('/api/admin/asr/cloud/config',{
  method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({asr_mode:asrConfig.asr_mode,enabled:asrConfig.enabled,provider:asrConfig.provider,configs:asrConfig.configs})
 }).then(function(r){return r.json()}).then(function(d){
  if(!silent) log(d.success?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> ASR配置已保存':'<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 保存失败: '+escHtml(d.error));
 }).catch(function(e){if(!silent)log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 保存失败: '+escHtml(e.message))});
}
function testAsrConnection(){
 var configs=asrConfig.configs[asrConfig.provider]||[];
 if(configs.length===0){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 请先添加 ASR 配置');return;}
 var cfg=configs[0];
 log('<img src="/icons/ic_link.svg" alt="" class="icon-sm"> 正在测试 ASR '+escHtml(asrConfig.provider)+' 连接...');
 fetch('/api/admin/asr/cloud/test',{
  method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({provider:asrConfig.provider,config:cfg})
 }).then(function(r){return r.json()}).then(function(d){
  log(d.success?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> '+escHtml(d.message):'<img src="/icons/ic_error.svg" alt="" class="icon-sm"> '+escHtml(d.message));
 }).catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 测试失败: '+escHtml(e.message))});
}
function testSingleAsrConfig(idx){
 var configs=asrConfig.configs[asrConfig.provider]||[];
 if(!configs[idx]){return;}
 var cfg=configs[idx];
 log('<img src="/icons/ic_link.svg" alt="" class="icon-sm"> 测试 ASR 配置 #'+(idx+1)+'...');
 fetch('/api/admin/asr/cloud/test',{
  method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({provider:asrConfig.provider,config:cfg})
 }).then(function(r){return r.json()}).then(function(d){
  log(d.success?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> 配置#'+(idx+1)+': '+escHtml(d.message):'<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 配置#'+(idx+1)+': '+escHtml(d.message));
 }).catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 测试失败: '+escHtml(e.message))});
}

function installEngine(engine){
 log('<img src="/icons/ic_package.svg" alt="" class="icon-sm"> 开始安装 '+escHtml(engine)+'...');
 fetch('/api/admin/engine/install',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({engine:engine})})
 .then(function(r){return r.json()})
 .then(function(d){log('<img src="/icons/ic_success.svg" alt="" class="icon-sm"> '+escHtml(d.message));setTimeout(refreshAll,3000)})
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 安装失败: '+escHtml(e.message))});
}
function uninstallEngine(engine){
 if(!confirm('确定要卸载 '+engine+' 引擎吗？已下载的模型文件不会被删除。'))return;
 log('<img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 开始卸载 '+escHtml(engine)+'...');
 fetch('/api/admin/engine/uninstall',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({engine:engine})})
 .then(function(r){return r.json()})
 .then(function(d){log('<img src="/icons/ic_success.svg" alt="" class="icon-sm"> '+escHtml(d.message));setTimeout(refreshAll,3000)})
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 卸载失败: '+escHtml(e.message))});
}
function reinstallEngine(engine){
 if(!confirm('确定要重装 '+engine+' 引擎吗？将先卸载再安装。'))return;
 log('<img src="/icons/ic_refresh.svg" alt="" class="icon-sm"> 重装 '+escHtml(engine)+'...');
 fetch('/api/admin/engine/uninstall',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({engine:engine})})
 .then(function(){log('<img src="/icons/ic_package.svg" alt="" class="icon-sm"> 重新安装 '+escHtml(engine)+'...');return fetch('/api/admin/engine/install',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({engine:engine})})})
 .then(function(r){return r.json()})
 .then(function(d){log('<img src="/icons/ic_success.svg" alt="" class="icon-sm"> '+escHtml(d.message));setTimeout(refreshAll,5000)})
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 重装失败: '+escHtml(e.message))});
}
function downloadModel(engine,model){
 log('<img src="/icons/ic_download.svg" alt="" class="icon-sm"> 下载 '+escHtml(engine)+'/'+escHtml(model)+'...');
 fetch('/api/admin/engine/model/download',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({engine:engine,model:model})})
 .then(function(r){return r.json()})
 .then(function(d){log('<img src="/icons/ic_success.svg" alt="" class="icon-sm"> '+escHtml(d.message));setTimeout(refreshAll,5000)})
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 下载失败: '+escHtml(e.message))});
}
function deleteModel(engine,model){
 if(!confirm('确定要删除 '+engine+'/'+model+' 模型文件吗？可随时重新下载。'))return;
 log('<img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除 '+escHtml(engine)+'/'+escHtml(model)+'...');
 fetch('/api/admin/engine/model/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({engine:engine,model:model})})
 .then(function(r){return r.json()})
 .then(function(d){log(d.success?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> 已删除':'<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 删除失败');setTimeout(refreshAll,1000)})
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 操作失败: '+escHtml(e.message))});
}

function loadTranslateModels(){
 fetch('/api/admin/translate/models')
 .then(function(r){
  if (!r.ok) {
    return r.json().then(function(err) { throw new Error(err.error || 'HTTP ' + r.status); });
  }
  return r.json();
 })
 .then(function(d){
  translateData=d.models||{};
  renderTranslatePanel(d.device||'cpu');
 })
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 加载翻译模型失败: '+escHtml(e.message)); renderTranslatePanel('无法加载')});
}
function renderTranslatePanel(device){
 var panel=document.getElementById('translate-panel');
 var models=[
  {key:'opus-mt-en-zh',name:'OPUS-MT 英→中',desc:'Helsinki-NLP/opus-mt-en-zh\n英译中专有模型，精度最高，~300MB',size:'~300MB'},
  {key:'nllb200',name:'NLLB-200 600M',desc:'facebook/nllb-200-distilled-600M\n200种语言互译，日/韩/越/俄→中推荐，~1.2GB',size:'~1.2GB'},
  {key:'m2m100',name:'M2M100 418M',desc:'facebook/m2m100_418M\n100种语言互译，速度较慢但可靠，~2.4GB',size:'~2.4GB'},
 ];
 var html='<div class="sub-tab-bar">';
 html+='<button class="sub-tab-btn active" onclick="switchTranslateTab(\'local\')"><img src="/icons/ic_package.svg" alt="" class="icon-sm"> 本地模型</button>';
 html+='<button class="sub-tab-btn" onclick="switchTranslateTab(\'api\')"><img src="/icons/ic_globe.svg" alt="" class="icon-sm"> API 翻译</button>';
 html+='</div>';
 html+='<div id="translate-local-panel">';
 html+='<div class="status-item" style="margin-bottom:12px"><div class="s-label">设备</div><div class="s-value">'+(device==='cuda'?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> GPU':'<img src="/icons/ic_info.svg" alt="" class="icon-sm"> CPU')+'</div></div>';
 for(var i=0;i<models.length;i++){
  var m=models[i];
  var has=!!translateData[m.key];
  html+='<div class="engine-card">';
  html+='<div class="engine-card-header"><div><span class="engine-card-name">'+escHtml(m.name)+'</span> <span class="engine-card-pkg">'+escHtml(m.size)+'</span></div>';
  html+=has?'<span class="engine-badge installed"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> 已下载</span>':'<span class="engine-badge not-installed"><img src="/icons/ic_check2.svg" alt="" class="icon-sm"> 未下载</span>';
  html+='</div>';
  html+='<div class="engine-card-desc">'+escHtml(m.desc)+'</div>';
  html+='<div class="model-actions">';
  if(has){
   html+='<button class="btn-engine danger" onclick="deleteTransModel(\''+escAttr(m.key)+'\')"><img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除</button>';
  }else{
   html+='<button class="btn-engine primary" onclick="downloadTransModel(\''+escAttr(m.key)+'\')"><img src="/icons/ic_download.svg" alt="" class="icon-sm"> 下载</button>';
  }
  html+='</div></div>';
 }
 html+='</div>';
 html+='<div id="translate-api-panel" class="hidden"></div>';
 panel.innerHTML=html;
 loadApiConfig();
}
function switchTranslateTab(tab){
 document.querySelectorAll('#translate-panel .sub-tab-btn').forEach(function(b){
  b.classList.toggle('active',(tab==='local'&&b.textContent.indexOf('本地')>-1)||(tab==='api'&&b.textContent.indexOf('API')>-1));
 });
 document.getElementById('translate-local-panel').classList.toggle('hidden',tab!=='local');
 document.getElementById('translate-api-panel').classList.toggle('hidden',tab!=='api');
}

var apiProviders=[],apiConfig={enabled:false,provider:'baidu',configs:{}},apiCurrentEditIdx=-1;
function loadApiConfig(){
 fetch('/api/admin/translate/api/providers').then(function(r){return r.json()}).then(function(d){
  if(d.success){apiProviders=d.providers||[];}
 }).catch(function(e){log('加载API服务商列表失败: '+e.message)});
 fetch('/api/admin/translate/api/config').then(function(r){return r.json()}).then(function(d){
  if(d.success){
   apiConfig.enabled=d.enabled;
   apiConfig.provider=d.provider;
   apiConfig.configs=d.configs||{};
   renderApiPanel();
  }
 }).catch(function(e){log('加载API配置失败: '+e.message)});
}
function renderApiPanel(){
 var panel=document.getElementById('translate-api-panel');
 var html='<div class="api-toggle-row">';
 html+='<div><div class="api-toggle-label">启用 API 翻译</div><div class="api-toggle-desc">开启后字幕翻译优先使用 API，失败自动降级到本地模型</div></div>';
 html+='<div class="switch'+(apiConfig.enabled?' active':'')+'" onclick="toggleApiEnabled()"></div>';
 html+='</div>';
 html+='<label style="font-size:11px;color:var(--text3);margin-bottom:4px;display:block">选择翻译服务商</label>';
 html+='<select class="api-provider-select" id="api-provider-select" onchange="onProviderChange()">';
 for(var i=0;i<apiProviders.length;i++){
  var p=apiProviders[i];
  var sel=apiConfig.provider===p.key?' selected':'';
  html+='<option value="'+escAttr(p.key)+'"'+sel+'>'+escHtml(p.name)+' - '+escHtml(p.desc)+'</option>';
 }
 html+='</select>';

 var curProvider=apiProviders.find(function(p){return p.key===apiConfig.provider});
 if(curProvider){
  html+='<div style="font-size:11px;color:var(--text3);margin-bottom:8px">免费额度: '+escHtml(curProvider.free_quota||'-')+'</div>';
 }

 var curConfigs=apiConfig.configs[apiConfig.provider]||[];
 html+='<div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">';
 html+='<span style="font-size:12px;font-weight:600">API 配置 ('+curConfigs.length+' 组)</span>';
 html+='<button class="btn-api-add" onclick="addApiConfig()">+ 添加配置</button>';
 html+='</div>';
 html+='<div class="api-key-list" id="api-key-list">';
 for(var j=0;j<curConfigs.length;j++){
  var cfg=curConfigs[j];
  html+=renderApiConfigItem(j,cfg,curProvider);
 }
 if(curConfigs.length===0){
  html+='<div style="text-align:center;padding:20px;color:var(--text3);font-size:12px">暂无配置，点击上方"添加配置"开始</div>';
 }
 html+='</div>';
 html+='<div style="display:flex;gap:8px;margin-top:12px">';
 html+='<button class="btn-api-test" onclick="saveApiConfig()" style="flex:1"><img src="/icons/ic_check.svg" alt="" class="icon-sm"> 保存配置</button>';
 html+='<button class="btn-api-test" onclick="testApiConnection()"><img src="/icons/ic_link.svg" alt="" class="icon-sm"> 测试连接</button>';
 html+='</div>';
 panel.innerHTML=html;
}
function renderApiConfigItem(idx,cfg,providerInfo){
 var html='<div class="api-key-item" data-idx="'+idx+'">';
 html+='<div class="aki-header">';
 html+='<span class="aki-name">配置 #'+(idx+1)+'</span>';
 html+='<div class="aki-actions">';
 html+='<button class="btn-api-test" onclick="testSingleConfig('+idx+')">测试</button>';
 html+='<button class="btn-api-del" onclick="deleteApiConfig('+idx+')">删除</button>';
 html+='</div></div>';
 if(providerInfo){
  for(var i=0;i<providerInfo.auth_fields.length;i++){
   var f=providerInfo.auth_fields[i];
   var val=cfg[f.key]||f.default||'';
   var ph=f.placeholder||'';
   html+='<label>'+escHtml(f.label)+(f.required?' *':'')+'</label>';
   html+='<input type="'+(f.type||'text')+'" placeholder="'+escAttr(ph)+'" value="'+escAttr(val)+'" data-field="'+escAttr(f.key)+'" oninput="onApiFieldChange('+idx+',\''+escAttr(f.key)+'\',this.value)">';
  }
 }
 html+='</div>';
 return html;
}
function onProviderChange(){
 apiConfig.provider=document.getElementById('api-provider-select').value;
 renderApiPanel();
}
function toggleApiEnabled(){
 apiConfig.enabled=!apiConfig.enabled;
 renderApiPanel();
 saveApiConfig(true);
}
function addApiConfig(){
 if(!apiConfig.configs[apiConfig.provider]){apiConfig.configs[apiConfig.provider]=[];}
 apiConfig.configs[apiConfig.provider].push({});
 renderApiPanel();
}
function deleteApiConfig(idx){
 if(!confirm('确定删除此配置？'))return;
 apiConfig.configs[apiConfig.provider].splice(idx,1);
 renderApiPanel();
}
function onApiFieldChange(idx,field,value){
 if(!apiConfig.configs[apiConfig.provider]){apiConfig.configs[apiConfig.provider]=[];}
 if(!apiConfig.configs[apiConfig.provider][idx]){apiConfig.configs[apiConfig.provider][idx]={};}
 apiConfig.configs[apiConfig.provider][idx][field]=value;
}
function saveApiConfig(silent){
 fetch('/api/admin/translate/api/config',{
  method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({enabled:apiConfig.enabled,provider:apiConfig.provider,configs:apiConfig.configs})
 }).then(function(r){return r.json()}).then(function(d){
  if(!silent) log(d.success?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> API配置已保存':'<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 保存失败: '+escHtml(d.error));
 }).catch(function(e){if(!silent)log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 保存失败: '+escHtml(e.message))});
}
function testApiConnection(){
 var configs=apiConfig.configs[apiConfig.provider]||[];
 if(configs.length===0){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 请先添加配置');return;}
 var cfg=configs[0];
 log('<img src="/icons/ic_link.svg" alt="" class="icon-sm"> 正在测试 '+escHtml(apiConfig.provider)+' 连接...');
 fetch('/api/admin/translate/api/test',{
  method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({provider:apiConfig.provider,config:cfg})
 }).then(function(r){return r.json()}).then(function(d){
  log(d.success?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> '+escHtml(d.message):'<img src="/icons/ic_error.svg" alt="" class="icon-sm"> '+escHtml(d.message));
 }).catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 测试失败: '+escHtml(e.message))});
}
function testSingleConfig(idx){
 var configs=apiConfig.configs[apiConfig.provider]||[];
 if(!configs[idx]){return;}
 var cfg=configs[idx];
 log('<img src="/icons/ic_link.svg" alt="" class="icon-sm"> 测试配置 #'+(idx+1)+'...');
 fetch('/api/admin/translate/api/test',{
  method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({provider:apiConfig.provider,config:cfg})
 }).then(function(r){return r.json()}).then(function(d){
  log(d.success?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> 配置#'+(idx+1)+': '+escHtml(d.message):'<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 配置#'+(idx+1)+': '+escHtml(d.message));
 }).catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 测试失败: '+escHtml(e.message))});
}
function downloadTransModel(key){
 log('<img src="/icons/ic_download.svg" alt="" class="icon-sm"> 下载翻译模型 '+escHtml(key)+'...');
 fetch('/api/admin/translate/model/download',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:key})})
 .then(function(r){return r.json()})
 .then(function(d){log('<img src="/icons/ic_success.svg" alt="" class="icon-sm"> '+escHtml(d.message));setTimeout(refreshAll,5000)})
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 失败: '+escHtml(e.message))});
}
function deleteTransModel(key){
 if(!confirm('确定要删除 '+key+' 翻译模型吗？'))return;
 log('<img src="/icons/ic_delete.svg" alt="" class="icon-sm"> 删除 '+escHtml(key)+'...');
 fetch('/api/admin/translate/model/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:key})})
 .then(function(r){return r.json()})
 .then(function(d){log(d.success?'<img src="/icons/ic_success.svg" alt="" class="icon-sm"> 已删除':'<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 删除失败');setTimeout(refreshAll,1000)})
 .catch(function(e){log('<img src="/icons/ic_error.svg" alt="" class="icon-sm"> 失败: '+escHtml(e.message))});
}
function escHtml(s){var d=document.createElement('div');d.appendChild(document.createTextNode(String(s||'')));return d.innerHTML}
function escAttr(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/'/g,'&#39;')}
refreshAll();
