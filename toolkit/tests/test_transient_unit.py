# -*- coding: utf-8 -*-
"""录屏 worker 的 systemd transient 单元启动/探活（沙箱逃逸路径）。

背景：测试 Agent 的 bash 在 DSH 沙箱（bwrap --unshare-pid --die-with-parent）
里跑，直接 spawn 的 worker 随命令结束被连坐回收。Linux 上把 worker 委托给
systemd 用户实例跑 transient service；systemd-run/systemctl 走私有套接字在
沙箱内握手失败，必须走 DBus 用户总线（busctl）。这里测纯函数与解析逻辑。
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import video_recording as vr  # noqa: E402


class TestTransientUnitArgv(unittest.TestCase):
    CMD = ["/x/python", "/x/vr.py", "--worker", "-u"]

    def test_double_dash_before_positionals(self):
        # busctl 用 getopt 重排参数；worker argv 里的 -u/--worker 若不
        # 被 "--" 挡住会被当成 busctl 自己的选项（invalid option -- 'u'）。
        argv = vr._build_transient_unit_argv(self.CMD, "dsh-at-video-abc")
        sig = argv.index("ssa(sv)a(sa(sv))")
        self.assertEqual(argv[sig + 1], "--")
        # ExecStart 编码 = argc + 完整 cmd（argv0 在结构里重复出现一次）
        # + 尾随 ignore_failure/aux 两个 "0"；worker 参数原样保留。
        self.assertEqual(argv[argv.index(self.CMD[0]) + 1:],
                         [str(len(self.CMD))] + self.CMD + ["0", "0"])

    def test_property_count_matches_tokens(self):
        # 声明的属性条数必须和实际给出的 (name, type, value...) 组数一致，
        # 否则 busctl 编不过。
        for full in (True, False):
            argv = vr._build_transient_unit_argv(self.CMD, "dsh-at-video-abc", full=full)
            count = int(argv[argv.index("--") + 3])  # "--" unit mode count
            names = [a for a in argv if a in ("Description", "CollectMode",
                                             "Environment", "ExecStart")]
            self.assertEqual(count, len(names), f"full={full}")
            self.assertEqual("CollectMode" in names, full)
            self.assertEqual("Environment" in names, full)

    def test_environment_carries_unit_marker(self):
        # manifest 探活依赖 DSH_AT_WORKER_UNIT；Environment 属性必须带它。
        argv = vr._build_transient_unit_argv(self.CMD, "dsh-at-video-abc")
        self.assertIn("DSH_AT_WORKER_UNIT=dsh-at-video-abc", argv)

    def test_unit_name_in_service_arg(self):
        argv = vr._build_transient_unit_argv(self.CMD, "dsh-at-video-abc")
        self.assertIn("dsh-at-video-abc.service", argv)


class TestWorkerAlive(unittest.TestCase):
    def test_unit_probe_wins_over_missing_proc(self):
        # systemd 托管的 worker 是宿主进程：沙箱内 os.kill(pid,0) 必然查无
        # 此 pid，必须先信单元探活，绝不能回退 pid 就判死。
        with mock.patch.object(vr, "_unit_lifecycle_state", return_value="active"), \
             mock.patch.object(vr, "_pid_alive", return_value=False):
            self.assertTrue(vr._worker_alive(
                {"unit": "dsh-at-video-x", "worker_pid": 123456}))

    def test_unit_probe_failure_falls_back_to_pid(self):
        with mock.patch.object(vr, "_unit_lifecycle_state", return_value=None), \
             mock.patch.object(vr, "_pid_alive", return_value=True):
            self.assertTrue(vr._worker_alive(
                {"unit": "dsh-at-video-x", "worker_pid": 5}))

    def test_no_unit_no_pid_is_dead(self):
        self.assertFalse(vr._worker_alive({}))


class TestUnitStateParsing(unittest.TestCase):
    def _parse(self, stdout: bytes):
        with mock.patch("shutil.which", return_value="/usr/bin/busctl"), \
             mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout=stdout)
            return vr._unit_lifecycle_state("dsh-at-video-abc")

    def test_active_state_extracted(self):
        # 实测格式：a(ssssssouso) 1 "name" "desc" "loaded" "active" "running" ...
        out = ('a(ssssssouso) 1 "dsh-at-video-abc.service" "DSH android-test '
               '录屏 worker" "loaded" "active" "running"').encode("utf-8")
        self.assertEqual(self._parse(out), "active")

    def test_unknown_unit_is_none(self):
        # 单元已 GC 时 busctl 返回空数组，正则不命中 -> None -> 按已死处理。
        self.assertIsNone(self._parse(b'a(ssssssouso) 0 '))


if __name__ == "__main__":
    unittest.main()
