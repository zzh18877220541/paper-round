"""测试 fixture：确保 taxonomy.yaml 存在（测试依赖它）。

项目独立后 taxonomy.yaml 是 gitignore 的个人文件，但测试需要一份。
这里从 templates/ 复制一份给测试用。
"""
import shutil
from pathlib import Path

PIPE = Path(__file__).resolve().parents[1]
TEMPLATE = PIPE / "templates" / "taxonomy.yaml"
TARGET = PIPE / "taxonomy.yaml"

if not TARGET.exists() and TEMPLATE.exists():
    shutil.copy2(TEMPLATE, TARGET)
