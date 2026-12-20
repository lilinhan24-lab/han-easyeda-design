// Only for the dedicated new-project session and a fresh output directory.
// JLCEDA Pro 4.1.128: doc api PCB_Drc, PCB_Document, PCB_ManufactureData, SYS_FileSystem.
async function exportBoard(eda, root, ids) {
  const editor = eda.dmt_EditorControl, fs = eda.sys_FileSystem;
  const board = eda.pcb_Document, fab = eda.pcb_ManufactureData;
  const files = [], issues = [];
  const check = (ok, message) => { if (!ok) throw new Error(message); };
  const count = x => Number.isSafeInteger(x) && x >= 0;
  const describe = e => [e?.code, e?.message || (typeof e === 'object' ? JSON.stringify(e) : String(e))]
    .filter(Boolean).join(' ');
  check(typeof root === 'string' && /^[A-Za-z]:\/(?:[^\\/:*?"<>|]+\/)+$/.test(root) &&
        !root.split('/').some(s => s === '.' || s === '..'), 'Expected absolute output directory with trailing /');
  check(ids?.project && ids?.pcb, 'Missing new project or PCB UUID');
  async function project() {
    check((await eda.dmt_Project.getCurrentProjectInfo())?.uuid === ids.project, 'Export project changed');
  }
  async function focused(tab) {
    await project();
    const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    check(doc?.uuid === ids.pcb && doc.tabId === tab && Number(doc.documentType) === 3 &&
          (!doc.parentProjectUuid || doc.parentProjectUuid === ids.project), 'Export PCB focus changed');
  }
  async function openPCB() {
    const tab = await editor.openDocument(ids.pcb);
    check(tab && await editor.waitForDocumentReady(tab, 30000), 'Export PCB not ready');
    await focused(tab);
    return tab;
  }
  await project();
  const initial = await openPCB();
  check(await board.save(), 'PCB save failed; leaving tab open');
  await focused(initial);
  check(await editor.closeDocument(initial), 'Cannot close saved test PCB');
  const tab = await openPCB();
  const rebuilt = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
  check(Array.isArray(rebuilt), 'Copper rebuild did not return a result');
  await focused(tab);
  check(await board.save(), 'Cannot save rebuilt PCB');

  let drc = null, drcCount = null, failedItems = null, lines = null;
  await focused(tab);
  try {
    drc = await eda.pcb_Drc.checkDetailed({includeGroups: true});
    check(count(drc?.totalCount) && count(drc.failedItems) && Array.isArray(drc.violations) &&
          drc.violations.length === drc.totalCount && Array.isArray(drc.groups) && drc.groups.length,
          'Incomplete DRC counts, violations or groups');
    drcCount = drc.totalCount;
    failedItems = drc.failedItems;
    if (drc.state !== 'passed' || drcCount || failedItems)
      issues.push('DRC: state=' + drc.state + ', violations=' + drcCount + ', failedItems=' + failedItems);
  } catch (e) {
    // checkDetailed may throw INCOMPLETE_RESULT. Never substitute cached results or a zero count.
    issues.push('DRC: ' + describe(e));
  }
  await focused(tab);
  try {
    const items = [], cursors = new Set();
    let cursor, total;
    do {
      const page = await board.getRatlines(cursor ? {cursor} : {});
      check(Array.isArray(page?.items) && typeof page.hasMore === 'boolean', 'Invalid ratline page');
      if (page.total !== undefined) {
        check(count(page.total) && (total === undefined || page.total === total), 'Inconsistent ratline total');
        total = page.total;
      }
      items.push(...page.items);
      if (!page.hasMore) break;
      cursor = page.nextCursor;
      check(page.items.length && typeof cursor === 'string' && cursor && !cursors.has(cursor),
            'Missing or repeated ratline cursor');
      cursors.add(cursor);
    } while (true);
    check(total === undefined || items.length === total, 'Incomplete ratline list');
    lines = {items, hasMore: false, total: items.length};
    if (items.length) issues.push('Ratlines: ' + items.length);
  } catch (e) {
    issues.push('Ratlines: ' + describe(e));
  }

  async function output(name, generate) {
    await focused(tab);
    try {
      check(!await fs.existsPathInFileSystem(root + name), 'Output already exists');
      const blob = await generate();
      check(blob instanceof Blob && blob.size > 0, 'Missing or empty file data');
      await focused(tab);
      check(await fs.saveFileToFileSystem(root + name, blob), 'Write rejected');
      files.push(name);
    } catch (e) {
      issues.push(name + ': ' + describe(e));
    }
  }
  const json = data => new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'});
  await output('pcb-drc.json', () => json({project: ids.project, pcb: ids.pcb, drc: drc ?? null,
    ratlines: lines, issues}));
  await output('pcb-rules.json', async () => {
    const rules = await eda.pcb_Drc.getCurrentRuleConfiguration();
    check(rules && typeof rules === 'object' && Object.keys(rules).length, 'Missing PCB rules');
    return json(rules);
  });
  await output('pcb-netlist.json', () => fab.getNetlistFile('pcb', 'JLCEDA'));
  await output('board.epro2', () => eda.sys_FileManager.getProjectFile('board', undefined, 'epro2'));
  await output('pcb.png', async () => {
    check(await editor.zoomToAllPrimitives(tab), 'Zoom to PCB failed');
    return editor.getCurrentRenderedAreaImage(tab);
  });
  // Both "csv" APIs return UTF-16LE with a BOM and tab separators in this client.
  await output('bom.csv', () => fab.getBomFile('bom', 'csv'));
  await output('cpl.csv', () => fab.getPickAndPlaceFile('cpl.csv', 'csv', 'mm'));
  await output('gerber.zip', () => fab.getGerberFile('gerber'));
  return {drcCount, failedItems, ratlines: lines?.total ?? null, files, issues};
}
