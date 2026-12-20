// Read-only EasyEDA Pro library calls. Shared by the catalogue and the native placer.
function libField(field,...values) {
  const data=values.filter(v=>v!==null && v!==undefined && v!=='');
  must(data.every(v=>typeof v==='string' && v===data[0]),'Conflicting library field '+field);
  return data[0];
}
function libIdentity(d) {
  const a=d.otherProperty||d.attributes||{};
  return {
    code:libField('supplier code',d.supplierId,a['Supplier Part']),
    mpn:libField('manufacturer part',d.manufacturerId,a['Manufacturer Part']),
    footprint:libField('footprint',d.footprintName,d.footprint?.name,d.footprint?.displayTitle),
    device:d.uuid,
    symbol:libField('symbol UUID',d.symbolUuid,d.symbol?.uuid,a.Symbol),
    package_id:libField('footprint UUID',d.footprintUuid,d.footprint?.uuid,a.Footprint)
  };
}
function libAttributes(d) {
  const src=d.otherProperty||d.attributes||{};
  return Object.fromEntries(Object.entries(src).filter(([key,v])=>
    typeof v==='string' && !['3D Model','3D Model Title','3D Model Transform','Description','Name'].includes(key)));
}
async function libGeometry(read,expected,field,ref) {
  // Missing library data can be transient. Repeat only this read, never a write.
  let item=await read();
  if(item==null)item=await read();
  must(item?.[field]?.length,'No library '+field+' for '+ref);
  must(!item.uuid||item.uuid===expected,'Changed library geometry UUID for '+ref);
  return item;
}
async function libExact(eda,p) {
  const hits=await eda.lib_Device.search(p.code,undefined,undefined,undefined,80,1);
  const matches=hits.filter(d=>{
    if((d.otherProperty?.['Supplier Part']||d.supplierId)!==p.code)return false;
    const id=libIdentity(d);
    return id.code===p.code && id.mpn===p.mpn && id.footprint===p.footprint && (!p.device || id.device===p.device);
  });
  must(matches.length===1,'Library match count for '+p.ref+': '+matches.length);
  const device=matches[0], id=libIdentity(device);
  const slib=device.symbol?.libraryUuid||device.libraryUuid;
  const flib=device.footprint?.libraryUuid||device.libraryUuid;
  must(id.symbol && id.package_id && id.device && slib && flib,'Missing library identity '+p.ref);
  const symbol=await libGeometry(()=>eda.lib_Symbol.getGeometry(id.symbol,slib,p.subPart),id.symbol,'pins',p.ref);
  return {device,id,slib,flib,symbol};
}
async function libArtwork(eda,id,slib,subPart) {
  // Read simple esym strokes only. Never embed markup, commands or client metadata.
  const source=await eda.lib_Symbol.getDocumentSource?.(id.symbol,slib);
  if(!source)return null;
  const strokes=[],pins=[],parts=[];
  let verified=false;
  for(const line of source.split('\n')){
    const sep=line.indexOf('||');
    if(sep<0)continue;
    const h=JSON.parse(line.slice(0,sep)), t=h.type;
    if(t==='ATTR'||t==='ELE_PLACEHOLDER')continue;
    const v=JSON.parse(line.slice(sep+2,line.lastIndexOf('}')+1));
    if(t==='DOCHEAD'){verified=(v.uuid===id.symbol); continue;}
    if(t==='CANVAS'){if(v.originX||v.originY)return null;continue;}
    if(t==='PART'){parts.push(h.id);continue;}
    if(subPart && v.partId!==subPart)continue;
    if(t==='PIN'){
      if(v.display===false || (v.pinShape && v.pinShape!=='NONE'))return null;
      pins.push([v.x,-v.y]);
    }else if(v.rotation)return null;
    else if(t==='RECT'){
      const {dotX1:x,dotY1:y,dotX2:u,dotY2:w}=v;
      strokes.push({path:[[x,-y],[u,-y],[u,-w],[x,-w]],closed:true});
    }else if(t==='POLY')strokes.push({path:v.points.map(p=>[p.x,-p.y]),closed:!!v.closed});
    else if(t==='ELLIPSE'||t==='CIRCLE')
      strokes.push({ellipse:[v.centerX,-v.centerY,Math.abs(v.radiusX??v.radius),Math.abs(v.radiusY??v.radius)]});
    else return null;
  }
  if(!verified || (subPart?!parts.includes(subPart):parts.length!==1) || !strokes.length)return null;
  return {strokes,pins};
}
async function libInspect(eda,parts) {
  const records=[];
  for(const p of parts) {
    try {
      const {device,id,slib,flib,symbol}=await libExact(eda,p);
      const f=await libGeometry(()=>eda.lib_Footprint.getGeometry(id.package_id,flib),id.package_id,'pads',p.ref);
      let artwork=null;
      try {artwork=await libArtwork(eda,id,slib,p.subPart);}catch(_){/* optional preview unavailable */}
      records.push({ref:p.ref,id,attributes:libAttributes(device),slib,flib,s:symbol,f,artwork});
    } catch(err) {
      records.push({ref:p.ref,error:String(err?.message||err).slice(0,300)});
    }
  }
  return records;
}
async function libFind(eda,queries) {
  const groups=await eda.lib_Device.batchSearchDevices({uid:'lcsc',queries});
  return groups.map(g=>({wd:g.wd,total:g.total,devices:g.devices.map(d=>{
    try {return {id:libIdentity(d),attributes:libAttributes(d)};}
    catch(err){return {error:String(err?.message||err).slice(0,300)};}
  })}));
}
