#!/usr/bin/env python3
"""一键初始化 PaperRound：建目录、写模板配置、装 skill、生成 launchd plist。

用法：
  python3 init.py --vault /path/to/your/obsidian/vault
  python3 init.py --vault . --install-launchd   # 顺便装定时任务
  python3 init.py --vault . --force              # 覆盖已有配置文件

新用户跑完这一条，再编辑 config.yaml 填模型 id、编辑 profile.md 填研究方向即可。
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

PIPE = Path(__file__).resolve().parent
TEMPLATES = PIPE / "templates"
LABEL_DEFAULT = "com.user.paper-round"

PAPER_DIRS = ["Papers", "Inbox"]
PIPE_DIRS = ["state", "out", "logs"]
EMPTY_SEEN = "[]\n"
EMPTY_CANDIDATES = '{"date": "", "items": []}\n'


def detect_vault() -> Path:
    """默认 vault = pipeline 上两级（vault/<子目录>/pipeline → vault）。"""
    return PIPE.parent.parent


def write_if_ok(dest: Path, content: str, force: bool) -> str:
    if dest.exists() and not force:
        return f"  [skip] {dest}（已存在，用 --force 覆盖）"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    return f"  [ok]   {dest}"


def copy_template(name: str, dest: Path, force: bool, subs: dict[str, str] | None = None) -> str:
    src = TEMPLATES / name
    content = src.read_text(encoding="utf-8")
    if subs:
        for k, v in subs.items():
            content = content.replace(k, v)
    return write_if_ok(dest, content, force)


def install_skill(force: bool) -> str:
    """把 paper-tldr skill 复制到 ~/.config/opencode/skills/。"""
    opencode_dir = Path(os.path.expanduser("~/.config/opencode"))
    skill_dest = opencode_dir / "skills" / "paper-tldr" / "SKILL.md"
    if skill_dest.exists() and not force:
        return f"  [skip] {skill_dest}（已存在）"
    skill_dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(TEMPLATES / "skills" / "paper-tldr" / "SKILL.md", skill_dest)
    return f"  [ok]   {skill_dest}"


def install_launchd(vault: Path, force: bool) -> str | None:
    """生成 launchd plist 到 ~/Library/LaunchAgents/ 并 load。"""
    home = Path(os.path.expanduser("~"))
    agents_dir = home / "Library" / "LaunchAgents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    label = f"com.{os.environ.get('USER', 'user')}.paper-round"
    plist_path = agents_dir / f"{label}.plist"
    if plist_path.exists() and not force:
        return f"  [skip] {plist_path}（已存在）"

    content = (TEMPLATES / "paper-round.plist").read_text(encoding="utf-8")
    content = content.replace("{{PIPE_PATH}}", str(PIPE)).replace("{{LABEL}}", label)
    plist_path.write_text(content, encoding="utf-8")

    # 尝试 load（失败不致命，用户可手动 load）
    import subprocess
    subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
    r = subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True)
    if r.returncode != 0:
        return f"  [ok]   {plist_path}（已生成，但 launchctl load 失败：{r.stderr.decode().strip()}）"
    return f"  [ok]   {plist_path}（已 load，每天 8:00 自动运行）"


def main() -> int:
    parser = argparse.ArgumentParser(description="初始化 PaperRound")
    parser.add_argument("--vault", default=None, help=f"Obsidian vault 路径（默认：{detect_vault()}）")
    parser.add_argument("--force", action="store_true", help="覆盖已有文件")
    parser.add_argument("--install-launchd", action="store_true", help="生成并加载 launchd 定时任务")
    args = parser.parse_args()

    vault = Path(args.vault).resolve() if args.vault else detect_vault()
    if not vault.exists():
        print(f"[error] vault 不存在：{vault}")
        return 1

    print(f"Vault: {vault}")
    print(f"Pipeline: {PIPE}")
    print()

    # 1. vault 内目录
    print("[1/5] 创建 vault 目录...")
    for d in PAPER_DIRS:
        p = vault / d
        p.mkdir(parents=True, exist_ok=True)
        print(f"  [ok]   {p}")

    # 2. pipeline 内目录 + 空 state
    print("[2/5] 创建 pipeline 目录 + 初始化空状态...")
    for d in PIPE_DIRS:
        p = PIPE / d
        p.mkdir(parents=True, exist_ok=True)
        print(f"  [ok]   {p}")
    print(write_if_ok(PIPE / "state" / "seen.json", EMPTY_SEEN, args.force))
    print(write_if_ok(PIPE / "out" / "candidates.json", EMPTY_CANDIDATES, args.force))
    # 初始化空 DB（确保 out/ 已存在）
    import sys as _sys
    _sys.path.insert(0, str(PIPE))
    from store import init_db, DB_PATH
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    init_db()
    print(f"  [ok]   {DB_PATH}")

    # 3. 配置文件（从模板，填入实际路径）
    print("[3/5] 生成配置文件...")
    pipe_rel = PIPE.relative_to(vault) if PIPE.is_relative_to(vault) else PIPE.name
    print(copy_template("config.yaml", PIPE / "config.yaml", args.force,
                        subs={"vault: \"\"": f'vault: "{vault}"',
                              "pipeline: \"\"": f'pipeline: "{pipe_rel}"'}))
    # profile.md 放 vault 根（用户手动维护的研究画像）
    print(copy_template("profile.md", vault / "profile.md", args.force))
    print(copy_template("taxonomy.yaml", PIPE / "taxonomy.yaml", args.force))

    # 4. skill
    print("[4/5] 安装 paper-tldr skill 到 opencode...")
    print(f"  {install_skill(args.force)}")

    # 5. launchd
    if args.install_launchd:
        print("[5/5] 安装 launchd 定时任务...")
        msg = install_launchd(vault, args.force)
        if msg:
            print(f"  {msg}")
    else:
        print("[5/5] 跳过 launchd（加 --install-launchd 安装定时任务）")

    print()
    print("=" * 60)
    print("初始化完成！接下来：")
    print()
    print(f"  1. 编辑 {PIPE / 'config.yaml'}")
    print("     → 填 model.screen_tldr 和 model.extend（`opencode models` 查可用模型）")
    print("     → 填 sources.openalex.seed_arxiv_ids（你方向的核心论文 arxiv id）")
    print()
    print(f"  2. 编辑 {vault / 'profile.md'}")
    print("     → 填你的核心研究方向、在追主题")
    print()
    print("  3. 安装 Python 依赖：")
    print(f"     python3 -m venv {PIPE / '.venv'}")
    print(f"     {PIPE / '.venv' / 'bin' / 'pip'} install -r {PIPE / 'requirements.txt'}")
    print()
    print("  4. 手动跑一次验证：")
    print(f"     {PIPE / 'run_daily.sh'}")
    print()
    print("  5. 启动前端（可选）：")
    print(f"     {PIPE / 'run_backend.sh'}")
    print("     → 浏览器打开 http://127.0.0.1:8765")
    print()
    print("  6. 装定时任务（可选，macOS）：")
    print(f"     python3 {PIPE / 'init.py'} --vault {vault} --install-launchd")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
