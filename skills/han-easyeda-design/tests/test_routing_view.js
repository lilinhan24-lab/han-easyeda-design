// node --test tests/test_routing_view.js
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const src = readFileSync(join(__dirname,'..','scripts','cli','routing-view.js'),'utf8');
const routingView = Function(src + '\nreturn routingView;')();
const ids = {project:'P',pcb:'B'};
const config = {colors:{VBAT:[255,150,25],VBUS:[255,206,45]}};
const copy = v => JSON.parse(JSON.stringify(v));

function fixture() {
  const ctx = {
    doc:{uuid:'B',parentProjectUuid:'P',tabId:'T'},
    rat:{id:57,name:'Ratline Layer',layerStatus:1},
    top:{id:1,name:'Top Layer',layerStatus:1},
    colors:{VBAT:{r:1,g:2,b:3,alpha:255},VBUS:null,VDD:{r:0,g:255,b:0,alpha:1}},
    total:194, mode:'active', log:[],
  };
  const visible = (id,others,status) => {
    ctx.log.push(['layer',id,others,status]);
    ctx.rat.layerStatus = status;
    return true;
  };
  const eda = {
    dmt_Project:{getCurrentProjectInfo:()=>({uuid:'P'})},
    dmt_SelectControl:{getCurrentDocumentInfo:()=>copy(ctx.doc)},
    pcb_Document:{
      getCalculatingRatlineStatus:()=>ctx.mode,
      getRatlines:()=>({items:[],hasMore:true,total:ctx.total})
    },
    pcb_Layer:{
      getAllLayers:()=>copy([ctx.top,ctx.rat]),
      setLayerInvisible:(id,others)=>visible(id,others,2),
      setLayerVisible:(id,others)=>visible(id,others,1)
    },
    pcb_Net:{
      getAllNetsName:()=>Object.keys(ctx.colors),
      getNetColor:n=>ctx.colors[n],
      setNetColor:(n,v)=>{ctx.log.push([n,v]); ctx.colors[n]=v; return true;}
    }
  };
  return {ctx,eda,run:o=>routingView(eda,ids,o)};
}

test('default is read-only, application hides only the ratline layer, restore is idempotent',async()=>{
  const {ctx,run}=fixture();
  const plan=copy(await run());
  assert.equal(plan.total,194);
  assert.deepEqual(plan.nets,[]);
  assert.deepEqual(ctx.log,[]);
  const r=await run({apply:plan});
  assert.equal(r.totalBefore,194);
  assert.equal(r.totalAfter,194);
  assert.equal(r.calculating,'active');
  assert.equal(r.layerStatus,2);
  await run({apply:plan});
  ctx.total=0; // Actual routing between calls may change the count.
  await run({restore:plan});
  await run({restore:plan});
  assert.deepEqual(ctx.log,[['layer',57,false,2],['layer',57,false,1]]);
});
test('explicit RGB uses opaque alpha, preserves unselected nets and restores original null',async()=>{
  const {ctx,run}=fixture();
  const original=copy(ctx.colors);
  const plan=copy(await run(config));
  assert.equal(plan.nets[1].before,null);
  assert.deepEqual(ctx.log,[]);
  const receipt=await run({apply:plan});
  assert.deepEqual(receipt.colors[0],{net:'VBAT',rgba:[255,150,25,255]});
  assert.deepEqual(ctx.colors.VBUS,{r:255,g:206,b:45,alpha:255});
  assert.deepEqual(ctx.colors.VDD,original.VDD);
  await run({restore:plan});
  assert.deepEqual(ctx.colors,original);
});
test('never shows a layer that was hidden at preflight',async()=>{
  const {ctx,run}=fixture();
  ctx.rat.layerStatus=2;
  const p=await run(config);
  await run({apply:p});
  await run({restore:p});
  assert(!ctx.log.some(e=>e[0]==='layer'));
  assert.equal(ctx.rat.layerStatus,2);
});
test('reject invalid color, net, mode, layer or count before changes',async()=>{
  for (const input of [{colors:{VBAT:[0,2,256]}},{colors:{VBAT:[1.2,255,0]}},
      {colors:{VBAT:[255,255]}},{colors:{POWER:[0,0,0]}},{colors:[],restore:{}},
      {apply:null},{restore:{}},{other:{}}]) {
    const {ctx,run}=fixture();
    await assert.rejects(run(input),/routingView/);
    assert.deepEqual(ctx.log,[]);
  }
  for(const change of [c=>c.rat.id=7,c=>c.rat.name='Top Layer',c=>c.rat.layerStatus=0,
      c=>c.top.id=57,c=>c.mode='inactive',c=>c.total=undefined,c=>c.colors.VBAT=undefined,
      c=>c.doc.parentProjectUuid='other',c=>c.doc.uuid='other']) {
    const {ctx,run}=fixture();
    const apply=await run(config);
    change(ctx);
    await assert.rejects(run({apply}),/routingView/);
    assert.deepEqual(ctx.log,[]);
  }
});
test('reject foreign or malformed plans and color drift before writing',async()=>{
  for(const change of [(p,c)=>p.project='else',(p,c)=>p.pcb='else',(p,c)=>p.nets[1].before=[],
      (p,c)=>p.nets.push(p.nets[0]),(p,c)=>c.colors.VBUS={r:0,g:0,b:0,alpha:255}]) {
    const {ctx,run}=fixture();
    const p=await run(config);
    change(p,ctx);
    await assert.rejects(run({apply:p}),/routingView/);
    assert.deepEqual(ctx.log,[]);
  }
});
test('stop on focus change before the next write, original receipt supports partial restore',async()=>{
  const {ctx,eda,run}=fixture();
  const original=copy(ctx.colors);
  const plan=await run(config);
  const set=eda.pcb_Net.setNetColor;
  eda.pcb_Net.setNetColor=(n,v)=>{ctx.doc.tabId='other'; return set(n,v);};
  await assert.rejects(run({apply:plan}),/focus/);
  assert.deepEqual(ctx.log.map(e=>e[0]),['layer','VBAT']);
  ctx.doc.tabId='T';
  eda.pcb_Net.setNetColor=set;
  await run({restore:plan});
  assert.deepEqual(ctx.colors,original);
  assert.equal(ctx.rat.layerStatus,1);
});
test('false acknowledgement, wrong readback and unrelated state changes cannot pass',async()=>{
  for(const change of [
    (e,c)=>e.pcb_Layer.setLayerInvisible=()=>true,
    (e,c)=>e.pcb_Net.setNetColor=()=>false,
    (e,c)=>e.pcb_Net.setNetColor=()=>true,
    (e,c)=>e.pcb_Layer.setLayerInvisible=()=>{c.rat.layerStatus=2; c.top.layerStatus=2; return true;},
    (e,c)=>e.pcb_Layer.setLayerInvisible=()=>{c.rat.layerStatus=2; c.total--; return true;}
  ]) {
    const {eda,ctx,run}=fixture();
    const apply=await run(config);
    change(eda,ctx);
    await assert.rejects(run({apply}),/routingView/);
  }
});
test('restore will not overwrite a new user color',async()=>{
  const {ctx,run}=fixture();
  const plan=await run(config);
  await run({apply:plan});
  ctx.colors.VBUS={r:2,g:3,b:4,alpha:99};
  const count=ctx.log.length;
  await assert.rejects(run({restore:plan}),/color drift/);
  assert.equal(ctx.log.length,count);
});

test('recording review is deferred until explicit completion and no outstanding ratlines',async()=>{
  const {eda,ctx}=fixture();
  const gate=Function(src+'\nreturn reviewRoutedView;')();
  let calls=0;
  const review=()=>{calls++; return {failedItems:2};};
  assert.deepEqual(await gate(eda,ids,true,review),{state:'deferred',completed:true,remaining:194});
  ctx.total=0;
  assert.equal((await gate(eda,ids,false,review)).state,'deferred');
  await assert.rejects(gate(eda,ids,1,review),/completion/);
  assert.equal(calls,0);
  const result=await gate(eda,ids,true,review);
  assert.deepEqual(result,{state:'reviewed',result:{failedItems:2}});
  assert.equal(calls,1);
  await assert.rejects(gate(eda,ids,true,()=>{throw Error('incomplete');}),/incomplete/);
});
