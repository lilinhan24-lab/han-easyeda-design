// Load in the PCB CLI session. First persist the read-only plan, then apply or restore it.
// No editor save, tab switch, DRC, geometry write or change to ratline calculation.
async function routingView(eda, ids, options = {}) {
  const L = eda.pcb_Layer, N = eda.pcb_Net, D = eda.pcb_Document;
  const check = (ok, why) => { if (!ok) throw Error("routingView: " + why); };
  const text = s => typeof s === "string" && !!s.trim();
  const object = v => v && typeof v === "object" && !Array.isArray(v);
  const equal = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  const color = (v,n) => Array.isArray(v) && v.length === n &&
    Array.from(v).every(x => Number.isInteger(x) && x >= 0 && x <= 255);
  check(text(ids?.project) && text(ids.pcb), "missing project/PCB UUID");
  check(object(options) && Object.keys(options).length <= 1, "choose colors, apply or restore");
  const action = Object.keys(options)[0] ?? "colors";
  check(["colors","apply","restore"].includes(action), "unknown operation");
  const preview = action === "colors", restore = action === "restore";
  let tab;
  async function guard() {
    const p = await eda.dmt_Project.getCurrentProjectInfo();
    const d = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    check(p?.uuid === ids.project && d?.parentProjectUuid === ids.project &&
          d.uuid === ids.pcb && d.tabId && (!tab || d.tabId === tab), "project or PCB focus changed");
    tab = d.tabId;
  }
  async function visibility() {
    const all = await L.getAllLayers();
    const rat = all.filter(x => x.name === "Ratline Layer" || x.id === 57);
    check(rat.length === 1 && rat[0].id === 57 && rat[0].name === "Ratline Layer" &&
          [1,2].includes(rat[0].layerStatus), "unexpected ratline layer, verify client version");
    const other = all.filter(x => x.id !== 57).map(x => [x.id,x.layerStatus]).sort((a,b)=>a[0]-b[0]);
    return {status:rat[0].layerStatus,other};
  }
  async function count() {
    check(await D.getCalculatingRatlineStatus() === "active", "ratline calculation not active");
    const total = (await D.getRatlines())?.total;
    check(Number.isSafeInteger(total) && total >= 0, "missing ratline count");
    return total;
  }
  async function read(net) {
    const v = await N.getNetColor(net);
    if (v === null) return null;
    const rgba = [v?.r,v?.g,v?.b,v?.alpha];
    check(color(rgba,4), "unknown color for " + net);
    return rgba;
  }

  await guard();
  const view = await visibility(), total = await count();
  let plan = options[action];
  if (preview) {
    const colors = options.colors === undefined ? {} : options.colors;
    check(object(colors), "supply an exact net-to-RGB map");
    const nets = Object.entries(colors).map(([net,rgb]) => {
      check(color(rgb,3), "invalid RGB for " + net);
      return {net,rgb};
    });
    plan = {version:1,project:ids.project,pcb:ids.pcb,layerStatus:view.status,total,nets};
  }
  check(plan?.version === 1 && plan.project === ids.project && plan.pcb === ids.pcb &&
        [1,2].includes(plan.layerStatus) && Number.isSafeInteger(plan.total) && plan.total >= 0 &&
        Array.isArray(plan.nets), "bad or foreign plan");
  const names = plan.nets.length ? await N.getAllNetsName() : [];
  const seen = new Set();
  const target = row => restore ? row.before : [...row.rgb,255];
  function compatible(row, current) {
    check(equal(current,row.before) || equal(current,[...row.rgb,255]), "color drift on " + row.net);
  }
  // Verify the whole selection before the first write, then each live value before changing it.
  for (const row of plan.nets) {
    check(text(row?.net) && Array.isArray(names) && names.includes(row.net) && !seen.has(row.net) &&
          color(row.rgb,3), "unknown or repeated net or bad RGB: " + row?.net);
    seen.add(row.net);
    const current = await read(row.net);
    if (preview) row.before = current;
    check(row.before === null || color(row.before,4), "bad original RGBA for " + row.net);
    compatible(row,current);
  }
  await guard();
  if (preview) return plan;

  const status = restore ? plan.layerStatus : 2;
  if (view.status !== status) {
    await guard();
    const ok = status === 2 ? await L.setLayerInvisible(57,false) : await L.setLayerVisible(57,false);
    check(ok && (await visibility()).status === status, "layer visibility failed");
  }
  for (const row of plan.nets) {
    const current = await read(row.net), value = target(row);
    compatible(row,current);
    if (equal(current,value)) continue;
    const rgba = value === null ? null : {r:value[0],g:value[1],b:value[2],alpha:value[3]};
    await guard();
    check(await N.setNetColor(row.net,rgba), "color write failed: " + row.net);
    check(equal(await read(row.net),value), "color readback failed: " + row.net);
  }
  await guard();
  const after = await visibility(), remaining = await count();
  check(after.status === status && equal(view.other,after.other), "layer states changed");
  check(remaining === total, "ratline count changed during view edit, recheck connectivity");
  const colors = [];
  for (const row of plan.nets) {
    const rgba = await read(row.net);
    check(equal(rgba,target(row)), "final color drift on " + row.net);
    colors.push({net:row.net,rgba});
  }
  await guard();
  return {action,project:ids.project,pcb:ids.pcb,layerStatus:after.status,
          calculating:"active",totalBefore:total,totalAfter:remaining,colors};
}

// Use for the recording pass only. Do not omit the final electrical audit on an unfinished board.
async function reviewRoutedView(eda, ids, complete, review) {
  if (typeof complete !== "boolean" || typeof review !== "function")
    throw Error("reviewRoutedView: expected explicit completion and review callback");
  const snapshot = await routingView(eda,ids);
  if (!complete || snapshot.total !== 0)
    return {state:"deferred",completed:complete,remaining:snapshot.total};
  return {state:"reviewed",result:await review()};
}
