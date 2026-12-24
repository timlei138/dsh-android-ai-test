import { DatabaseSync } from "node:sqlite";
const db = new DatabaseSync("D:/dsh/share_v2/toolkit/storage/test.db", { readOnly: true });
const q=(s,...a)=>db.prepare(s).all(...a);
for (const id of [8,11,40,17,69]) console.log("session", id, JSON.stringify(q("select id,title,kind,status,anomalies,reversal_from from sessions where id=?", id)));
console.log("sessions with anomalies:", JSON.stringify(q("select id, kind, status, anomalies from sessions where anomalies is not null and anomalies not in ('','[]','null') order by id")));
