async function drawPcb(eda, plan, ids, previous) {
  const guard=()=>active(eda,ids,ids.pcb);
  await guard();
  /* EasyEDA Pro 4.1.128, PCB mil. Caller owns active-document identity, import,
     save and DRC. This operation is not atomic. Never replay a partial drawing. */
  const component = eda.pcb_PrimitiveComponent, line = eda.pcb_PrimitiveLine;
  const polyline = eda.pcb_PrimitivePolyline, via = eda.pcb_PrimitiveVia;
  const pour = eda.pcb_PrimitivePour, layerApi = eda.pcb_Layer;
  const {layers, placements, routes = [], vias = [], pours = []} = plan;
  const check = (ok, msg) => { if (!ok) throw new Error("drawPcb: " + msg); };
  const finite = Number.isFinite, positive = x => finite(x) && x > 0;
  const xy = p => Array.isArray(p) && p.length === 2 && p.every(finite);
  const same = (a,b) => a[0] === b[0] && a[1] === b[1];
  const eps = 0.001; /* readback tolerance in mil, not a manufacturing rule */
  const near = (a,b) => finite(a) && finite(b) && Math.abs(a-b) <= eps;
  const netName = n => typeof n === "string" && n.length && n.trim() === n;
  const id = p => p && p.getState_PrimitiveId();
  const copper = l => l === 1 || l === 2 || (layers === 4 && (l === 15 || l === 16));
  const polygon = points => {
    check(Array.isArray(points) && points.length >= 3 && points.every(xy), "polygon XY");
    const ring = points.slice();
    if (!same(ring[0], ring[ring.length-1])) ring.push(ring[0]);
    let area = 0;
    for (let i=1; i<ring.length; i++) {
      const a=ring[i-1], b=ring[i];
      check(!same(a,b), "zero polygon edge");
      area += a[0]*b[1] - a[1]*b[0];
    }
    check(finite(area) && area !== 0, "degenerate polygon");
    const result = eda.pcb_MathPolygon.createPolygon([...ring[0], "L", ...ring.slice(1).flat()]);
    check(result, "invalid polygon source");
    return result;
  };
  check(layers === 2 || layers === 4, "expected 2 or 4 layers");
  check(placements && typeof placements === "object" && !Array.isArray(placements), "placements");
  check([routes,vias,pours].every(Array.isArray), "routes/vias/pours must be lists");
  check(plan.outlineWidth === undefined || positive(plan.outlineWidth), "outlineWidth");
  const placeOnly = plan.placementsOnly === true;
  check(!placeOnly || !(routes.length || vias.length || pours.length), "placementsOnly with routing");
  if (!placeOnly && layers===2)
    check([1,2].every(layer=>pours.some(p=>p.layer===layer)), "Two-layer board needs top and bottom pours");
  const boundary = placeOnly ? null : polygon(plan.outline);
  for (const r of routes) {
    check(netName(r.net) && copper(r.layer) && positive(r.width) &&
          Array.isArray(r.points) && r.points.length >= 2 &&
          r.points.every(p => xy(p) || netName(p)), "invalid route " + r.net);
  }
  for (const v of vias)
    check(netName(v.net) && xy([v.x,v.y]) && positive(v.hole) &&
          positive(v.diameter) && v.diameter > v.hole, "invalid via " + v.net);
  const regions = pours.map(p => {
    check(netName(p.net) && copper(p.layer), "invalid pour " + p.net);
    return polygon(p.polygon);
  });
  const parts = new Map();
  for (const part of await component.getAll()) {
    const ref = part.getState_Designator();
    check(netName(ref) && !parts.has(ref) && id(part), "missing/duplicate ref " + ref);
    parts.set(ref,part);
  }
  check(parts.size && parts.size === Object.keys(placements).length,
        "placement set must match imported refs " + [...parts.keys()].join(","));
  for (const [ref,p] of Object.entries(placements)) {
    check(parts.has(ref) && Array.isArray(p) && p.length === 3 && p.every(finite), "placement " + ref);
    check(!parts.get(ref).getState_PrimitiveLock(), "locked " + ref);
  }
  const drawingLayer = n => [1,2,11].includes(n) || (n >= 15 && n <= 44);
  for (const api of [line, polyline, via, pour]) {
    const existing = await api.getAll();
    check(Array.isArray(existing) && !existing.some(p => api === via || drawingLayer(p.getState_Layer())),
          "expected a clean PCB, found existing outline, copper or via");
  }
  const activeLayers = async () => (await layerApi.getAllLayers()).filter(l =>
    l.layerStatus !== 0 && (l.type === "SIGNAL" || l.type === "PLANE") &&
    (l.id === 1 || l.id === 2 || (l.id >= 15 && l.id <= 44)));
  let enabledLayers = await activeLayers();
  if (previous) {
    check(previous.layers === layers && enabledLayers.length === layers &&
          enabledLayers.every(l => previous.layerIds.includes(l.id)), "Copper layers changed since layout");
  }
  if (!previous && layers === 4 && enabledLayers.length === 2) {
    await guard();
    check(await layerApi.setTheNumberOfCopperLayers(4), "could not add inner layers");
    enabledLayers = await activeLayers();
  }
  check(enabledLayers.length === layers && enabledLayers.every(l => copper(l.id)),
        "unexpected enabled copper layers " + JSON.stringify(enabledLayers.map(l => l.id)));
  for (const r of [...routes,...pours]) {
    const t = enabledLayers.find(l => l.id === r.layer);
    check(t && !t.locked && t.type === "SIGNAL", "locked, missing or negative layer " + r.layer);
  }
  for (const [ref,part] of parts) {
    const [x,y,rotation] = placements[ref];
    if (previous) {
      check(near(part.getState_X(), x) && near(part.getState_Y(), y) &&
            near(part.getState_Rotation(), previous.placements[ref][2]), "Placement changed since layout: " + ref);
    } else {
      await guard();
      check(await component.modify(id(part), {x,y,rotation}), "modify failed " + ref);
    }
  }
  const result = {layers, layerIds:enabledLayers.map(l=>l.id), placements:{}, pads:[],
                  outlineId:null, routes:[], vias:[], pours:[]};
  const byPin = new Map(), nets = new Set();
  for (const [ref,part] of parts) {
    const loaded = await component.get(id(part));
    check(loaded && loaded.getState_Designator() === ref, "cannot reload " + ref);
    const x=loaded.getState_X(), y=loaded.getState_Y(), angle=loaded.getState_Rotation();
    const [px,py,a] = placements[ref];
    check(near(x,px) && near(y,py) && finite(angle) &&
          Math.abs(angle-a-360*Math.round((angle-a)/360)) <= 1e-4, "placement readback " + ref);
    result.placements[ref] = [x,y,angle];
    const pins = await component.getAllPinsByPrimitiveId(id(loaded));
    check(Array.isArray(pins), "cannot read pads " + ref);
    for (const p of pins) {
      const number=String(p.getState_PadNumber() ?? ""), key=ref+"."+number;
      const pin={ref,number,net:p.getState_Net() ?? "",x:p.getState_X(),y:p.getState_Y(),
                 layer:p.getState_Layer(),id:id(p)};
      check(p.getState_ParentComponentPrimitiveId() === id(loaded) && xy([pin.x,pin.y]),
            "invalid pad owner or XY " + key);
      result.pads.push(pin);
      if (pin.net) nets.add(pin.net);
      if (number) byPin.set(key,byPin.has(key) ? null : pin);
    }
  }
  if (previous) {
    const signature=pads=>JSON.stringify(pads.map(p=>[p.ref,p.number,p.net,p.x,p.y,p.layer]).sort());
    check(signature(previous.pads)===signature(result.pads),"Pad mapping changed since layout");
  }
  if (placeOnly) return result;
  for (const r of [...routes,...vias,...pours])
    check(nets.has(r.net), "no imported pad on net " + r.net);
  const segments = [];
  for (const r of routes) {
    const points = r.points.map(p => {
      if (xy(p)) return p;
      const pin = byPin.get(p);
      check(pin, "missing or ambiguous pad " + p);
      check(pin.net === r.net, p+" has net "+pin.net+", expected "+r.net);
      check(pin.layer === 12 || pin.layer === r.layer, "pad layer mismatch " + p);
      return [pin.x,pin.y];
    });
    for (let i=1; i<points.length; i++) {
      check(!same(points[i-1],points[i]), "zero length segment " + r.net);
      segments.push({net:r.net, layer:r.layer, width:r.width, a:points[i-1], b:points[i]});
    }
    result.routes.push({net:r.net,layer:r.layer,width:r.width,points});
  }
  await guard();
  const outline = await polyline.create("",11,boundary,plan.outlineWidth,false);
  result.outlineId = id(outline);
  check(result.outlineId, "outline create failed");
  const outlineRead = await polyline.get(result.outlineId);
  check(outlineRead && outlineRead.getState_Layer() === 11, "outline readback failed");
  result.outlineSource = outlineRead.getState_Polygon().getSource();
  for (const v of vias) {
    await guard();
    const created = await via.create(v.net,v.x,v.y,v.hole,v.diameter,0);
    check(id(created), "via create " + v.net);
    const vv = await via.get(id(created));
    check(vv && vv.getState_Net() === v.net && near(vv.getState_X(),v.x) && near(vv.getState_Y(),v.y) &&
          near(vv.getState_HoleDiameter(),v.hole) && near(vv.getState_Diameter(),v.diameter) &&
          vv.getState_ViaType() === 0, "via readback " + v.net);
    result.vias.push(id(vv));
  }
  for (const r of segments) {
    await guard();
    check(await line.create(r.net,r.layer,...r.a,...r.b,r.width,false), "line create " + r.net);
  }
  /* Native splitting can create more lines than requested. Compare line coverage
     in both directions, preserving net, layer, width and actual board geometry. */
  const actual = (await line.getAll()).filter(p => copper(p.getState_Layer())).map(p => ({
    net:p.getState_Net(), layer:p.getState_Layer(), width:p.getState_LineWidth(),
    a:[p.getState_StartX(),p.getState_StartY()], b:[p.getState_EndX(),p.getState_EndY()]
  }));
  function covered(r, candidates) {
    const [x,y]=r.a, dx=r.b[0]-x, dy=r.b[1]-y, len=Math.hypot(dx,dy);
    if (!(len>0)) return false;
    const project = p => ((p[0]-x)*dx+(p[1]-y)*dy)/len;
    const inline = p => Math.abs((p[0]-x)*dy-(p[1]-y)*dx) <= eps*len;
    const spans = [];
    for (const q of candidates) {
      if (r.net!==q.net || r.layer!==q.layer || !near(r.width,q.width) || !inline(q.a) || !inline(q.b)) continue;
      const u=project(q.a), v=project(q.b);
      spans.push([Math.min(u,v),Math.max(u,v)]);
    }
    let end=0;
    for (const [lo,hi] of spans.sort((a,b)=>a[0]-b[0])) {
      if (lo>end+eps) break;
      if (hi<=end) continue;
      end=hi;
      if (end>=len-eps) return true;
    }
    return false;
  }
  for (const r of segments) check(covered(r,actual), "missing copper " + JSON.stringify(r));
  for (const q of actual) check(covered(q,segments), "unexpected copper " + JSON.stringify(q));
  result.lineCount = actual.length;
  for (let i=0;i<pours.length;i++) {
    const p=pours[i];
    await guard();
    const created=await pour.create(p.net,p.layer,regions[i],"solid",false);
    check(id(created), "pour create " + p.net);
    result.pours.push({id:id(created),net:p.net,layer:p.layer});
  }
  for (const p of result.pours) {
    const shape=await pour.get(p.id);
    check(shape && shape.getState_Net()===p.net && shape.getState_Layer()===p.layer,
          "pour readback " + p.net);
    p.priority=shape.getState_PourPriority();
    p.lineWidth=shape.getState_LineWidth();
    await guard();
    const filled=await shape.rebuildCopperRegion();
    check(filled && filled.getState_PourPrimitiveId()===p.id, "missing rebuilt copper " + p.net);
    p.fillCount=filled.getState_PourFills().length;
    check(p.fillCount>0, "empty rebuilt copper " + p.net);
  }
  return result;
}

async function placeDesignators(eda,ids,spec){
  const api=eda.pcb_PrimitiveAttribute;
  const all=(await api.getAll()).filter(p=>p.getState_Key()==='Designator');
  const names=Object.keys(spec);
  must(names.length===all.length && names.every(n=>all.filter(p=>p.getState_Value()===n).length===1),
       'Missing or duplicate reference attribute');
  for(const a of all)must(a.getState_Layer()===3 && a.getState_ValueVisible() && !a.getState_PrimitiveLock(),
                         'Only unlocked visible top designators are supported');
  const got={};
  for(const attr of all){
    const ref=attr.getState_Value(), p=spec[ref], key=attr.getState_PrimitiveId();
    await active(eda,ids,ids.pcb);
    await api.modify(key,{x:p.x,y:p.y,fontSize:p.size,lineWidth:p.stroke,alignMode:5,rotation:0});
    const a=await api.get(key);
    must(a && a.getState_Value()===ref && a.getState_ParentPrimitiveId()===attr.getState_ParentPrimitiveId() &&
         a.getState_AlignMode()===5 && a.getState_Rotation()===0 &&
         Math.abs(a.getState_X()-p.x)<0.001 && Math.abs(a.getState_Y()-p.y)<0.001 &&
         a.getState_FontSize()===p.size && a.getState_LineWidth()===p.stroke,'Designator readback '+ref);
    got[ref]=key;
  }
  return got;
}

async function labelBoard(eda,ids,labels){
  const result=[];
  const existing=await eda.pcb_PrimitiveString.getAll();
  must(!existing.some(t=>t.getState_Layer()===3 && labels.some(p=>p.text===t.getState_Text())),'Top marking already present');
  for(const p of labels){
    await active(eda,ids,ids.pcb);
    const t=await eda.pcb_PrimitiveString.create(3,p.x,p.y,p.text,'default',p.size,p.stroke,5,0,false,0,false,false);
    must(t?.getState_Text()===p.text && t.getState_Layer()===3,'Silk readback failed '+p.text);
    result.push(t.getState_PrimitiveId());
  }
  return result;
}
async function renderPcb(eda,ids,layout,previous){
 if(layout.layers===2)must([1,2].every(layer=>layout.pours?.some(p=>p.layer===layer)),
                           'Two-layer board needs top and bottom pours');
 const t=await openDoc(eda,ids,ids.pcb);
 const result=await drawPcb(eda,layout,ids,previous);
 await active(eda,ids,ids.pcb);
 if(layout.designators)result.designators=await placeDesignators(eda,ids,layout.designators);
 if(layout.labels?.length)result.labels=await labelBoard(eda,ids,layout.labels);
 await active(eda,ids,ids.pcb);
 must(await eda.pcb_Document.save(),'Save PCB failed');
 await eda.dmt_EditorControl.zoomToAllPrimitives(t);
 return result;
}
