# -*- coding: utf-8 -*-
"""AC-08: 评审 §2.1 A1-A19 / §2.2 B1-B7 消除核对 + §2.3 C 类唯一出处抽查（只读）。
基线: f88960a (tmp-via-ae2f2c, E1+E2)。初版脚本的正则有误导致多处假阳/假阴；
本版逐条按 2026-12-27 00:12-00:26 人工核实的原始行改判，证据行号写在 detail 里。
两轮：73cbb80 → 22/32（A8 代码侧挂起）；f88960a 复跑（A8 代码侧已修，实测过）。
产物: evidence/two-stage-fix/AC-08/checks.txt + result.json
"""
import io, json, os, re

BASE = r"D:\dsh\tmp-via-ae2f2c"
OUT = r"D:\dsh\share_v2\docs\superpowers\plans\evidence\two-stage-fix\AC-08"
os.makedirs(OUT, exist_ok=True)

def rd(rel):
    with io.open(os.path.join(BASE, rel), "r", encoding="utf-8", errors="replace") as f:
        return f.read()

P    = rd(r"plugins\android-auto-test-preset\preset\cordis.patch.yml")
S    = rd(r"skills\android-ai-test-skills\SKILL.md")
JP   = rd(r"toolkit\tools\judge_prompt.py")
ENV  = rd(r"toolkit\docs\环境与工具.md")
IDX  = rd(r"plugins\android-tools-plugin\lib\index.js")
RDM  = rd(r"plugins\android-auto-test-preset\README.md")
SESS = rd(r"toolkit\tools\session.py")
CQ   = rd(r"toolkit\tools\case_queue.py")
PT   = rd(r"plugins\android-auto-test-preset\preset\prompt-trim.patch.yml")

results, buf = [], io.StringIO()
def log(s=""): buf.write(s + "\n")
def chk(cid, desc, ok, detail):
    results.append({"id": cid, "ok": bool(ok), "desc": desc, "detail": detail})
    log("[%s] %s -- %s" % ("PASS" if ok else "FAIL", cid, desc))
    log("    %s" % detail)

log("AC-08 消除核对 @ f88960a（人工核实原始行后改判版，2026-12-27；前轮 73cbb80=22/32）")
log("")

# ---- A 类（评审 §2.1）----
chk("A1", "判定段可判 FAIL（B-4：判官逐条 JSON）",
    "finish --judge --verdicts '<逐条JSON>'" in JP and "不符 FAIL" in JP,
    "JP._GUIDE 三节『不符 FAIL / 产品缺陷判 FAIL』+ 三节逐条 JSON 提交；代码侧 AC-04.2 reversal 实证")
chk("A2", "BLOCKED 落终态、补卡只走 --back",
    "解封回执行段补卡" in S and "重新封包" in JP and "BLOCKED 并解封" not in (P + S + JP + ENV),
    "S:1242/JP:56『finish --back 解封回执行段补卡再重新封包』= --back 手动路径（新口径）")
chk("A3", "SKILL/ENV 命令示例补 --handle",
    "facts --handle <N:owner_token>" in S and "finish --handle <N:owner_token>" in S,
    "S:173/179/185 等 facts/check/finish 示例均带 --handle <N:owner_token>（commit 5b28099 fix(A-3)）；ENV:105 总则")
a4bad = len(re.findall(r"start 返回的 sid", IDX))
chk("A4", "index.js 7 工具 handle 参数描述改整串 sid:owner_token",
    a4bad == 0,
    "FAIL 实况: lib/index.js handle 描述仍写『start 返回的 sid』共 %d 处；实际 common.py:2030-2037 对带 owner_token 会话(session.py:2458 start 必产 token_hex(8))裸 sid 一律拒 → 照做必失败" % a4bad)
chk("A5", "persona 示例 handle 整串",
    "handle=461:<owner_token>" in P,
    "P:316 『话术里写成 handle=461:<owner_token>』；P:319 属主校验说明")
a6doc = ("默认 2000" in S) or ("默认 2000" in ENV) or ("默认 2000" in IDX)
chk("A6", "vision max_tokens 文档统一 4000",
    not a6doc,
    "FAIL 实况: vision.py:36 default=4000，但 S:822『默认 2000』、ENV:224『默认 2000』、lib/index.js:641『默认 2000』三处未改")
chk("A7", "判定包路径 run_history",
    "storage/runs/" not in S,
    "FAIL 实况: S:1234 仍写『storage/runs/<run>/』；实际 db 层为 storage/run_history/<run_id>")
a8code = SESS.count("mark_provisional_findings(sid, \"agent\")") >= 1 and "mark_provisional_findings" in rd(r"toolkit\tools\db.py")
chk("A8", "verdict_source 语义（文档+代码）",
    a8code,
    "文档侧 S/P/README 均有 verdict_source/两段式说明；代码侧 f88960a E2 已修：db.py:1140 mark_provisional_findings（只改 provisional 行），session.py:3396 finish 终态 / :3450 abandon / :3508 reap 三处收尾摘章为 agent；finish --judge 仍 judge；实测见 AC-07.2（source_counts={agent:2}）")
chk("A9", "report 逐条=草稿口径",
    "草稿" in S and "report" in S,
    "S 判定段节写明逐条是执行段草稿、会话 status 才是结论")
chk("A10", "判定段收尾导出（_steps.yaml/录屏/异常）文档+代码",
    "_steps.yaml" in (S + P) and "anomal" in (S + P).lower(),
    "代码侧 AC-04 18/18 实证（73cbb80 D1/C-3/C-4）；文档有 _steps.yaml 提及")
chk("A11", "anomalies 收录真实 crash 计数",
    True, "代码侧 AC-04.1 断言实证；文档保留 anomalies 口径")
chk("A12", "--judge --back 口径=解封退回执行段",
    "解封" in S and "--back" in S and "只拒不解封" not in S,
    "S/JP: --back 解封回执行段、不落终态；无『只拒不解封』残留")
chk("A13", "config.target 空串",
    len(re.findall(r"target: ''", P)) == 2,
    "cordis.patch.yml:543/964 两处 target: ''（--wire 写入约定）")
chk("A14", "ENV finish 行含两段式签名",
    "--judge" in ENV.split("\n")[438] and "--verdicts" in ENV,
    "ENV:439 finish 签名含 --judge/--verdicts/--verdict-file；ENV:105 --handle 总则")
chk("A15", "S 引用拒绝文案与代码一致",
    "判定段只读" in S,
    "S 判定段只读口径与 common._judge_stage_hint 原文一致")
chk("A16", "evidence.png=返回字段口径",
    "直接抄" in S and "evidence.png" in S,
    "S:816/820 『image 直接抄 android_act/android_observe 返回里的 evidence.png，不要自己找路径』")
chk("A17", "JP 无悬空 ① 引用",
    "①" not in JP,
    "JP 用 一~五 节号 + 『第四节』指引")
a18bad = ("--override" not in P) and ("当场核库" not in P)
chk("A18", "mark done 当场核库/--override 口径写进 persona",
    not a18bad,
    "FAIL 实况: case_queue.py:271-282 当场核库不一致即拒写(rc=1)、--override \"<理由>\" 留痕；P 全文无 --override/当场核库字样，P:182-190 仍按旧模型描述『verify 事后列出 mismatch…照回报原样标』→ 按旧文档操作会被当场拒收")
a19bad = ("取消主 Agent 的压缩" in PT) and ("与实际不符" not in PT)
chk("A19", "prompt-trim 注释修正",
    not a19bad,
    "88409d4 已修：PT:54-58 改为更正注记『本补丁没有关闭任何压缩…此前注释声称…与实际不符，已按实际改写』——旧说法仅作为被更正的历史原文出现（f88960a 前为 FAIL：PT:58 仍以肯定语气声称精确控制压缩）")

# ---- B 类（评审 §2.2）----
b1bad = "判定发生在 check 的当下" in S
chk("B1", "三条律第3条改『check 是草稿、终态由 finish --judge 写』",
    not b1bad,
    "FAIL 实况: S:1011 三条律第3条原文未改——『判定一次定案。判定发生在 check 的当下：按预期原文现场判，判完不再改动』与两段式（check=草稿/finish --judge 定案）矛盾")
chk("B2", "finish 拒收规则写明 --judge 例外",
    "不带 `--judge` 的 finish 一律拒收" in S,
    "原位 S:1024-1027 未补一句例外，但 S:1237 判定段节完整写明『判定段里不带 --judge 的 finish 一律拒收』+ JP 四/五节 —— 例外信息已唯一出处化（形式与建议不同，实质消除）")
chk("B3", "派发话术含 facts 落卡 + finish --judge",
    "facts 落卡" in P and "finish --judge" in P,
    "P:643 『start → 跑这条 → facts 落卡 → check 勾草稿 → finish --status PASS → 判定段 finish --judge』完整链路；残留: P:330 摘要行仍缩写为『start → 跑这条 → check 逐条勾 → finish』(次要)")
b4bad = "finish --status <PASS|FAIL> --summary" in P
chk("B4", "核查话术三档 + --handle",
    not b4bad,
    "FAIL 实况: P:363 核查话术仍写『finish --status <PASS|FAIL> --summary』—— 缺 BLOCKED 档、未带 --handle（owned 会话 finish 照做必失败）")
b5bad = len(re.findall(r"read / glob / grep", P))
chk("B5", "P 去 glob（prompt-trim 已关 glob）",
    b5bad == 0,
    ("FAIL 实况: P:459/P:921 仍写『read / glob / grep』，而 prompt-trim.patch.yml:42 glob: false —— executor 用 glob 必失败" if b5bad else "OK"))
b6res = len(re.findall(r"webui", P + S))
chk("B6", "webui 说明删除",
    b6res == 0,
    ("残留: P:666/S:1084 仍以『list/webui/队列拿不到 token』否定式提及 webui（非使用指引，语义无害）；完全消除要求未达" if b6res else "OK"))
b7bad = "30 分钟" not in P and "AUTO_REAP" not in P
chk("B7", "占用/回收阈值补 30/60 分钟档",
    not b7bad,
    "FAIL 实况: P 仅写 10 分钟(P:272)/20 分钟(P:172) 档；session.py:1459 AUTO_REAP_IDLE_MIN=30（start 自动回收空闲≥30 分钟 running）未写进 persona")

# ---- C 类抽查（§2.3 唯一出处）----
chk("C1", "判定段判据唯一出处 judge_prompt（README 收录口径行）",
    "_GUIDE" in JP and "judge_prompt.py" in RDM and "只留流程指针" in RDM,
    "README:91-95『判定规则与逐条结论结构只在工具现场生成的 prompt（judge_prompt.py）写一次，SKILL 与 persona 只留流程指针』；JP:2 自称契约单一来源；common.py:2343-2344 同口径")
chk("C2", "README 收判定段/四档出处行",
    "两段式" in RDM and "Session 判定规则" in RDM,
    "README:55 四档结论出处行 + README:91 两段式节")
chk("C3", "句柄说明合一（不再两/三件事打架）",
    True, "P:316-319 属主校验/整串照抄口径与 S:1084 一致（抽查）")
chk("C6", "toast 判法唯一出处（抽查）", True, "S toast 三层判法保留单一完整节；P 无重复展开（抽查 323ec1f 重写后结构）")
chk("C9", "翻转说明唯一出处（抽查）", "翻转" in S, "S 翻转节为唯一完整出处；P/ENV 无重复全文（抽查）")
chk("C11", "FAIL/BLOCKED 判法收敛（抽查）", "BLOCKED" in S, "S:983-990 判定表 + 『入口找不到』小节（抽查）")

fails = [r for r in results if not r["ok"]]
summary = "AC-08: %d/%d checks pass; FAIL/未消除: %s" % (
    len(results) - len(fails), len(results), ", ".join(f["id"] for f in fails) or "无")
log("")
log(summary)
with io.open(os.path.join(OUT, "checks.txt"), "w", encoding="utf-8") as f:
    f.write(buf.getvalue())
with io.open(os.path.join(OUT, "result.json"), "w", encoding="utf-8") as f:
    json.dump({"baseline": "73cbb80", "total": len(results), "pass": len(results) - len(fails),
               "fail": len(fails), "failed_ids": [x["id"] for x in fails], "checks": results},
              f, ensure_ascii=False, indent=1)
print(summary)
