"""探针C：判官提交校验不过的完整拒收输出（rc / stdout JSON / stderr 文案）。"""
import subprocess
import sys

sys.path.insert(0, r"D:\dsh\share_v2\docs\superpowers\plans\evidence\two-stage-fix\tools")
from via_lib import CASE_A, cli, frame, kill_running, start_case

kill_running()
sid, h, _ = start_case("判官校验探针", CASE_A)
frame(sid, "f1")
cli("facts", "--handle", h, "--expect-id", "1", "--observed", "看到入口")
frame(sid, "f2")
cli("facts", "--handle", h, "--expect-id", "2", "--observed", "无广告")
cli("check", "--handle", h, "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")
frame(sid, "f3")
cli("check", "--handle", h, "--expect-id", "2", "--status", "PASS", "--actual", "无广告")
print("seal rc=", cli("finish", "--handle", h, "--status", "PASS", "--summary", "封包")["rc"])

# 坏 verdicts：缺条（只判第1条）
bad = '{"1": {"v": "PASS", "facts": [], "why": ""}}'
cmd = ["python", r"D:\dsh\tmp-via-1ffdea4\toolkit\tools\session.py", "finish",
       "--handle", h, "--judge", "--verdicts", bad, "--status", "PASS"]
p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
print("rc=", p.returncode)
print("STDOUT:", p.stdout[:1500] if p.stdout else "(empty)")
print("STDERR:", p.stderr[:1500] if p.stderr else "(empty)")
