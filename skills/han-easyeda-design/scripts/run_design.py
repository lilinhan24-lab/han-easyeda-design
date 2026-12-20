"""Execute a reviewed native EasyEDA Pro drawing plan. Dry-run unless --apply."""
import argparse
import json
import shutil
import subprocess
import sys
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile, BadZipFile

import check_schematic as sch
import check_transfer
import check_assembly
import functional_links
import sheet_review
import csv
from design_plan import validate, check_copper

JS = Path(__file__).resolve().parent / "cli"
STAGES = ["place", "wire", "inspect", "transfer", "layout", "draw", "export"]


def ensure(ok, why):
    if not ok:
        raise ValueError(why)


def dump(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)


def load(path):
    return sch.read_json(path)[0]


def hash_file(path):
    return sha256(path.read_bytes()).hexdigest()


def invoke_cli(exe, *args, source=None):
    p = subprocess.run([exe, *args], capture_output=True, timeout=165,
                       input=source.encode("utf-8") if source else None)
    try:
        response = json.loads(p.stdout.decode("utf-8-sig"))
    except (ValueError, UnicodeError) as err:
        raise ValueError("No valid CLI response. Inspect the editor before retrying. " +
                         p.stderr.decode("utf-8", errors="replace")[:550]) from err
    ensure(not p.returncode and response.get("ok") is True and response.get("value") is not None,
           str(response.get("error", "CLI returned no result"))[:1400])
    return response["value"]


def js(exe, session, folder, stage, code, modules=(), ids=None, plan=None):
    lines = [(JS / (m + ".js")).read_text(encoding="utf-8") for m in ("project", *modules)]
    if ids:
        payload = {"ids": ids, "plan": plan, "root": folder.as_posix() + "/"}
        lines += ["const {ids,plan,root}=" + json.dumps(payload, allow_nan=False) + ";",
                  "await treeGuard(eda,ids);"]
    # A sent command may still be running after a timeout. Never blindly replay it.
    command = "\n".join([*lines, code])
    dump(folder / (stage + ".sent.json"), {"session": session, "stage": stage,
                                          "source_sha256": sha256(command.encode()).hexdigest()})
    print("CLI", stage, flush=True)
    result = invoke_cli(exe, "invoke", "--session", session, "--timeout", "140000",
                        "--code-file", "-", source=command)
    ensure(isinstance(result, dict), stage + " returned no structured receipt")
    dump(folder / (stage + ".json"), result)
    return result


def inspect_netlist(doc, plan, project):
    ensure(doc.get("projectId") == project, "Wrong netlist project")
    props, pins, nets = sch.index_netlist(doc, allow_no_nets=True)
    ensure(set(props) == {p["ref"] for p in plan["parts"]}, "Part list changed")
    for p in plan["parts"]:
        for key, field in (("Supplier Part","code"), ("Manufacturer Part","mpn"), ("FootprintName","footprint")):
            ensure(props[p["ref"]].get(key) == p[field], f"{p['ref']} {key} does not match the plan")
    for net, group in plan["rules"].get("groups", {}).items():
        ensure(all(pins.get(ep) == net for ep in group["required"]), f"Unexpected actual net name or pin: {net}")


def electrical_pcb(folder, doc, plan, ids, prefix, *, persist=True):
    expected = plan["pcb"].get("mechanical_npth", {})
    clean, blank = check_transfer.pcb_electrical(doc)
    ensure(sorted(expected)==blank, f"Unnumbered pads on {blank}, expected {sorted(expected)}. "
           "Review the footprint and declare only verified NPTH counts in pcb.mechanical_npth")
    if expected:
        report = check_transfer.check_mechanical((folder/(prefix+"board.epro2")).read_bytes(),ids,expected,pcb=doc)
        if persist: dump(folder/(prefix+"mechanical-check.json"), report)
    return clean


def compare(folder, plan, ids, initial, *, persist=True):
    prefix = "initial-" if initial else ""
    pcb = load(folder / (prefix + "pcb-netlist.json"))
    ref = load(folder / "sch-netlist.json")
    result = check_transfer.check(ref, pcb)
    if persist: dump(folder / (prefix+"transfer-check.json"), result)
    ensure(not result["differences"], "SCH / PCB differences: see transfer-check")
    inspect_netlist(electrical_pcb(folder,pcb,plan,ids,prefix,persist=persist), plan, ids["project"])
    # Non-value parts may be identified by code, MPN and footprint. Still disclose blank Value.
    by_ref = {p["ref"]: p for p in plan["parts"]}
    for note in result["review"]:
        if note["issue"] == "unnumbered_empty_pads":
            # The original review remains in both receipts, linked to separate source evidence.
            ensure(note["refs"]==sorted(plan["pcb"]["mechanical_npth"]), "Unverified unnumbered pads")
            continue
        ensure(note["issue"] == "unverified_field" and note["field"] == "Value"
               and not note.get("sch") and not note.get("pcb") and note["ref"] in by_ref
               and "Value" not in plan["rules"].get("parts", {}).get(note["ref"], {}),
               f"Review transfer before routing: {note}")
    return result["review"]


def validated_parts(folder, plan, pcb_id=None):
    # These objects are expected in *both raw exports* for this one-variant runner.
    assembly = {"scope":plan["scope"], "source":"Explicit drawing plan, all parts included in both raw exports",
                "groups":[{"refs":[p["ref"]], "mpn":p["mpn"], "include":"both"} for p in plan["parts"]]}
    return check_assembly.check(assembly, (folder/"bom.csv").read_bytes(), (folder/"cpl.csv").read_bytes(),
                                project=(folder/"board.epro2").read_bytes(), pcb_id=pcb_id)


def run_stage(exe, folder, ctx, plan, stage):
    ids, session = ctx["ids"], ctx["session"]
    def call(code,*mods):
        drawing={k:v for k,v in plan.items() if k not in ('sizing','goals','goal_pad_sizes','review')}
        if stage=='place' and (folder/'library-check.json').is_file():
            drawing['expectedLibrary']=load(folder/'library-check.json')['parts']
        return js(exe,session,folder,stage,code,mods,ids,drawing)
    if stage == "place":
        r=call("""await openDoc(eda,ids,ids.pcb);
for (const api of [eda.pcb_PrimitiveComponent,eda.pcb_PrimitiveLine,eda.pcb_PrimitiveVia,eda.pcb_PrimitivePolyline,eda.pcb_PrimitivePour])
    must(!(await api.getAll()).length,'Only a blank PCB may be used');
return await placeSch(eda,ids,plan);""","library","schematic")
        if (folder/'library-check.json').is_file():
            expected=load(folder/'library-check.json')['geometry']['pins']
            ensure(r['pins']==expected,'Placed schematic pins differ from library projection. Stopped before wiring.')
        o=r["overlap"]
        ensure(o["checkedCount"] == len(plan["parts"]) and not o["overlaps"] and not o["uncheckedComponents"],
               "Review placement overlaps or unchecked components")
    elif stage=="wire":
        expected=json.dumps(load(folder/"place.json")["pins"])
        r=call("return await wireSch(eda,ids,plan," + expected + ");","schematic")
        ensure(r["pins"]==load(folder/"place.json")["pins"],"SCH pin positions changed")
    elif stage=="inspect":
        r=call("return await inspectSch(eda,ids,root,plan);","schematic")
        ensure(r["pins"]==load(folder/"place.json")["pins"],"SCH pin positions changed after wiring")
        o=r["overlap"]
        ensure(o["checkedCount"]==len(plan["parts"]) and not o["overlaps"] and not o["uncheckedComponents"],
               "Inspect placement before transfer")
        doc=load(folder/"sch-netlist.json")
        report=sch.check(doc,plan["rules"],pin_inventory=r["pins"])
        dump(folder/"sch-check.json",report)
        geometry=dict(pins=r["pins"])
        if (folder/'library-check.json').is_file():
            projection=load(folder/'library-check.json')['geometry']
            ensure(r["pins"]==projection['pins'],'Schematic pins changed since library check')
            geometry['body_boxes']=projection['body_boxes']
        sheet=sheet_review.review(plan,geometry)
        sheet['body_box_source']='library projection' if 'body_boxes' in geometry else 'unavailable'
        dump(folder/'sheet-review.json',sheet)
        ensure(r["drc"]==[] and not report["failed"],"Review sch-drc.json and sch-check.json before transfer")
        ensure(not report["coverage"]["unasserted_count"],"The plan has unreviewed logical pins")
        inspect_netlist(doc,plan,ids["project"])
    elif stage=="transfer":
        call("""const report=await transfer(eda,ids,root,plan.parts.map(p=>p.ref));
if(Object.keys(plan.pcb.mechanical_npth??{}).length){
  await active(eda,ids,ids.pcb);
  await write(eda,root,'initial-board.epro2',await eda.sys_FileManager.getProjectFile('board',undefined,'epro2'));
  await active(eda,ids,ids.pcb);
}
return report;""","transfer")
        compare(folder,plan,ids,True)
    elif stage=="layout":
        r=call("""const t=await openDoc(eda,ids,ids.pcb);
const result=await drawPcb(eda,{layers:plan.pcb.layers,placements:plan.pcb.placements,placementsOnly:true},ids);
await active(eda,ids,ids.pcb);
must(await eda.pcb_Document.save(),'Layout save failed');
await eda.dmt_EditorControl.zoomToAllPrimitives(t);
return result;""","pcb")
        ensure(r["pads"],"No pads available after placement")
        if "edge_ports" in plan["pcb"]:
            from auto_place import check_edge_ports
            report = check_edge_ports(plan["pcb"]["outline"], r["placements"], plan["pcb"]["edge_ports"])
            dump(folder / "edge-ports.json", report)
    elif stage=="draw":
        measured=load(folder/"layout.json")
        report=check_copper(plan["pcb"],measured)
        if "goals" in plan:
            report["links"]=functional_links.measure(plan,measured,plan["pcb"]["routes"])
        dump(folder/"copper-preflight.json",report)
        previous=json.dumps(measured,allow_nan=False)
        call("return await renderPcb(eda,ids,plan.pcb,"+previous+");","pcb")
    elif stage=="export":
        r=call("return await exportBoard(eda,root,ids);","export")
        return verify_export(folder,plan,ids,r,persist=True)


EXPORT_FILES = {"pcb-drc.json","pcb-rules.json","pcb-netlist.json","board.epro2",
                "pcb.png","bom.csv","cpl.csv","gerber.zip"}


def verify_export(folder, plan, ids, receipt, *, persist):
    """Re-use all file checks offline. Never send editor writes to repair a missing receipt."""
    if receipt is not None:
        ensure(receipt["issues"]==[] and all(type(receipt[k]) is int and receipt[k]==0
               for k in ("drcCount","failedItems","ratlines")), "Open export.json for DRC, ratsnest or export issues")
        ensure(len(receipt["files"])==len(EXPORT_FILES) and set(receipt["files"])==EXPORT_FILES,
               "Unexpected or repeated export filenames")
    else:
        ensure(not persist,"Missing live export receipt")
    ensure(all((folder/p).is_file() and (folder/p).stat().st_size>0 for p in EXPORT_FILES),"Incomplete exports")
    for filename in ("board.epro2","gerber.zip"):
        with ZipFile(folder/filename) as z:
            ensure(z.namelist() and z.testzip() is None, "Unreadable "+filename)
    notes=compare(folder,plan,ids,False,persist=persist)
    assembly=validated_parts(folder,plan,ids["pcb"])
    from check_build import check_build
    draw=load(folder/"draw.json")
    audit=check_build(folder,ids,plan["pcb"],draw)
    summary={"ids":ids,"review":notes,"geometry":audit["geometry_status"],"build_status":audit["status"],
             "manual_checks":audit["manual_checks"],"assembly":assembly["status"],
             "export_complete":receipt is not None,"production_release":False}
    if "goals" in plan:
        summary["links"]=functional_links.measure(plan,draw,draw["routes"])
    if persist:
        dump(folder/"assembly-check.json",assembly)
        dump(folder/"build-check.json",audit)
        summary["sha256"]={p.name:hash_file(p) for p in folder.iterdir() if p.is_file()}
        dump(folder/"manifest.json",summary)
    else:
        print(json.dumps(dict(summary,assembly_details=assembly,build_details=audit),ensure_ascii=False,allow_nan=False))
    ensure(assembly["status"]=="pass","Review assembly checks")
    if (audit["status"]=="review" and audit["geometry_status"]=="match" and
        audit["manual_checks"]==["confirm_physical_stack_and_return_path"] and
        not audit["review"] and not audit["differences"] and plan["pcb"]["layers"]==4 and
        plan["pcb"].get("reference_check") and audit["gerber"]["pour_check"].get("reference_check")=="screened"):
        if persist:
            print("Export complete. Manual review pending: confirm physical stack and return path.")
    else:
        ensure(audit["status"]=="match","Review saved geometry in build checks")
    ensure(receipt is not None,"Found export files but no export receipt. Inspect the original session.")
    return summary


def recheck_export(folder, plan):
    """Read-only replay for a run_design receipt directory, including after a lost export reply."""
    ids=load(folder/"context.json")["ids"]
    saved="routed-plan.json" if (folder/"routed-plan.json").is_file() else "plan.json"
    ensure(load(folder/saved)==plan,"Use the exact final plan stored with this run")
    manifest=folder/"manifest.json"
    if manifest.is_file():
        evidence=load(manifest)
        ensure(evidence["ids"]==ids,"Manifest identity mismatch")
        extra={"inspect.json","layout.json","auto-config.json","prediction.json","auto-routing.json",
               "copper-preflight.json","routed-plan.json","sizing-check.json","library-check.json","sheet-review.json"}
        tracked={key for key in extra if key in evidence["sha256"] or (folder/key).exists()}
        for key in sorted(EXPORT_FILES|tracked|{saved,"context.json","draw.json","export.json","sch-netlist.json","sch-drc.json"}):
            ensure(evidence["sha256"].get(key)==hash_file(folder/key),"Missing or changed evidence: "+key)
    doc=load(folder/"sch-netlist.json")
    inspect_netlist(doc,plan,ids["project"])
    inspect=folder/"inspect.json"
    if inspect.is_file():
        report=sch.check(doc,plan["rules"],pin_inventory=load(inspect)["pins"])
    else:
        print("No inspect.json: schematic pin inventory not independently verified.",file=sys.stderr)
        report=sch.check(doc,plan["rules"])
    if (folder/"layout.json").is_file():
        check_copper(plan["pcb"],load(folder/"layout.json"))
    ensure(load(folder/"sch-drc.json")==[] and not report["failed"] and not report["coverage"]["unasserted_count"],
           "Schematic DRC, plan or coverage requires review")
    receipt=load(folder/"export.json") if (folder/"export.json").is_file() else None
    return verify_export(folder,plan,ids,receipt,persist=False)


def start(exe,folder,plan,args):
    mode=invoke_cli(exe,"mode","query")
    if args.target:
        target=load(args.target)
        session=target["session"]
        ids={k:target[k] for k in ("project","board","schematic","page","pcb")}
        ensure(all(sch.text(v) for v in ids.values()),"Incomplete target")
        sessions=invoke_cli(exe,"session","list")
        ensure(any(x["status"]=="alive" and x["origin"]=="cli" and x["sessionId"]==session for x in sessions),
               "Expected a live, dedicated CLI window")
    else:
        ensure(args.name and all(c.isascii() and (c.isalnum() or c=="-") for c in args.name),
               "Specify --name using ASCII letters, digits and hyphens")
        session=invoke_cli(exe,"open")["sessionId"]
        dump(folder/"session.json",{"session":session,"mode":mode,"name":args.name})
        online=json.dumps(mode.get("mode")=="ONLINE")
        created=js(exe,session,folder,"create","return await createNew(eda,"+json.dumps(args.name)+","+online+");")
        ensure(sch.text(created.get("project")),"Missing project UUID in create.json")
        ids=js(exe,session,folder,"init","return await prepareNew(eda,"+json.dumps(created["project"])+");")
        ensure(ids["project"]==created["project"],"New project ID changed during initialization")
    ctx={"session":session,"ids":ids,"mode":mode}
    dump(folder/"context.json",ctx)
    return ctx


def resume_layout(exe, folder, plan, version):
    # Only a planned pause immediately after layout is resumable.
    receipt=load(folder/"layout-pause.json")
    required={"client.json","context.json","layout.json","plan.json","inspect.json","sch-netlist.json","initial-pcb-netlist.json"}
    ensure(required <= receipt["sha256"].keys(),"Incomplete layout pause evidence")
    for filename, digest in receipt["sha256"].items():
        ensure(Path(filename).name==filename and hash_file(folder/filename)==digest, "Changed evidence: "+filename)
    ensure(not (folder/"draw.sent.json").exists() and not (folder/"resume.sent.json").exists(),
           "Already attempted to resume. Inspect the live project.")
    old=load(folder/"plan.json")
    ensure(load(folder/"client.json")["version"]==version, "Client changed")
    json_plan=json.loads(json.dumps(plan))
    # A legacy layout may gain checks. Existing checks must survive the pause.
    if "reference_check" not in old["pcb"]:
        json_plan["pcb"].pop("reference_check",None)
    for doc in (old, json_plan):
        for key in ("routes","vias","pours","labels","designators"):
            doc["pcb"].pop(key,None)
    ensure(old==json_plan,"After layout only routes, vias, pours and marking can change")
    ctx=load(folder/"context.json")
    ids=ctx["ids"]
    sessions=invoke_cli(exe,"session","list")
    ensure(any(x["sessionId"]==ctx["session"] and x["status"]=="alive" and x["origin"]=="cli" for x in sessions),
           "Expected original dedicated CLI session")
    js(exe,ctx["session"],folder,"resume","""
await openDoc(eda,ids,ids.page);
const sync=await eda.sch_Document.waitForAllDocsConsistent({timeoutMs:20000});
must(sync?.ok,'Schematic is not synchronized');
const actual=await verifiedSchPlacement(eda,ids,plan);
checkSchPins(actual.pins,plan.inspectedPins,'during layout pause');
await checkSchNC(eda,ids,plan,actual.pins);
await verifySchWires(eda,plan,checkedSegments(plan,actual.pins));
await active(eda,ids,ids.page);
const report=await eda.sch_Drc.check(true,false,true);
must(Array.isArray(report)&&!report.length,'Schematic checks changed');
await write(eda,root,'resume-sch.json',await eda.sch_ManufactureData.getNetlistFile('sch','JLCEDA'));
await openDoc(eda,ids,ids.pcb);
await write(eda,root,'resume-pcb.json',await eda.pcb_ManufactureData.getNetlistFile('pcb','JLCEDA'));
if(Object.keys(plan.mechanical_npth).length){
  await active(eda,ids,ids.pcb);
  await write(eda,root,'resume-board.epro2',await eda.sys_FileManager.getProjectFile('board',undefined,'epro2'));
  await active(eda,ids,ids.pcb);
}
return {rechecked:true};""",modules=("schematic",),ids=ids,
       plan={**{k:plan[k] for k in ("parts", "wires", "sch_grid", "rules") if k in plan},
             "mechanical_npth":old["pcb"].get("mechanical_npth",{}),
             "inspectedPins":load(folder/"inspect.json")["pins"]})
    for name in ("sch","pcb"):
        doc=load(folder/("resume-"+name+".json"))
        before=load(folder/("sch-netlist.json" if name=="sch" else "initial-pcb-netlist.json"))
        ensure(doc.get("components")==before.get("components"), "Recheck changed component data after pause")
        if name=="pcb" and old["pcb"].get("mechanical_npth"):
            doc=electrical_pcb(folder,doc,old,ids,"resume-")
        inspect_netlist(doc,old,ids["project"])
        ensure(not sch.check(doc,old["rules"])["failed"],"Endpoint or part rule changed during pause")
    return ctx


def require_copper_plan(plan):
    board=plan["pcb"]
    # Pours for the same net may legitimately replace explicit traces. Their
    # real connectivity is only known after refill and the ratsnest check.
    planned={o["net"] for k in ("routes","pours") for o in board.get(k,[])}
    missing=set(plan["rules"]["groups"])-planned
    ensure(not missing, f"No route or pour planned for {sorted(missing)}. "
           "Use --until layout before routing, or provide an intent with --auto-config.")


def continue_auto(exe, folder, placed, config, version):
    """Plan from measured pads. On a planning failure the pause is still usable."""
    from plan_board import routing
    try:
        routed,report=routing(placed,config,load(folder/"layout.json"))
        require_copper_plan(routed)
    except (KeyError,TypeError,ValueError,AttributeError,IndexError,OverflowError) as exc:
        raise ValueError("Stopped at layout, no draw sent. Inspect layout.json and the constraints. "
                         "Use --resume-layout with a reviewed routed plan. "+str(exc)) from exc
    # A solver can take time. Use the same live recheck as a manual pause,
    # including component identities, netlists, schematic wires and pad mapping.
    ctx=resume_layout(exe,folder,routed,version)
    dump(folder/"auto-routing.json",report)
    dump(folder/"routed-plan.json",routed)
    return ctx,routed


def main():
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("plan",type=Path)
    a.add_argument("--out",type=Path)
    a.add_argument("--cli",help="path to lceda-pro.exe or easyeda-pro.exe")
    a.add_argument("--auto-config",type=Path,
                   help="place an unplaced intent and trial-route before opening EDA; with --apply route again on measured pads")
    a.add_argument("--goals",type=Path,help="functional pin pairs and optional search for a fresh --auto-config run")
    a.add_argument("--circuits",type=Path,help="check selected values and required pins against proposed circuits")
    a.add_argument("--library",type=Path,help="read a query_library.py --plan receipt before any editor calls")
    group=a.add_mutually_exclusive_group()
    group.add_argument("--name",help="new private project; may create an online project")
    group.add_argument("--target",type=Path,help="explicit empty board in a dedicated CLI session")
    a.add_argument("--apply",action="store_true",help="write to the editor and the new output directory")
    group.add_argument("--resume-layout",action="store_true",help="continue an intentional layout pause")
    group.add_argument("--recheck-export",action="store_true",help="read existing outputs offline, never replay stages")
    a.add_argument("--until",choices=("inspect","layout","export"),default="export",
                   help="inspect stops after schematic readback and DRC, before PCB transfer")
    args=a.parse_args()
    editor_started=False
    try:
        plan=load(args.plan)
        if args.until=='inspect':
            ensure(not (args.auto_config or args.goals or args.resume_layout or args.recheck_export),
                   'Schematic-only review cannot run PCB planning or resume a PCB stage')
        config=None
        library=None
        if args.library:
            ensure(not args.resume_layout and not args.recheck_export,
                   'Use --library only at the start. The saved run retains the evidence.')
            from library_match import preflight,use_footprints
            receipt,library_hash=sch.read_json(args.library)
            library=preflight(plan,receipt,hash_file(args.plan))
            if args.circuits and 'circuits_sha256' in receipt['info']:
                ensure(receipt['info']['circuits_sha256']==hash_file(args.circuits),
                       'Circuit input changed after selecting library candidates. Repeat the selection.')
            print(json.dumps(dict(library_sha256=library_hash,sheet=library['review']['summary'])))
        if args.circuits:
            ensure(not args.resume_layout and not args.recheck_export,
                   "Use --circuits only on a fresh plan. The saved plan retains the checks.")
            from draft_circuit import attach
            plan=attach(plan,load(args.circuits))
            if library:
                from library_match import verify_attributes
                library['attributes_check']=verify_attributes(plan,receipt['records'])
        if args.goals:
            ensure(args.auto_config and "goals" not in plan, "Supply --goals once with --auto-config")
            plan["goals"],goals_hash=sch.read_json(args.goals)
        if args.auto_config:
            ensure(not args.resume_layout and not args.recheck_export,
                   "--auto-config starts from a fresh intent, not a resume or offline export")
            from plan_board import select_trial
            config,config_hash=sch.read_json(args.auto_config)
            if library:
                config=use_footprints(plan,config,library)
            plan,prediction=select_trial(plan,config)
            preview={"config_sha256":config_hash,"prediction_only":prediction}
            if args.goals:
                preview["goals_sha256"]=goals_hash
            print(json.dumps(preview,ensure_ascii=False,allow_nan=False))
            if prediction.get("review_designators") or prediction.get("review_labels"):
                print("Moved parts: review markings against the selected layout. Absolute silk positions are unchanged.",
                      file=sys.stderr)
        sizing=validate(plan,schematic_only=True) if args.until=='inspect' else validate(plan)
        if sizing:
            print(json.dumps({"sizing":sizing},ensure_ascii=False,allow_nan=False))
        if args.recheck_export:
            ensure(args.out and not args.apply and args.until=="export","--recheck-export needs --out without --apply")
            summary=recheck_export(args.out.resolve(),plan)
            return int(summary["build_status"]!="match")
        if not args.apply:
            print("Valid drawing plan. No CLI calls, no files written.")
            if args.until=='inspect':
                print("Schematic only. PCB not evaluated.")
            elif config is not None:
                print("Trial only. No predicted traces will be sent to the editor.")
            elif any(isinstance(p,str) for r in plan["pcb"].get("routes",[]) for p in r["points"]):
                print("Pad-based spans deferred until layout readback. Plan checks do not replace DRC.")
            return 0
        ensure(args.out and (args.name or args.target or args.resume_layout),"--apply needs --out and --name, --target or --resume-layout")
        if args.until=="export" and config is None:
            require_copper_plan(plan)
        exe=args.cli or shutil.which("lceda-pro.exe") or shutil.which("easyeda-pro.exe")
        ensure(exe,"No EasyEDA Pro CLI found")
        folder=args.out.resolve()
        version=subprocess.run([exe,"--help"],capture_output=True,timeout=20,check=True).stdout.decode("utf8").strip().splitlines()[0]
        if args.resume_layout:
            ensure(args.until=="export","Resume must target export")
            editor_started=True
            ctx=resume_layout(exe,folder,plan,version)
            dump(folder/"routed-plan.json",plan)
            stages=STAGES[STAGES.index("draw"):]
        else:
            ensure(not folder.exists() or (folder.is_dir() and not any(folder.iterdir())),"Output folder must be new or empty")
            folder.mkdir(parents=True,exist_ok=True)
            dump(folder/"plan.json",plan)
            if library:
                dump(folder/"library-check.json",dict(receipt,library_sha256=library_hash))
            if sizing:
                dump(folder/"sizing-check.json",sizing)
            if config is not None:
                dump(folder/"auto-config.json",config)
                dump(folder/"prediction.json",preview)
            dump(folder/"client.json",{"version":version,"path":str(exe)})
            editor_started=True
            ctx=start(exe,folder,plan,args)
            stages=STAGES
        for stage in stages:
            run_stage(exe,folder,ctx,plan,stage)
            if stage=="layout" and (args.until=="layout" or config is not None):
                dump(folder/"layout-pause.json",{"sha256":{p.name:hash_file(p) for p in folder.iterdir() if p.is_file()}})
                if args.until!="layout":
                    ctx,plan=continue_auto(exe,folder,plan,config,version)
            if stage==args.until:break
        print("Completed through",args.until,"in",folder,"(design review only)")
        return 0
    except (OSError,csv.Error,ValueError,KeyError,TypeError,IndexError,OverflowError,AttributeError,ImportError,BadZipFile,subprocess.SubprocessError) as err:
        print("Stopped:",err,file=sys.stderr)
        if editor_started:
            print("Check saved receipts and the active document. Do not replay pending writes.",file=sys.stderr)
        elif args.recheck_export:
            print("Read-only export check. No editor calls or writes.",file=sys.stderr)
        else:
            print("Stopped before opening an editor session.",file=sys.stderr)
        return 1

if __name__=="__main__":
    raise SystemExit(main())
