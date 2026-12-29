# -*- coding: utf-8 -*-
"""技能卡目录的唯一解析点。

默认读仓库里的 `skills/`（真身在仓库；装到 `~/.agents/skills/` 仍按安装说明第 3 步手工做）。
想验已安装的副本，设环境变量 `ANDROID_TEST_SKILLS_DIR`。
"""
import os
from pathlib import Path

REPO_SKILLS = Path(__file__).resolve().parents[3] / "skills"


def skills_dir() -> Path:
    env = os.environ.get("ANDROID_TEST_SKILLS_DIR")
    return Path(env) if env else REPO_SKILLS
