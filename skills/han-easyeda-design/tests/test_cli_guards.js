// Run from the skill root: node --test tests/test_cli_guards.js
// Only load the shipped stage functions. The test supplies every editor API in memory.
const test = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');

const source = ['project', 'library', 'schematic', 'pcb']
  .map(name => readFileSync(join(__dirname, '..', 'scripts', 'cli', name + '.js'), 'utf8'))
  .join('\n');
const {createNew, prepareNew, write, wireSch, drawPcb, sheetProgress, inspectSheetSet} =
  Function(source + '\nreturn {createNew, prepareNew, write, wireSch, drawPcb, sheetProgress, inspectSheetSet};')();
const ids = {project:'test-project', board:'board', schematic:'sch', page:'page', pcb:'pcb'};

const {libExact,libFind,libGeometry,libInspect} =
  Function(source + '\nreturn {libExact,libFind,libGeometry,libInspect};')();

function libraryTest() {
  const p={ref:'C1',code:'C14663',mpn:'abc',footprint:'C0603'};
  const d={uuid:'device',libraryUuid:'L',symbol:{uuid:'symbol',libraryUuid:'LS'},
    footprint:{uuid:'pkg',name:'C0603',libraryUuid:'LF'},
    otherProperty:{'Supplier Part':'C14663','Manufacturer Part':'abc',Symbol:'symbol',Footprint:'pkg'}};
  const eda={lib_Device:{search:async()=>[d]},
    lib_Symbol:{getGeometry:async (id,lib)=>({uuid:id,pins:[lib]})},
    lib_Footprint:{getGeometry:async (id,lib)=>({uuid:id,pads:[lib]})}};
  return {p,d,eda};
}

test('nested legacy library fields and separate library IDs resolve exact parts',async()=>{
  const {p,eda}=libraryTest();
  const [row]=await libInspect(eda,[p]);
  assert.equal(row.id.device,'device');
  assert.deepEqual(row.s.pins,['LS']);
  assert.deepEqual(row.f.pads,['LF']);
});

test('conflicting supplier IDs and ambiguous variants never reach placement',async()=>{
  const {p,d,eda}=libraryTest();
  d.supplierId='C146630';
  await assert.rejects(libExact(eda,p),/Conflicting library field/);
  delete d.supplierId;
  eda.lib_Device.search=async()=>[d,{...d,uuid:'other'}];
  await assert.rejects(libExact(eda,p),/match count/);
  assert.equal((await libExact(eda,{...p,device:'other'})).id.device,'other');
});

test('only absent geometry can retry, changed UUID cannot',async()=>{
  let count=0;
  const a=await libGeometry(async()=>++count===1?undefined:{uuid:'s',pins:[1]},'s','pins','C1');
  assert.equal(a.uuid,'s');
  assert.equal(count,2);
  await assert.rejects(libGeometry(async()=>{count++; return {uuid:'bad',pins:[1]};},'s','pins','C1'),/Changed/);
  assert.equal(count,3);
});

test('system batch search reads the actual attributes and footprint name',async()=>{
  const {d,eda}=libraryTest();
  eda.lib_Device.batchSearchDevices=async opts=>{
    assert.equal(opts.uid,'lcsc');
    return [{wd:'1k',total:2,devices:[{...d,otherProperty:undefined,attributes:d.otherProperty,
      footprint:{uuid:'pkg',displayTitle:'C0603'}}]}];
  };
  const [g]=await libFind(eda,[{wd:'1k',limit:1}]);
  assert.equal(g.devices[0].id.footprint,'C0603');
  assert.equal(g.devices[0].id.code,'C14663');
});

test('an asynchronously populated default board is not created twice', async () => {
  let current, attempts = 0, ticks = 0, creates = 0;
  const board = {uuid:ids.board, pcb:{uuid:ids.pcb},
    schematic:{uuid:ids.schematic, page:[{uuid:ids.page}]}};
  const eda = {
    dmt_Project:{
      getCurrentProjectInfo:() => current,
      createProject:() => { current = {uuid:ids.project}; return ids.project; },
      waitForReady:() => true
    },
    dmt_Board:{
      getAllBoardsInfo:() => ++attempts < 3 ? [] : [board],
      createBoard:() => { creates++; return true; }
    },
    sys_Timer:{setTimeoutTimer:(_id, _delay, resume) => { ticks++; queueMicrotask(resume); }}
  };
  const created=await createNew(eda,'Mock-Board');
  assert.deepEqual(created,{project:ids.project});
  assert.equal(attempts,0);
  assert.deepEqual(await prepareNew(eda,created.project),ids);
  assert.equal(ticks, 2);
  assert.equal(creates, 0);
});

test('online creation waits for account context and sends only once',async()=>{
  let attempts=0, writes=0;
  const eda={
    sys_Environment:{getUserInfo:()=>++attempts<3?undefined:{username:'test'}},
    sys_Timer:{setTimeoutTimer:(_id,_delay,resume)=>queueMicrotask(resume)},
    dmt_Project:{getCurrentProjectInfo:()=>undefined,createProject:()=>{writes++;return 'test-id';}}
  };
  assert.deepEqual(await createNew(eda,'Test',true),{project:'test-id'});
  assert.equal(attempts,3);
  eda.sys_Environment.getUserInfo=()=>undefined;
  await assert.rejects(createNew(eda,'Test',true),/not ready/);
  assert.equal(writes,1);
});

test('correct linked name anchors only when needed, verify coordinates and preserve the formula',async()=>{
  const align=Function(source+'\nreturn alignSchNames;')();
  let x=80,y=150,writes=0;
  const a={getState_Key:()=>'Name',getState_PrimitiveId:()=>'n',getState_ValueVisible:()=>true,
    getState_Value:()=>'{Manufacturer Part}',getState_X:()=>x,getState_Y:()=>y};
  const c={getState_PrimitiveId:()=>'u',getState_Designator:()=>'U1',getState_X:()=>100,
    getState_Y:()=>200,getState_Rotation:()=>0,getState_Mirror:()=>false};
  const eda={dmt_Project:{getCurrentProjectInfo:()=>({uuid:ids.project})},
    dmt_SelectControl:{getCurrentDocumentInfo:()=>({uuid:ids.page})},
    sch_PrimitiveComponent:{getAll:()=>[c]},sch_PrimitiveAttribute:{getAll:()=>[a],get:()=>a,
      modify:(_,data)=>{assert.deepEqual(Object.keys(data).sort(),['x','y']);x=data.x;y=data.y;writes++;}}};
  const plan={parts:[{ref:'U1',x:100,y:200,name_offset:[15,-50]}],view:[0,300,0,300]};
  await assert.rejects(align(eda,ids,plan,false),/position/);
  await align(eda,ids,plan,true);
  await align(eda,ids,plan,true);
  assert.equal(writes,1);
  assert.equal(x,115);
  eda.sch_PrimitiveAttribute.getAll=()=>[a,a];
  await assert.rejects(align(eda,ids,plan,true),/one visible/);
});

test('a second write does not replace the first output', async () => {
  const saved = new Map();
  const eda = {sys_FileSystem:{
    existsPathInFileSystem:path => saved.has(path),
    saveFileToFileSystem:(path, blob) => { saved.set(path, blob); return true; }
  }};
  await write(eda, 'memory/', 'check.json', {revision:1});
  await assert.rejects(write(eda, 'memory/', 'check.json', {revision:2}), /already exists/i);
  assert.deepEqual(JSON.parse(await saved.get('memory/check.json').text()), {revision:1});
});

function session(doc) {
  const state = {project:ids.project, doc};
  const eda = {
    dmt_Project:{getCurrentProjectInfo:() => ({uuid:state.project})},
    dmt_SelectControl:{getCurrentDocumentInfo:() => ({uuid:state.doc})},
    dmt_EditorControl:{openDocument:() => 'tab', waitForDocumentReady:() => true}
  };
  return {eda, state};
}

function schematic() {
  const {eda, state} = session(ids.page);
  const pins = {'J1.1':[0, 20], 'R1.1':[80, 20], 'C1.1':[40, 10]};
  const plan = {parts:['J1','R1','C1'].map(ref => ({ref,x:0,y:0})), wires:[
    {net:'SIG', points:['J1.1', [40, 20], 'R1.1']},
    {net:'SIG', branch:true, points:['C1.1', [40, 20]]}
  ]};
  const made = [];
  const saved = [
    // A branch merged onto its parent, split and reversed by the editor.
    {getState_Net:()=>'SIG', getState_Line:()=>[80,20,40,20,40,20,40,10,0,20,40,20]}
  ];
  eda.sch_Document = {
    save:() => true, waitForAllDocsConsistent:() => { state.onSync?.(); state.synced=true; return {ok:true}; }
  };
  eda.dmt_EditorControl.zoomToAllPrimitives = () => true;
  eda.sch_PrimitiveComponent = {getAll:() => Object.entries(pins).map(([key, [x,y]]) => ({
    getState_Designator:() => key.split('.')[0],
    getState_X:()=>0, getState_Y:()=>0,
    getState_Mirror:()=>!!state.mirror, getState_Rotation:()=>state.rotation??0,
    getAllPins:() => [{key,getState_NoConnected:()=>state.marks?.[key],getState_PinNumber:() => '1', getState_X:() => x, getState_Y:() => y}]
  }))};
  eda.sch_PrimitiveWire = {
    getAll:() => state.synced?saved:made,
    create:(segments, net) => { made.push({segments, net}); state.onWrite?.(); return true; }
  };
  return {eda, plan, pins, expected:structuredClone(pins), made, state, saved};
}

function withNC(){
  const f=schematic();
  f.plan.parts.push({ref:'TP1',x:0,y:0});
  f.expected['TP1.1']=f.pins['TP1.1']=[100,40];
  f.plan.rules={no_connect:['TP1.1']};
  f.state.marks={};
  f.state.calls=[];
  f.eda.sch_PrimitivePin={modify:(pin,props)=>{
    f.state.calls.push(pin.key);
    f.state.marks[pin.key]=props.noConnected;
    return pin;
  }};
  return f;
}

test('only explicit NC pins are marked once and independently read back',async()=>{
  for(const existing of [true,false]){
    const {eda,plan,state,expected}=withNC();
    state.marks['TP1.1']=existing;
    const receipt=await wireSch(eda,ids,plan,expected);
    assert.deepEqual(receipt.no_connect,['TP1.1']);
    assert.deepEqual(state.calls,existing?[]:['TP1.1']);
  }
});

test('unmarked NC may read undefined but requires positive readback',async()=>{
  const {eda,plan,state,expected}=withNC();
  await wireSch(eda,ids,plan,expected);
  assert.equal(state.marks['TP1.1'],true);
  const f=withNC();
  f.state.onSync=()=>{delete f.state.marks['TP1.1'];};
  await assert.rejects(wireSch(f.eda,ids,f.plan,f.expected),/NC readback/);
});

test('grid check includes unused pins before NC or wire writes',async()=>{
  const {eda,plan,state,expected,pins,made}=withNC();
  plan.sch_grid={step:5};
  pins['TP1.1'][0]=101;
  await assert.rejects(wireSch(eda,ids,plan,expected),/Off schematic grid.*TP1.1/);
  assert.equal(made.length+state.calls.length,0);
});

test('conflicting, absent or wired NC stops before marking or wiring',async()=>{
  for(const issue of ['missing','conflict','wired']){
    const {eda,plan,state,expected,made}=withNC();
    if(issue==='missing')plan.rules.no_connect.push('TP1.2');
    if(issue==='conflict')state.marks['R1.1']=true;
    if(issue==='wired')plan.rules.no_connect.push('R1.1');
    await assert.rejects(wireSch(eda,ids,plan,expected),/NC/);
    assert.equal(made.length+state.calls.length,0);
  }
});

test('loss of NC mark during save is not accepted',async()=>{
  const {eda,plan,state,expected}=withNC();
  state.onSync=()=>{state.marks={};};
  await assert.rejects(wireSch(eda,ids,plan,expected),/NC readback/);
});

test('a mirror mismatch stops wiring even when a pin stays in place', async () => {
  const {eda,plan,expected,made}=schematic();
  plan.parts[0].mirror=true;
  await assert.rejects(wireSch(eda,ids,plan,expected),/mirror.*J1/i);
  assert.equal(made.length,0);
});

test('wire receipt reads the actual synchronized pins, angle and active page', async () => {
  for (const [key,re] of [['pin',/pin geometry changed/i],['rotation',/rotation/i],['doc',/focus changed/i]]) {
    const {eda,plan,pins,expected,state}=schematic();
    state.onSync=()=>{if(key==='pin')pins['C1.1']=[88,10];else state[key]=90;};
    await assert.rejects(wireSch(eda,ids,plan,expected),re);
  }
});

test('wire verification allows editor merges, reverse directions and resegmentation', async () => {
  for(const merged of [true,false]){
    const {eda,plan,expected,saved}=schematic();
    if(!merged)saved[0].getState_Line=()=>[[0,20,80,20],[40,10,40,20]];
    const receipt=await wireSch(eda,ids,plan,expected);
    assert.equal(receipt.wires,1);
    assert.deepEqual(receipt.pins,expected);
  }
});

test('a lost branch, changed net or gap fails after a successful editor save',async ()=>{
  for(const error of ['branch','net','gap']){
    const {eda,plan,expected,saved}=schematic();
    if(error==='branch')saved[0].getState_Line=()=>[0,20,80,20];
    if(error==='net')saved[0].getState_Net=()=>'GND';
    if(error==='gap')saved[0].getState_Line=()=>[0,20,40,20,41,20,80,20,40,10,40,20];
    await assert.rejects(wireSch(eda,ids,plan,expected),/wire coverage/i);
  }
});

test('an incorrectly rotated terminal cannot be crossed by a foreign wire', async () => {
  const {eda,plan,pins,made}=schematic();
  plan.wires=[{net:'3V3',points:['J1.1',[0,0]]},{net:'GND',points:['C1.1',[40,-10]]}];
  pins['C1.1']=[0,10];
  await assert.rejects(wireSch(eda,ids,plan,pins), /foreign or NC pin/);
  assert.equal(made.length,0);
});

test('T junctions between unrelated nets stop before the first write', async () => {
  const {eda,plan,pins,made}=schematic();
  plan.wires=[{net:'VIN',points:['J1.1','R1.1']},{net:'VOUT',points:['C1.1',[40,20]]}];
  await assert.rejects(wireSch(eda,ids,plan,pins), /share a junction/);
  assert.equal(made.length,0);
});

test('a moved pin or changed designator stops wiring before the first write', async () => {
  for (const changed of ['pin', 'ref']) {
    const {eda, plan, pins, expected, made} = schematic();
    if (changed === 'pin') pins['R1.1'][0]++;
    else plan.parts[1].ref = 'R2';
    await assert.rejects(wireSch(eda, ids, plan, expected),
      changed === 'pin' ? /Pin geometry changed/ : /Placement set changed/);
    assert.equal(made.length, 0);
  }
});

test('switching the project or document after a wire blocks the next branch', async () => {
  for (const key of ['project', 'doc']) {
    const {eda, plan, expected, made, state} = schematic();
    state.onWrite = () => { state[key] = 'unrelated'; };
    await assert.rejects(wireSch(eda, ids, plan, expected),
      key === 'project' ? /current project/i : /focus changed/i);
    assert.equal(made.length, 1);
    assert.equal(made[0].net, 'SIG');
  }
});

async function layout() {
  const {eda} = session(ids.pcb);
  const writes = [], lines = [];
  const plan = {layers:2, placements:{J1:[10,20,0]}, outline:[[0,0],[100,0],[100,80],[0,80]],
    routes:[{net:'SIG', layer:1, width:8, points:['J1.1', [70,30]]}]};
  plan.pours = [1,2].map(layer=>({net:'SIG',layer,polygon:plan.outline}));
  const position = {x:0, y:0, rotation:0}, pad = {x:10, net:'SIG'};
  const part = {
    getState_PrimitiveId:() => 'connector', getState_Designator:() => 'J1',
    getState_PrimitiveLock:() => false, getState_X:() => position.x,
    getState_Y:() => position.y, getState_Rotation:() => position.rotation
  };
  eda.pcb_PrimitiveComponent = {
    getAll:() => [part], get:() => part,
    modify:(id, values) => { writes.push('move ' + id); Object.assign(position, values); return true; },
    getAllPinsByPrimitiveId:() => [{
      getState_PrimitiveId:() => 'pad', getState_ParentComponentPrimitiveId:() => 'connector',
      getState_PadNumber:() => '1', getState_Net:() => pad.net, getState_Layer:() => 1,
      getState_X:() => pad.x, getState_Y:() => 30
    }]
  };
  eda.pcb_Layer = {getAllLayers:() => [1,2].map(id => ({id, layerStatus:1, type:'SIGNAL'}))};
  eda.pcb_PrimitiveVia = {getAll:() => []};
  const pours = new Map();
  eda.pcb_PrimitivePour = {
    getAll:()=>[...pours.values()], get:key=>pours.get(key),
    create(net,layer){
      const key='copper '+layer;
      writes.push(key);
      const shape={getState_PrimitiveId:()=>key,getState_Net:()=>net,getState_Layer:()=>layer,
        getState_PourPriority:()=>layer-1,getState_LineWidth:()=>1,
        rebuildCopperRegion:()=>({getState_PourPrimitiveId:()=>key,getState_PourFills:()=>[{}]})};
      pours.set(key,shape);
      return shape;
    }
  };
  eda.pcb_MathPolygon = {createPolygon:points => ({getSource:() => points})};
  let outline;
  eda.pcb_PrimitivePolyline = {
    getAll:() => outline ? [outline] : [], get:() => outline,
    create:(_net, layer, shape) => {
      writes.push('outline');
      outline = {getState_PrimitiveId:() => 'edge', getState_Layer:() => layer, getState_Polygon:() => shape};
      return outline;
    }
  };
  eda.pcb_PrimitiveLine = {
    getAll:() => lines,
    create:(net, layer, x1, y1, x2, y2, width) => {
      writes.push('trace');
      lines.push({getState_Net:() => net, getState_Layer:() => layer, getState_LineWidth:() => width,
        getState_StartX:() => x1, getState_StartY:() => y1, getState_EndX:() => x2, getState_EndY:() => y2});
      return true;
    }
  };
  const previous = await drawPcb(eda, {layers:2, placements:plan.placements, placementsOnly:true}, ids);
  assert.deepEqual(writes, ['move connector']);
  return {eda, plan, previous, writes, position, pad};
}

test('drawing reuses the placement and routes from the measured pad', async () => {
  const {eda, plan, previous, writes} = await layout();
  const result = await drawPcb(eda, plan, ids, previous);
  assert.deepEqual(writes, ['move connector', 'outline', 'trace','copper 1','copper 2']);
  assert.deepEqual(result.pours.map(p=>p.layer),[1,2]);
  assert.deepEqual(result.routes[0].points, [[10,30],[70,30]]);
  assert.equal(result.lineCount, 1);
});

test('a missing copper side stops the drawing before the first new primitive', async () => {
  for(const keep of [1,2]){
    const {eda, plan, previous, writes} = await layout();
    plan.pours=plan.pours.filter(p=>p.layer===keep);
    await assert.rejects(drawPcb(eda, plan, ids, previous), /top and bottom/);
    assert.deepEqual(writes,['move connector']);
  }
});

test('a change in the active copper stack stops drawing before any layer edits', async () => {
  const {eda, plan, previous, writes} = await layout();
  plan.layers = previous.layers = 4;
  previous.layerIds = [1,2,15,16];
  eda.pcb_Layer.setTheNumberOfCopperLayers = () => writes.push('layer change');
  await assert.rejects(drawPcb(eda, plan, ids, previous), /Copper layers changed/);
  assert.deepEqual(writes, ['move connector']);
});

test('changed placement, pad position or pad net blocks all drawing after layout', async () => {
  for (const changed of ['placement', 'pad', 'net']) {
    const {eda, plan, previous, writes, position, pad} = await layout();
    if (changed === 'placement') position.x++;
    if (changed === 'pad') pad.x++;
    if (changed === 'net') pad.net = 'GND';
    await assert.rejects(drawPcb(eda, plan, ids, previous),
      changed === 'placement' ? /Placement changed/ : /Pad mapping changed/);
    assert.deepEqual(writes, ['move connector']);
  }
});

test('off-grid actual pin is blocked before the first schematic write',async()=>{
  const {eda,plan,expected,made,pins}=schematic();
  expected['J1.1'][0]=pins['J1.1'][0]=1;
  plan.sch_grid={step:5};
  await assert.rejects(wireSch(eda,ids,plan,expected),/Off schematic grid.*J1.1/);
  assert.equal(made.length,0);
});

test('a timeout snapshot reads only the active page in the requested multi-page board',async()=>{
  const {eda,state}=session(ids.page);
  const pages=[{uuid:'previous'}, {uuid:ids.page}];
  eda.dmt_Board={getAllBoardsInfo:()=>[{uuid:ids.board,pcb:{uuid:ids.pcb},
    schematic:{uuid:ids.schematic,page:pages}}]};
  eda.sch_Document={waitForAllDocsConsistent:()=>({ok:true})};
  eda.sch_PrimitiveComponent={getAll:()=>[{
    getState_Designator:()=>'J1',getState_PrimitiveId:()=>'local',getState_X:()=>20,getState_Y:()=>30,
    getState_Rotation:()=>0,getState_Mirror:()=>false,getAllPins:()=>[
      {getState_PinNumber:()=>'1',getState_X:()=>35,getState_Y:()=>30}]}]};
  eda.sch_PrimitiveWire={getAll:()=>[]};
  const report=await sheetProgress(eda,ids);
  assert.deepEqual(report.pins,{'J1.1':[35,30]});
  assert.equal(report.placements[0].ref,'J1');
  pages.pop();
  await assert.rejects(sheetProgress(eda,ids),/not in requested board/);
  pages.push({uuid:ids.page});
  eda.sch_Document.waitForAllDocsConsistent=()=>{state.doc='previous';return {ok:true}};
  await assert.rejects(sheetProgress(eda,ids),/focus changed/);
});

test('explicitly visits every sheet including a sheet not loaded at start',async()=>{
  const {eda,state}=session('a');
  const opened=[], pages=['a','b'];
  const target={...ids,pages};
  eda.dmt_Board={getAllBoardsInfo:()=>[{uuid:ids.board,pcb:{uuid:ids.pcb},
    schematic:{uuid:ids.schematic,page:pages.map(uuid=>({uuid}))}}]};
  eda.dmt_EditorControl.openDocument=doc=>{opened.push(doc);state.doc=doc;return 'tab'};
  eda.sch_Document={waitForAllDocsConsistent:()=>({ok:true})};
  eda.sch_PrimitiveWire={getAll:()=>[]};
  let duplicate=false;
  eda.sch_PrimitiveComponent={getAll:(type,all)=>{
    assert.equal(type,'part');assert.equal(all,false);
    const name=duplicate?'U1':state.doc==='a'?'U1':'U2';
    return [{getState_Designator:()=>name,getState_PrimitiveId:()=>'shared-local-id',
      getState_X:()=>10,getState_Y:()=>20,getState_Rotation:()=>0,getState_Mirror:()=>false,
      getAllPins:()=>[]}];
  }};
  await assert.rejects(inspectSheetSet(eda,{...target,pages:['a']}),/Incomplete/);
  assert.deepEqual(opened,[]);
  const read=await inspectSheetSet(eda,target);
  assert.deepEqual(opened,pages);
  assert.equal(read.partCount,2);
  assert.deepEqual(read.pages.map(p=>p.page),pages);
  duplicate=true;
  await assert.rejects(inspectSheetSet(eda,target),/duplicate or multi-unit/);
});
