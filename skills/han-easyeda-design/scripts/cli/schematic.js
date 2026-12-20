async function readPins(eda) {
  return collectSchPins(await eda.sch_PrimitiveComponent.getAll('part'));
}
async function collectSchPins(parts) {
  const pins={}, refs=[];
  for (const c of parts) {
    const ref=c.getState_Designator();
    must(ref && !refs.includes(ref),'Duplicate or missing designator');
    refs.push(ref);
    for(const pin of await c.getAllPins()){
      const k=ref+'.'+pin.getState_PinNumber();
      const xy=[pin.getState_X(),pin.getState_Y()];
      must(!pins[k] && xy.every(Number.isFinite),'Invalid pin '+k);
      pins[k]=xy;
    }
  }
  return {refs,pins};
}
function checkSchPose(c,p){
  must(c && c.getState_Designator()===p.ref && c.getState_X()===p.x && c.getState_Y()===p.y,'Placement readback '+p.ref);
  must(c.getState_Rotation()===((p.rotation??0)%360+360)%360,'Check schematic rotation '+p.ref);
  must(c.getState_Mirror()===(p.mirror??false),'Check schematic mirror '+p.ref);
}
async function verifiedSchPlacement(eda,ids,plan){
  await active(eda,ids,ids.page);
  const parts=await eda.sch_PrimitiveComponent.getAll('part');
  const indexed=new Map(parts.map(c=>[c.getState_Designator(),c]));
  must(parts.length===plan.parts.length && plan.parts.every(x=>indexed.has(x.ref)),'Placement set changed');
  for(const p of plan.parts)checkSchPose(indexed.get(p.ref),p);
  return collectSchPins(parts);
}
function checkSchPins(pins,expected,when){
  must(expected && Object.keys(pins).length===Object.keys(expected).length &&
       Object.entries(pins).every(([k,p])=>expected[k]?.[0]===p[0] && expected[k]?.[1]===p[1]),
       'Pin geometry changed '+when);
}
async function saveSch(eda,ids){
  await active(eda,ids,ids.page);
  must(await eda.sch_Document.save(),'SCH save failed');
  const wait=await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:20000});
  must(wait?.ok,'SCH sync failed '+JSON.stringify(wait));
  await active(eda,ids,ids.page);
}
async function alignSchNames(eda,ids,plan,apply=false){
  const selected=plan.parts.filter(p=>p.name_offset!==undefined);
  if(!selected.length)return [];
  await active(eda,ids,ids.page);
  const index=new Map((await eda.sch_PrimitiveComponent.getAll('part')).map(c=>[c.getState_Designator(),c]));
  const attrs=eda.sch_PrimitiveAttribute, result=[];
  for(const p of selected){
    const c=index.get(p.ref);
    checkSchPose(c,p);
    must(Array.isArray(p.name_offset)&&p.name_offset.length===2&&p.name_offset.every(Number.isFinite),
         'Invalid component name anchor '+p.ref);
    const x=p.x+p.name_offset[0],y=p.y+p.name_offset[1];
    must(x>=plan.view[0]&&x<=plan.view[1]&&y>=plan.view[2]&&y<=plan.view[3],'Name outside view '+p.ref);
    const rows=(await attrs.getAll(c.getState_PrimitiveId())).filter(
      a=>a.getState_Key()==='Name'&&a.getState_ValueVisible());
    must(rows.length===1,'Need one visible Name on '+p.ref);
    const a=rows[0], id=a.getState_PrimitiveId(), old=a.getState_Value();
    const before=[a.getState_X(),a.getState_Y()];
    if(apply&&(before[0]!==x||before[1]!==y)){
      await active(eda,ids,ids.page);
      await attrs.modify(id,{x,y});
    }
    const b=await attrs.get(id);
    must(b?.getState_Key()==='Name'&&b.getState_ValueVisible()&&b.getState_Value()===old&&
      b.getState_X()===x&&b.getState_Y()===y,'Check name position and value '+p.ref);
    result.push({ref:p.ref,before,x,y});
  }
  return result;
}
async function placeSch(eda,ids,plan){
  const tab=await openDoc(eda,ids,ids.page);
  const comp=eda.sch_PrimitiveComponent;
  must(!(await comp.getAll('part')).length && !(await eda.sch_PrimitiveWire.getAll()).length,'Expected an empty sheet');
  const devices=new Map();
  for(const p of plan.parts){
    const key=JSON.stringify([p.code,p.mpn,p.footprint,p.device,p.subPart]);
    if(!devices.has(key)){
      const {device,id}=await libExact(eda,p);
      devices.set(key,{device,id});
    }
    if(plan.expectedLibrary){
      const id=devices.get(key).id, previous=plan.expectedLibrary[p.ref];
      must(previous && ['code','mpn','footprint','device','symbol','package_id'].every(k=>previous[k]===id[k]),
           'Library identity changed before placement: '+p.ref);
    }
  }
  for(const p of plan.parts){
    await active(eda,ids,ids.page);
    const d=devices.get(JSON.stringify([p.code,p.mpn,p.footprint,p.device,p.subPart])).device;
    checkSchGrid(plan.sch_grid,[p.x,p.y],p.ref);
    const obj=await comp.create(d,p.x,p.y,p.subPart,p.rotation,p.mirror,true,true);
    must(obj,'Component creation failed '+p.ref);
    const id=obj.getState_PrimitiveId();
    if(obj.getState_Designator()!==p.ref){
      await active(eda,ids,ids.page);
      await comp.modify(id,{designator:p.ref});
    }
    let c=await comp.get(id);
    // In 4.1.128 a freshly created quarter-turn can read back as the inverse.
    // Correct only a known occurrence, and verify the resulting pose.
    const expected=((p.rotation??0)%360+360)%360;
    if(c && c.getState_Rotation()!==expected && (expected===90||expected===270) &&
       c.getState_Rotation()===360-expected){
      await active(eda,ids,ids.page);
      await comp.modify(id,{rotation:expected});
      c=await comp.get(id);
    }
    checkSchPose(c,p);
  }
  await drawNotes(eda,ids,plan.notes);
  await saveSch(eda,ids);
  await eda.dmt_EditorControl.zoomToAllPrimitives(tab);
  const result=await verifiedSchPlacement(eda,ids,plan);
  result.overlap=await eda.sch_Document.checkComponentOverlaps();
  return result;
}
// Read-only snapshot for a targeted multi-page workflow after a lost CLI receipt.
// The caller still has to establish that any timed-out writer has stopped.
async function sheetProgress(eda,ids){
  await active(eda,ids,ids.page);
  const boards=(await eda.dmt_Board.getAllBoardsInfo()).filter(b=>b.uuid===ids.board);
  const s=boards[0]?.schematic;
  must(boards.length===1 && s?.uuid===ids.schematic && boards[0].pcb?.uuid===ids.pcb &&
       s.page.filter(p=>p.uuid===ids.page).length===1,'Page not in requested board');
  const sync=await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:20000});
  must(sync?.ok,'Cannot read a stable schematic yet');
  await active(eda,ids,ids.page);
  const parts=await eda.sch_PrimitiveComponent.getAll('part',false);
  const {pins}=await collectSchPins(parts);
  const placements=parts.map(p=>({ref:p.getState_Designator(),id:p.getState_PrimitiveId(),
    x:p.getState_X(),y:p.getState_Y(),rotation:p.getState_Rotation(),mirror:p.getState_Mirror()}));
  const wires=(await eda.sch_PrimitiveWire.getAll()).map(w=>({
    id:w.getState_PrimitiveId(),net:w.getState_Net(),line:w.getState_Line()}));
  await active(eda,ids,ids.page);
  return {project:ids.project,board:ids.board,page:ids.page,placements,pins,wires};
}
// Explicitly visit each sheet. 'allSchematicPages' omits sheets not yet loaded.
// This changes the active view only. It does not edit, close or save a document.
async function inspectSheetSet(eda,ids){
  const pages=ids.pages;
  must(Array.isArray(pages)&&pages.length&&pages.every(p=>typeof p==='string'&&p)&&
       new Set(pages).size===pages.length,'Missing or repeated requested page');
  async function verifyTree(){
    await projectGuard(eda,ids.project);
    const boards=(await eda.dmt_Board.getAllBoardsInfo()).filter(b=>b.uuid===ids.board);
    const s=boards[0]?.schematic;
    const found=s?.page?.map(p=>p.uuid);
    must(boards.length===1&&s?.uuid===ids.schematic&&boards[0].pcb?.uuid===ids.pcb&&
         found?.length===pages.length&&pages.every(p=>found.includes(p)),'Incomplete or changed page set');
  }
  await verifyTree();
  const reports=[],owners=new Map();
  let previous;
  for(const page of pages){
    if(previous)await active(eda,ids,previous);
    const current={...ids,page};
    await openDoc(eda,current,page);
    const report=await sheetProgress(eda,current);
    for(const {ref} of report.placements){
      must(!owners.has(ref),'Review duplicate or multi-unit '+ref+' on '+owners.get(ref)+' and '+page);
      owners.set(ref,page);
    }
    reports.push(report);
    previous=page;
  }
  await verifyTree();
  await active(eda,ids,previous);
  return {pages:reports,partCount:owners.size};
}
// Pin state must agree with the deliberate NC list. Do not silence DRC by
// marking every unconnected pin or silently removing a conflicting marker.
async function checkSchNC(eda,ids,plan,pins,apply=false){
  const nc=plan.rules?.no_connect??[];
  must(Array.isArray(nc) && new Set(nc).size===nc.length,'Invalid NC list');
  const wanted=new Set(nc),wired=new Set(plan.wires.flatMap(w=>w.points.filter(p=>typeof p==='string')));
  for(const key of wanted)must(pins[key]&&!wired.has(key),'Missing or wired NC pin '+key);
  const changes=[],seen={};
  await active(eda,ids,ids.page);
  for(const obj of await eda.sch_PrimitiveComponent.getAll('part')){
    for(const pin of await obj.getAllPins()){
      const key=obj.getState_Designator()+'.'+pin.getState_PinNumber();
      must(!seen[key],'Duplicate NC pin identity '+key);
      seen[key]=[pin.getState_X(),pin.getState_Y()];
      const marked=pin.getState_NoConnected();
      // The native getter permits undefined for an unset flag. Only a
      // positive readback can satisfy a requested no-connect marker.
      must(marked===undefined||typeof marked==='boolean','Unknown NC state '+key);
      if(wanted.has(key)){
        must(marked||apply,'NC readback failed '+key);
        if(!marked)changes.push([key,pin]);
      }else must(!marked,'Unexpected NC mark '+key);
    }
  }
  checkSchPins(seen,pins,'checking NC');
  for(const [key,pin] of changes){
    await active(eda,ids,ids.page);
    const updated=await eda.sch_PrimitivePin.modify(pin,{noConnected:true});
    must(updated?.getState_NoConnected()===true,'NC write failed '+key);
  }
  await active(eda,ids,ids.page);
  return [...wanted].sort();
}
async function wireSch(eda,ids,plan,expected){
  const tab=await openDoc(eda,ids,ids.page);
  const {pins}=await verifiedSchPlacement(eda,ids,plan);
  checkSchPins(pins,expected,'before wiring');
  must(!(await eda.sch_PrimitiveWire.getAll()).length,'Sheet already wired. Inspect before resuming.');
  const segments=checkedSegments(plan,pins);
  await checkSchNC(eda,ids,plan,pins,true);
  await createWires(eda,ids,plan,segments);
  await alignSchNames(eda,ids,plan,true);
  await saveSch(eda,ids);
  await eda.dmt_EditorControl.zoomToAllPrimitives(tab);
  const saved=await verifiedSchPlacement(eda,ids,plan);
  checkSchPins(saved.pins,expected,'after wiring');
  const no_connect=await checkSchNC(eda,ids,plan,saved.pins);
  return {no_connect,wires:await verifySchWires(eda,plan,segments),pins:saved.pins};
}
// The editor may combine branches into one wire and split or reverse segments.
// Compare the union of collinear intervals per named net. Netlist checks remain separate.
function schCoverage(rows){
  const groups=new Map();
  for(const [net,raw] of rows){
    const line=Array.isArray(raw)?raw.flat():[];
    must(net && line.length && line.length%4===0 && line.every(Number.isFinite),'Invalid SCH wire coverage '+net);
    for(let i=0;i<line.length;i+=4){
      const [x,y,u,v]=line.slice(i,i+4);
      must((x===u)!==(y===v),'Invalid SCH wire coverage '+net);
      const key=JSON.stringify([net,x===u?'V':'H',x===u?x:y]);
      const [a,b]=x===u?[y,v]:[x,u];
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key).push([Math.min(a,b),Math.max(a,b)]);
    }
  }
  for(const [key,intervals] of groups){
    const merged=[];
    for(const [a,b] of intervals.sort((l,r)=>l[0]-r[0])){
      const last=merged[merged.length-1];
      if(last && a<=last[1])last[1]=Math.max(last[1],b);
      else merged.push([a,b]);
    }
    groups.set(key,JSON.stringify(merged));
  }
  return groups;
}
async function verifySchWires(eda,plan,segments){
  const wires=await eda.sch_PrimitiveWire.getAll();
  const saved=schCoverage(wires.map(w=>[w.getState_Net(),w.getState_Line()]));
  const expected=schCoverage(segments.map((line,i)=>[plan.wires[i].net,line]));
  for(const [key,intervals] of expected)must(saved.get(key)===intervals,'SCH wire coverage changed '+key);
  must(saved.size===expected.size,'Unexpected SCH wire coverage');
  return wires.length;
}
async function drawNotes(eda,ids,notes=[]){
  for (const t of notes) {
    await active(eda,ids,ids.page);
    must(await eda.sch_PrimitiveText.create(t.x,t.y,t.text,0,t.color??null,null,t.size,!!t.bold),
         'Cannot add sheet text');
  }
}
// Check actual pin positions as well as hand-planned junctions before the first wire.
function checkSchGrid(grid,point,where){
  if(grid===undefined)return;
  const {step,origin=[0,0]}=grid;
  must(Number.isFinite(step)&&step>0&&Array.isArray(origin)&&origin.length===2&&origin.every(Number.isFinite),
       'Invalid schematic grid');
  for(let i=0;i<2;++i){
    const k=(point[i]-origin[i])/step;
    must(Math.abs(k)<2**52&&Math.abs(k-Math.round(k))<=1e-8,
         'Off schematic grid: '+where+' at '+JSON.stringify(point));
  }
}
function checkedSegments(plan,pins){
  for(const [key,point] of Object.entries(pins))checkSchGrid(plan.sch_grid,point,key);
  const owner=new Map();
  for (const w of plan.wires) for(const ep of w.points)
    if(typeof ep==='string')owner.set(ep,w.net);
  const contains=([a,b,c,d],[x,y])=>x>=Math.min(a,c)&&x<=Math.max(a,c)&&y>=Math.min(b,d)&&y<=Math.max(b,d);
  const placed=[];
  return plan.wires.map(w=>{
    const a=w.points.map(k=>typeof k==='string'?pins[k]:k);
    must(a.length>=2 && a.every(p=>Array.isArray(p)&&p.length===2&&p.every(Number.isFinite)),'Invalid SCH pin / XY '+w.net);
    a.forEach((point,i)=>checkSchGrid(plan.sch_grid, point, w.net+' '+w.points[i]));
    return a.slice(1).map(([x,y],i)=>{
      const [u,v]=a[i];
      must((x===u)!==(y===v),'Use orthogonal SCH segments with nonzero length '+JSON.stringify([w.net,u,v,x,y]));
      const line=[u,v,x,y];
      for(const [key,pt] of Object.entries(pins)){
        if(contains(line,pt))must(owner.get(key)===w.net,'Wire on foreign or NC pin '+key+' / '+w.net);
      }
      for(const old of placed)if(old.net!==w.net){
        const [a,b,c,d]=old.line;
        must(!contains(line,[a,b])&&!contains(line,[c,d])&&!contains(old.line,[u,v])&&!contains(old.line,[x,y]),
             'Different nets share a junction: '+old.net+' and '+w.net);
      }
      placed.push({line,net:w.net});
      return line;
    });
  });
}
async function createWires(eda,ids,plan,segments,first=0){
  for(let i=first;i<segments.length;i++){
    await active(eda,ids,ids.page);
    const w=await eda.sch_PrimitiveWire.create(segments[i],plan.wires[i].branch?undefined:plan.wires[i].net);
    must(w,'Wire creation failed '+i);
  }
}
async function inspectSch(eda,ids,root,plan){
  const tab=await openDoc(eda,ids,ids.page);
  const wait=await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:20000});
  must(wait?.ok,'SCH not consistent');
  const placement=await verifiedSchPlacement(eda,ids,plan);
  await verifySchWires(eda,plan,checkedSegments(plan,placement.pins));
  await active(eda,ids,ids.page);
  const drc=await eda.sch_Drc.check(true,false,true);
  await write(eda,root,'sch-drc.json',drc);
  await write(eda,root,'sch-netlist.json',await eda.sch_ManufactureData.getNetlistFile('sch','JLCEDA'));
  const list=await eda.dmt_Board.getAllBoardsInfo();
  const s=list.find(b=>b.uuid===ids.board)?.schematic;
  must(s?.page[0]?.uuid===ids.page && list.filter(b=>b.schematic?.name===s.name).length===1,'Ambiguous schematic name');
  const [minX,maxX,minY,maxY]=plan.view;
  await eda.dmt_EditorControl.zoomToRegion(minX,maxX,minY,maxY,tab);
  const shot=await eda.sch_Document.renderRegion({projectId:ids.project,schematicName:s.name,pageName:s.page[0].name,
    region:{minX,minY,maxX,maxY},width:1600,format:'png'});
  must(shot.ok && shot.value?.size,'SCH render failed: '+JSON.stringify(shot.error));
  await write(eda,root,'sch.png',shot.value);
  const final=await verifiedSchPlacement(eda,ids,plan);
  checkSchPins(final.pins,placement.pins,'during inspection');
  const no_connect=await checkSchNC(eda,ids,plan,final.pins);
  const anchors=await alignSchNames(eda,ids,plan);
  return {drc,no_connect,anchors,overlap:await eda.sch_Document.checkComponentOverlaps(),...final};
}
