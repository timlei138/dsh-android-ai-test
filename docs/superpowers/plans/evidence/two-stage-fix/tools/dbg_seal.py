"""探针：复现 AC-01 步骤4 封包失败，打印完整输出。"""
from via_lib import CASE_A, cli, frame, kill_running, q, start_case

kill_running()
sid, h, r0 = start_case("封包探针", CASE_A)
print("sid=", sid, "handle=", h)
frame(sid, "f1")
r = cli("facts", "--handle", h, "--expect-id", "1", "--observed", "看到「清除该课表信息」入口")
print("facts1 rc=", r["rc"], "out=", r["out"][:400])
r = cli("check", "--handle", h, "--status", "PASS", "--expect-id", "1",
        "--actual", "实测：设置页顶部有「清除该课表信息」入口")
print("check1 rc=", r["rc"], "out=", r["out"][:300])
frame(sid, "f2")
r = cli("facts", "--handle", h, "--expect-id", "2", "--observed", "页面无「广告」弹窗")
print("facts2 rc=", r["rc"], "out=", r["out"][:400])
r = cli("check", "--handle", h, "--status", "PASS", "--expect-id", "2",
        "--actual", "实测：全程无「广告」弹窗")
print("check2 rc=", r["rc"], "out=", r["out"][:300])
r = cli("check", "--handle", h, "--status", "PASS", "--expect-id", "1",
        "--actual", "实测：设置页顶部有「清除该课表信息」入口")
print("check1 rc=", r["rc"], "out=", r["out"][:300])
r = cli("check", "--handle", h, "--status", "PASS", "--expect-id", "2",
        "--actual", "实测：全程无「广告」弹窗")
print("check2 rc=", r["rc"], "out=", r["out"][:300])
r = cli("finish", "--handle", h, "--status", "PASS")
print("finish rc=", r["rc"])
print("finish out=", r["out"][:1500])
print("finish stderr tail=", r["out"][-300:])
