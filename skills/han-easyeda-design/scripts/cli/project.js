// Loaded by run_design.py inside a dedicated editor session.
function must(ok,msg) { if (!ok) throw new Error(msg); }
async function projectGuard(eda,id) {
  const info=await eda.dmt_Project.getCurrentProjectInfo();
  must(id && info?.uuid===id, 'Unexpected current project. No further edits.');
}
async function active(eda,ids,doc) {
  await projectGuard(eda,ids.project);
  const cur=await eda.dmt_SelectControl.getCurrentDocumentInfo();
  must(cur?.uuid===doc, 'Document focus changed: '+JSON.stringify(cur));
}
async function openDoc(eda,ids,doc) {
  await projectGuard(eda,ids.project);
  const editor=eda.dmt_EditorControl;
  const tab=await editor.openDocument(doc);
  must(tab && await editor.waitForDocumentReady(tab,30000),'Document not ready '+doc);
  await active(eda,ids,doc);
  return tab;
}
async function waitBoard(eda,limit) {
  const start=Date.now();
  do {
    const rows=await eda.dmt_Board.getAllBoardsInfo();
    if (rows.length) return rows;
    await new Promise(r=>eda.sys_Timer.setTimeoutTimer('board-'+Date.now(),350,r));
  } while(Date.now()-start<limit);
  return [];
}
async function createNew(eda,name,online=false) {
  must(/^[a-zA-Z0-9-]+$/.test(name),'Project name must be an ASCII slug');
  if (online) {
    // CLI window registration can precede the account context. Poll only reads.
    for (let i=0; i<40; i++) {
      const account=await eda.sys_Environment.getUserInfo();
      if (account?.username) break;
      must(i<39,'Online account not ready. No project creation requested.');
      await new Promise(r=>eda.sys_Timer.setTimeoutTimer('account-'+Date.now(),300,r));
    }
  }
  must(!(await eda.dmt_Project.getCurrentProjectInfo())?.uuid,'Only use an empty CLI session');
  // The friendly title is requested by the user. Let the editor allocate its unique internal name.
  const project=await eda.dmt_Project.createProject(name);
  must(typeof project==='string'&&project.length,'Project creation failed');
  return {project};
}
async function prepareNew(eda,project) {
  must(typeof project==='string'&&project.length,'Missing creation receipt');
  const opened=(await eda.dmt_Project.getCurrentProjectInfo())?.uuid;
  must(!opened || opened===project,'Editor changed after new project creation '+project);
  must(opened===project || await eda.dmt_Project.openProject(project),'New project not open '+project);
  must(await eda.dmt_Project.waitForReady(project,30000),'New project not ready '+project);
  await projectGuard(eda,project);
  // Online 4.1.128 can populate the first board after project readiness.
  let boards=await waitBoard(eda,12000);
  if (!boards.length) {
    await projectGuard(eda,project);
    must(await eda.dmt_Board.createBoard(),'Board creation failed '+project);
    must(await eda.dmt_Project.waitForReady(project,30000),'Board tree not ready '+project);
    boards=await waitBoard(eda,12000);
  }
  const s=boards[0]?.schematic;
  must(boards.length===1 && s?.page?.length===1 && boards[0].pcb?.uuid,'Check generated tree '+JSON.stringify(boards));
  return {project,board:boards[0].uuid,schematic:s.uuid,page:s.page[0].uuid,pcb:boards[0].pcb.uuid};
}
async function write(eda,root,file,data) {
  must(data!==undefined && data!==null,'No data for '+file);
  must(!await eda.sys_FileSystem.existsPathInFileSystem(root+file),'Output already exists: '+file);
  const blob=data instanceof Blob ? data : new Blob([typeof data==='string'?data:JSON.stringify(data,null,2)]);
  must(blob.size && await eda.sys_FileSystem.saveFileToFileSystem(root+file,blob),'Not saved: '+file);
}
async function treeGuard(eda,ids) {
  await projectGuard(eda,ids.project);
  const b=(await eda.dmt_Board.getAllBoardsInfo()).filter(v=>v.uuid===ids.board);
  const s=b[0]?.schematic;
  must(b.length===1 && b[0].uuid===ids.board && b[0].pcb?.uuid===ids.pcb &&
       s?.uuid===ids.schematic && s.page?.length===1 && s.page[0].uuid===ids.page, 'Board mapping changed');
}
