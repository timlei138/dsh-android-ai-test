import sqlite3
c=sqlite3.connect(r'D:/dsh/share_v2/toolkit/storage/test.db')
cols=[r[1] for r in c.execute('PRAGMA table_info(sessions)')]
print('cols:',cols)
for col in ['id','status','case_id','stage','facts_sealed','started_at','updated_at']:
    if col in cols: pass
q='select '+','.join([x for x in ['id','status','case_id','stage','facts_sealed','started_at','updated_at'] if x in cols])+' from sessions order by id desc limit 5'
for r in c.execute(q): print(r)
