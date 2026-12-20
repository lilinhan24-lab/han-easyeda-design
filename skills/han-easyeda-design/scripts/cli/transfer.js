async function transfer(eda,ids,root,refs){
  await openDoc(eda,ids,ids.pcb);
  const pc=eda.pcb_PrimitiveComponent;
  must((await pc.getAll()).length===0,'PCB not empty; do not repeat import');
  for(const api of [eda.pcb_PrimitiveLine,eda.pcb_PrimitiveVia,eda.pcb_PrimitivePolyline,eda.pcb_PrimitivePour]){
    must(!(await api.getAll()).length,'Nonempty PCB geometry before import');
  }
  await active(eda,ids,ids.pcb);
  must(await eda.pcb_Document.importChanges(ids.schematic,true),'Transfer failed');
  const end=Date.now()+15000;
  let parts;
  do {
    parts=(await pc.getAll()).map(c=>c.getState_Designator()).sort();
    if(parts.length>=refs.length)break;
    await new Promise(r=>eda.sys_Timer.setTimeoutTimer("read-"+Date.now(),300,r));
  }while(Date.now()<end);
  must(JSON.stringify(parts)===JSON.stringify([...refs].sort()),'Transferred refs '+JSON.stringify(parts));
  await active(eda,ids,ids.pcb);
  must(await eda.pcb_Document.save(),'PCB save failed');
  await write(eda,root,'initial-pcb-netlist.json',await eda.pcb_ManufactureData.getNetlistFile('pcb','JLCEDA'));
  return {refs:parts,ratlines:(await eda.pcb_Document.getRatlines()).total};
}
