import json, subprocess, sys, os

os.environ['PYTHONIOENCODING'] = 'utf-8'
ROOT = r'D:\dsh\share_v2\docs\superpowers\plans\evidence\two-stage-acceptance\cli-root'
ENV = dict(os.environ)
ENV['ANDROID_TEST_STORAGE'] = ROOT
ENV['ANDROID_TEST_RECORD'] = ROOT
ENV['PYTHONIOENCODING'] = 'utf-8'
r = subprocess.run([sys.executable, r'D:\dsh\share_v2\toolkit\tools\session.py', 'report'],
                   capture_output=True, text=True, encoding='utf-8',
                   cwd=r'D:\dsh\share_v2\toolkit\tools', env=ENV)
txt = (r.stdout or '').strip()
try:
    data = json.loads(txt)
except Exception:
    dec = json.JSONDecoder()
    data = None
    i = 0
    last = None
    while i < len(txt):
        try:
            obj, end = dec.raw_decode(txt, i)
            last = obj
            i = end
            while i < len(txt) and txt[i] in ' \r\n\t':
                i += 1
        except Exception:
            break
    data = last
rows = data if isinstance(data, list) else (data.get('sessions') or data.get('items') or [])
print('list rows:', len(rows))
if rows:
    row = rows[-1]
    print('row keys:', sorted(row.keys()))
    print('has findings:', 'findings' in row, '| has facts:', 'facts' in row,
          '| has coverage:', 'coverage' in row, '| has facts_summary:', 'facts_summary' in row,
          '| has source_counts:', 'source_counts' in row)
    fs = row.get('findings')
    if fs:
        print('finding[0] keys:', sorted(fs[0].keys()))
        print('finding[0] note/verdict_source:', fs[0].get('note'), fs[0].get('verdict_source'))
