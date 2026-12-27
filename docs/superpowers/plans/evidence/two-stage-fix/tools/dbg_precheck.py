"""探针：AC-02.2 覆盖不 ok 时 finish --status PASS 拒收的完整输出。"""
from via_lib import CASE_A, cli, frame, kill_running, q, start_case

kill_running()
sid, h, _ = start_case("封包预检探针", CASE_A)
frame(sid, "f1")
cli("facts", "--handle", h, "--expect-id", "1", "--observed", "看到入口")
cli("facts", "--handle", h, "--expect-id", "2", "--missing", "--note", "没验到")
r = cli("finish", "--handle", h, "--status", "PASS")
print("rc=", r["rc"])
print("out=", r["out"])
