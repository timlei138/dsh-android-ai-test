"""探针B：勾齐清单但条2最新卡是 missing → finish PASS 的拒收文案（覆盖门）。"""
from via_lib import CASE_A, cli, frame, kill_running, q, start_case

kill_running()
sid, h, _ = start_case("覆盖门探针", CASE_A)
frame(sid, "f1")
cli("facts", "--handle", h, "--expect-id", "1", "--observed", "看到入口")
cli("facts", "--handle", h, "--expect-id", "2", "--missing", "--note", "没验到")
print("check1:", cli("check", "--handle", h, "--expect-id", "1", "--status", "PASS", "--actual", "看到入口")["rc"])
frame(sid, "f2")
r2 = cli("check", "--handle", h, "--expect-id", "2", "--status", "PASS", "--actual", "页面无广告弹窗")
print("check2 rc=", r2["rc"], "out=", r2["out"])
r = cli("finish", "--handle", h, "--status", "PASS", "--summary", "想封包")
print("rc=", r["rc"])
print("out=", r["out"])
