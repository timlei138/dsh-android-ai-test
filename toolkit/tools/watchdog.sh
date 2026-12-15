#!/usr/bin/env bash
# 僵尸会话自动回收看门狗（2026-12-15 用户裁决：「状态改成 Error 我也可以接受。
# 但一定不能让他停止了」）。
#
# 它存在的意义：session.py 里的 start 自动回收只在「有人发起下一次派发」时
# 才触发；如果主 Agent 也睡了（12-14/12-15 两次事故里母子 Agent 同时静默），
# 就靠这条 cron 保证任何 running 会话空闲 ≥30 分钟必被收掉、设备/指针必被释放。
#
# 装法（一次性）：crontab -e 加
#   */10 * * * * /home/xuyl/dsh-work/dsh-ai-auto-test/toolkit/tools/watchdog.sh
# 卸载：crontab -e 删那一行即可；本脚本只调 session.py reap，不动别的。
set -u
TK="/home/xuyl/dsh-work/dsh-ai-auto-test/toolkit"
LOG="$TK/storage/logs/watchdog.log"
mkdir -p "$TK/storage/logs"
# 5MB 轮转：超了截断重来（reap 正常输出是几行 JSON，一天用不了多少）
if [ -f "$LOG" ] && [ "$(stat -c%s "$LOG" 2>/dev/null || echo 0)" -gt 5242880 ]; then
    : > "$LOG"
fi
echo "===== $(date '+%F %T') =====" >> "$LOG"
# --idle-min 30：正常事件间隔 P99.5=2.4 分钟，30 分钟无事件必死无疑
"$TK/.venv/bin/python" "$TK/tools/session.py" reap --idle-min 30 >> "$LOG" 2>&1
# next 的 stale_doing 对账不需要 cron 触发（主 Agent 派发前必调 next），这里不管队列。
