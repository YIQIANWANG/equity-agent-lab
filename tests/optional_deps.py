"""Allow stdlib-only CLI discovery without masking broken workbench installs."""
from contextlib import contextmanager
from importlib.util import find_spec
from unittest import SkipTest


@contextmanager
def workbench_imports():
    try:
        yield
    except ModuleNotFoundError as exc:
        if exc.name not in {"pydantic", "pypdf"} or find_spec("fastapi") is not None:
            raise
        raise SkipTest(f"需要 {exc.name}，请安装项目 workbench 可选依赖") from exc
