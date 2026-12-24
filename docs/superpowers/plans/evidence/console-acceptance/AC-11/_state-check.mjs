import { DatabaseSync } from "node:sqlite";
import fs from "node:fs";
import crypto from "node:crypto";
const root = "D:/dsh/share_v2";
const evRoot = root + "/docs/superpowers/plans/evidence/console-acceptance";
const out = [];
const L = (s)=>out.push(s);
L("AC-11 data-state after acceptance: " + new Date().toISOString());
const db = new DatabaseSync(root + "/toolkit/storage/test.db", { readOnly: true });
const q = (s,...a)=>db.prepare(s).all(...a);
const tables = q("select name from sqlite_master where type='table' order by name").map(r=>r.name);
L("tables: " + tables.join(","));
L("sessions total: " + q("select count(*) c from sessions")[0].c);
L("session kinds: " + JSON.stringify(q("select kind, count(*) c from sessions group by kind")));
L("max session id: " + q("select max(id) m from sessions")[0].m);
for (const id of [17,11]) {
  L(`session ${id}: ` + JSON.stringify(q("select id from sessions where id=?", id)));
  L(`events ${id}: ` + q("select count(*) c from events where session_id=?", id)[0].c);
  L(`findings ${id}: ` + q("select count(*) c from findings where session_id=?", id)[0].c);
  try { L(`finding_events ${id}: ` + q("select count(*) c from finding_events where finding_id in (select id from findings where session_id=?)", id)[0].c); } catch(e) { L("finding_events q err " + e.message); }
}
L("anomaly stats test-kind: " + JSON.stringify(q("select s.status, count(distinct s.id) c from sessions s where s.kind='test' group by s.status")));
db.close();
const vision = fs.readFileSync(root + "/toolkit/storage/vision.json");
L("vision.json bytes: " + vision.length + "; sha256: " + crypto.createHash("sha256").update(vision).digest("hex"));
let vj = {}; try { vj = JSON.parse(vision.toString("utf8")); } catch {}
L("vision fields: base_url=" + JSON.stringify(vj.base_url||vj.baseUrl||null) + " model=" + JSON.stringify(vj.model||null) + " api_key_len=" + ((vj.api_key||vj.apiKey||"")+"").length);
const demo = root + "/toolkit/assets/cases/com.accept.demo";
L("com.accept.demo exists: " + fs.existsSync(demo) + (fs.existsSync(demo) ? "; entries: " + JSON.stringify(fs.readdirSync(demo)) : ""));
const casesDir = root + "/toolkit/assets/cases";
function walk(d){ let r=[]; for(const e of fs.readdirSync(d,{withFileTypes:true})){ const p=d+"/"+e.name; if(e.isDirectory()) r=r.concat(walk(p)); else r.push(p);} return r; }
const all = walk(casesDir);
L("cases md files total: " + all.filter(f=>f.endsWith(".md")).length + " (top-dir com.accept.demo files: " + all.filter(f=>f.includes("com.accept.demo")).length + ")");
L("cases md files outside com.zui.calendar: " + JSON.stringify(all.filter(f=>f.endsWith(".md") && !f.includes("/com.zui.calendar/")).map(f=>f.slice(casesDir.length+1))));
const know = fs.readdirSync(root + "/toolkit/assets/knowledge");
L("knowledge files: " + JSON.stringify(know));
const rh = root + "/toolkit/storage/run_history";
const runs = fs.readdirSync(rh,{withFileTypes:true}).filter(e=>e.isDirectory()).map(e=>e.name);
L("run_history dirs: " + runs.length);
for (const r of ["c06d0c92-0a15-44f0-9678-c88f3b55e8f3","9b68f302-b50d-4af2-8216-a816b34e23df"]) {
  const hits = runs.filter(n=>n.startsWith(r.slice(0,8)));
  for (const h of hits) {
    const p = rh + "/" + h;
    let files = []; function w2(d,rel){ for(const e of fs.readdirSync(d,{withFileTypes:true})){ const q2=d+"/"+e.name; if(e.isDirectory()) w2(q2, rel+e.name+"/"); else files.push(rel+e.name+" ("+fs.statSync(q2).size+")"); } }
    w2(p, "");
    L(`run ${h} files(${files.length}): ` + files.join(", "));
  }
  if (!hits.length) L("run prefix not found: " + r);
}
L("AC evidence dirs:");
for (const d of fs.readdirSync(evRoot,{withFileTypes:true}).filter(e=>e.isDirectory()).sort((a,b)=>a.name.localeCompare(b.name))) {
  const fsx = fs.readdirSync(evRoot + "/" + d.name);
  L(`  ${d.name}: ${fsx.length} files`);
}
fs.writeFileSync(evRoot + "/AC-11/06-data-state-after.txt", out.join("\n")+"\n");
console.log(out.join("\n"));
