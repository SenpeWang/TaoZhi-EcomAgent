"""校验编写好的 v1 用例并刷新语料指纹与描述符（委托至通用校验器）。"""

from __future__ import annotations

from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parents[1]
for _path in (str(_ROOT), str(_ROOT / "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from scripts.validate_eval_datasets import main, refresh

__all__ = ["main", "refresh"]

if __name__ == "__main__":
    main()
