import json
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench import research_cli, runtime


class OriginalsScope(ServiceCase):
    def test_original_index_receipt_and_schema(self):
        url = "https://static.cninfo.com.cn/finalpage/2025-01-02/123.pdf"
        item = {"title": "示例公司公告","date": "2025-01-02","url": url,"pages": [1,2],
                "sha256": "a"*64,"state": "verified","correction": False}
        params={"symbol": "600519.SH","scope": "originals","start": "2025-01-01","end": "2025-01-03"}
        self.assertIn("originals",research_cli.TOOLS["stock_research"]["inputSchema"]["properties"]["scope"]["enum"])
        with patch("equity_agent_lab.workbench.originals.check", return_value={
                "status": "ok","warnings": [],"items": [item]}) as check:
            r=self.api.post("/api/research/stock",json=params)
            self.assertEqual(r.status_code,200)
            report=r.json()
            check.assert_called_once()
            for kwargs in ({"start": "2024-01-01"},{"url": url},{"period": "2024-09-30"}):
                self.assertGreaterEqual(self.api.post("/api/research/stock",json={**params,**kwargs}).status_code,400)
            check.assert_called_once()
        items=report["sections"]["originals"]["items"]
        items.extend([dict(item,url="https://example.org/private"),dict(item,pages=[0]),dict(item,sha256=None)])
        items[0]["body"]="do not expose"
        receipt=runtime._receipt({"content":[{"type": "text","text": json.dumps(report)}]},"600519.SH")
        self.assertEqual(receipt["originals"],[item])
        self.assertNotIn("private",str(receipt))
        self.assertNotIn("do not expose",str(receipt))
        self.assertEqual(receipt["links"],[url])
