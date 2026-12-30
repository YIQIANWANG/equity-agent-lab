import json
import unittest
from xml.etree import ElementTree

from scripts.render_architecture import DOCS, render


class ArchitectureTest(unittest.TestCase):
    def setUp(self):
        self.graph = json.loads((DOCS / "architecture.json").read_text(encoding="utf-8"))

    def test_readme_drawing_matches_source(self):
        svg = render(self.graph)
        self.assertEqual((DOCS / "architecture.svg").read_text(encoding="utf-8"), svg)
        root = ElementTree.fromstring(svg)
        arrows = root.findall(".//{*}path[@class='arrow']")
        self.assertEqual(len(arrows), len(self.graph["edges"]))

    def test_label_text_is_escaped_and_coordinates_are_numeric(self):
        self.graph["edges"][-1]["name"] = "A & B < C"
        xml = ElementTree.fromstring(render(self.graph))
        self.assertIn("A & B < C", [t.text for t in xml.findall(".//{*}text")])
        self.graph["edges"][-1]["label"][0] = "bad"
        with self.assertRaises(ValueError):
            render(self.graph)

    def test_disconnected_arrow_is_rejected(self):
        next(edge for edge in self.graph["edges"] if "x" in edge)["x"] = -1
        with self.assertRaises(ValueError):
            render(self.graph)

    def test_desktop_route_stays_outside_the_api_layers(self):
        edge = next(e for e in self.graph["edges"] if e["from"] == "desktop")
        self.assertEqual(edge["to"], "retention")
        edge["via"][1] = 0
        with self.assertRaises(ValueError):
            render(self.graph)
