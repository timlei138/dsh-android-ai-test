# 两段式流程冒烟用例（安装新版 SKILL 后验证）

**目的**：验证执行子 Agent 加载新版 `android-ai-test-skills` 后，会走「执行段落事实卡 → `finish --status PASS` 封包进判定段 → 判定段 `finish --judge` 落终态」两段式，而不是像用例 176 那样直接 `finish` 收尾。

**来源**：用户 2026-12-26 回复「那就改下」，指示把 share_v2 的新版 skill / toolkit / persona 生效后验证。

## 设备
- serial：HA24ELYE（联想平板 TB522FU，Android 17）
- 包名：com.zui.calendar

## 预期（仅 2 条）
1. 设备在线且 `android_env` 返回可用设备：能确认 serial=HA24ELYE 在线。
2. 日历主界面可见：`android_observe` 能看到 AllInOneActivity 及日历界面元素。

## 判定说明
- 本用例只验「两段式流程是否生效」这一件事，不测产品功能；2 条预期都只读观察即可。
- 执行段必须调用 `facts --expect-id 1/2` 落卡，再 `finish --status PASS` 封包；随后进入判定段用 `finish --judge --status PASS --summary "..."` 落终态。
