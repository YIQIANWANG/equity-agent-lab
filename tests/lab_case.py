import tempfile
import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient
    import httpx
except (ModuleNotFoundError, RuntimeError) as exc:
    raise unittest.SkipTest("安装项目 workbench,test 可选依赖后测试") from exc

from equity_agent_lab.workbench.app import create_app

class ServiceCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = create_app(self.root)
        self.api = TestClient(self.app, base_url="http://127.0.0.1")
        self.api.__enter__()
        self.addCleanup(self.api.__exit__, None, None, None)
        self.api.headers["X-Lab-Token"] = self.api.get("/api/bootstrap").json()["token"]
        self.ids = [x["id"] for x in self.api.get("/api/strategies").json()]
        self.store = self.app.state.store
