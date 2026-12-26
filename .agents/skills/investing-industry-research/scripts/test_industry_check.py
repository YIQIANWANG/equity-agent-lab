"""Offline tests; every number and source here is synthetic."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

SCRIPT = Path(__file__).with_name("industry_check.py")


def load_tool():
    spec = importlib.util.spec_from_file_location("industry_check_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CalculatorTests(unittest.TestCase):
    def test_decimal_arithmetic_is_exact(self):
        self.assertTrue(SCRIPT.is_file(), "Missing safe decimal calculator implementation")
        self.assertEqual(load_tool().safe_eval("0.1 + 0.2"), Decimal("0.3"))

    def test_fractional_power_supports_cagr(self):
        value = load_tool().safe_eval("(121 / 100) ** (1 / 2) - 1")
        self.assertLess(abs(value - Decimal("0.1")), Decimal("1e-35"))

    def test_variables_and_rejected_code(self):
        tool = load_tool()
        self.assertEqual(tool.safe_eval("a / b", {"a": "120", "b": "100"}), Decimal("1.2"))
        for expression in ("__import__('os')", "(1).__class__", "[1][0]", "True + 1", "2 ^ 3", "missing + 1"):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                tool.safe_eval(expression)

    def test_undefined_and_excessive_arithmetic_is_rejected(self):
        tool = load_tool()
        for expression in ("1/0", "(-1)**0.5", "2**1001", "10**10000", "1e999999", "1+" * 1001):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                tool.safe_eval(expression)
        for value in ("NaN", "Infinity", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                tool.safe_eval("x", {"x": value})


class ProjectTests(unittest.TestCase):
    def test_init_creates_empty_non_overwriting_package(self):
        tool = load_tool()
        self.assertTrue(callable(getattr(tool, "init_project", None)), "Missing package initializer")
        with tempfile.TemporaryDirectory(prefix="industry-test-") as directory:
            project = Path(directory) / "project"
            tool.init_project(project, "Synthetic industry", "Test region", "2026-01-31")
            brief = json.loads((project / "brief.json").read_text())
            self.assertEqual(brief["industry"], "Synthetic industry")
            self.assertEqual((project / "研究底稿/facts.jsonl").read_text(), "")
            coverage = json.loads((project / "研究底稿/coverage.json").read_text())
            self.assertEqual(len(coverage), 18)
            self.assertTrue(all(item["status"] == "pending" for item in coverage.values()))
            original = (project / "brief.json").read_bytes()
            with self.assertRaises((ValueError, FileExistsError)):
                tool.init_project(project, "Changed", "Test region", "2026-01-31")
            self.assertEqual((project / "brief.json").read_bytes(), original)

    def test_init_rejects_invalid_dates_without_creating_project(self):
        with tempfile.TemporaryDirectory(prefix="industry-test-") as directory:
            project = Path(directory) / "project"
            with self.assertRaises(ValueError):
                load_tool().init_project(project, "Test", "Test", "2026-02-30")
            self.assertFalse(project.exists())

    def test_init_does_not_write_through_external_symlink(self):
        with tempfile.TemporaryDirectory(prefix="industry-test-") as directory:
            project = Path(directory) / "project"
            outside = Path(directory) / "outside"
            project.mkdir()
            outside.mkdir()
            (project / "研究底稿").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                load_tool().init_project(project, "Test", "Test", "2026-01-31")
            self.assertEqual(list(outside.iterdir()), [])
            self.assertFalse((project / "brief.json").exists())


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="industry-evidence-test-")
        self.addCleanup(self.temporary.cleanup)
        self.project = Path(self.temporary.name) / "project"
        self.tool = load_tool()
        self.tool.init_project(self.project, "Synthetic industry", "Test region", "2026-01-31")
        brief = json.loads((self.project / "brief.json").read_text())
        brief["core_question"] = "Can a synthetic fixture pass only mechanical checks?"
        self.save("brief.json", brief)
        self.evidence = "Synthetic fixture: prior measurement was 100 units; current measurement was 120 units."
        (self.project / "研究底稿/来源/test.txt").write_text(self.evidence, encoding="utf-8")
        self.sources = [{
            "id": "S001", "url": "https://example.invalid/synthetic-fixture",
            "title": "Synthetic fixture only", "publisher": "Unit test",
            "published_on": "2026-01-15", "accessed_on": "2026-02-01",
            "origin_id": "synthetic-original", "access": "full_text",
            "evidence_file": "研究底稿/来源/test.txt", "notes": "Not real data",
        }]
        self.facts = []
        for identifier, value in (("F001", "100"), ("F002", "120")):
            self.facts.append({
                "id": identifier, "metric": "Synthetic measurement", "value": value,
                "unit": "test units", "period": "2025", "scope": "test only", "basis": "synthetic",
                "kind": "observed", "status": "verified", "critical": True,
                "source_ids": ["S001"], "locators": [{
                    "source_id": "S001", "location": "synthetic first paragraph", "quote": self.evidence,
                }], "notes": "Not a real observation",
            })
        self.calculations = [{
            "id": "C001", "expression": "(F002/F001-1)*100", "value": "20", "unit": "%",
            "description": "Synthetic percentage calculation only", "absolute_tolerance": "0",
        }]
        self.coverage = {
            f"{number:02d}": {
                "name": name, "status": "complete", "finding": "Synthetic test conclusion",
                "evidence_ids": ["F001", "C001"], "counterevidence": "Synthetic counterargument",
                "section": name, "reason": "",
            }
            for number, name in enumerate(self.tool.MODULES, 1)
        }
        report = "# Synthetic fixture, not real research\n\n" + "\n".join(
            f"## {name}\nSynthetic fixture only. [S001] [F001] [C001]\n" for name in self.tool.MODULES
        )
        (self.project / "报告草稿.md").write_text(report, encoding="utf-8")
        self.flush()

    def save(self, relative, value):
        (self.project / relative).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def flush(self):
        for relative, records in (("sources", self.sources), ("facts", self.facts), ("calculations", self.calculations)):
            (self.project / f"研究底稿/{relative}.jsonl").write_text(
                "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records), encoding="utf-8"
            )
        self.save("研究底稿/coverage.json", self.coverage)

    def test_valid_fixture_passes_only_mechanical_checks(self):
        self.assertTrue(callable(getattr(self.tool, "check_project", None)), "Missing evidence-package checker")
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)
        self.assertEqual(result["counts"]["sources"], 1)
        self.assertEqual(result["counts"]["facts"], 2)
        self.assertEqual(result["counts"]["complete_modules"], 18)
        self.assertIn("not a research verdict", result["scope"])

    def assert_blocked(self):
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertFalse(result["mechanical_pass"], result)
        self.assertTrue(result["errors"])
        return result

    def test_empty_initialized_package_is_not_passed(self):
        project = self.project.parent / "empty"
        self.tool.init_project(project, "Test", "Test", "2026-01-31")
        self.assertFalse(self.tool.check_project(project)["mechanical_pass"])

    def test_future_publication_is_rejected(self):
        self.sources[0]["published_on"] = "2026-02-01"
        self.assert_blocked()

    def test_future_period_forecast_is_allowed_if_published_by_cutoff(self):
        self.facts[1].update(kind="forecast", period="2027", notes="Synthetic forecast, not actual")
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)
        self.assertTrue(result["warnings"])

    def test_unknown_publication_blocks_critical_fact(self):
        self.sources[0]["published_on"] = None
        self.assert_blocked()

    def test_access_before_publication_is_rejected(self):
        self.sources[0]["accessed_on"] = "2026-01-01"
        self.assert_blocked()

    def test_quote_must_be_in_saved_evidence(self):
        self.facts[0]["locators"][0]["quote"] = "A completely fabricated quotation"
        self.assert_blocked()

    def test_quote_matching_ignores_whitespace_and_case(self):
        self.facts[0]["locators"][0]["quote"] = "SYNTHETIC\nFIXTURE: prior measurement"
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)

    def test_snippet_is_not_verified_original_evidence(self):
        self.sources[0]["access"] = "snippet"
        self.assert_blocked()

    def test_missing_evidence_file_is_rejected(self):
        self.sources[0]["evidence_file"] = "研究底稿/来源/absent.txt"
        self.assert_blocked()

    def test_external_evidence_path_is_rejected(self):
        self.sources[0]["evidence_file"] = "../outside.txt"
        self.assert_blocked()

    def test_duplicate_ids_are_rejected(self):
        self.facts.append(dict(self.facts[0]))
        self.assert_blocked()

    def test_unknown_source_is_rejected(self):
        self.facts[0]["source_ids"] = ["S999"]
        self.assert_blocked()

    def test_missing_critical_fact_is_rejected(self):
        self.facts[0].update(value=None, status="missing", notes="No real evidence")
        self.assert_blocked()

    def test_nonfinite_recorded_number_is_rejected(self):
        self.facts[0]["value"] = "NaN"
        self.assert_blocked()

    def test_missing_fact_cannot_carry_numeric_value(self):
        self.facts.append({**self.facts[0], "id": "F003", "status": "missing", "critical": False, "notes": "Unknown value"})
        self.assert_blocked()

    def test_nonverified_fact_cannot_silently_feed_calculation(self):
        self.facts[0].update(status="conflict", critical=False, notes="Synthetic conflicting values")
        self.assert_blocked()

    def test_wrong_calculation_is_rejected(self):
        self.calculations[0]["value"] = "21"
        self.assert_blocked()

    def test_rounding_tolerance_is_explicit(self):
        self.calculations[0].update(expression="F002/7", value="17.14", absolute_tolerance="0.005")
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)

    def test_calculation_chains_use_computed_values(self):
        self.calculations.append({
            "id": "C002", "expression": "C001/10", "value": "2", "unit": "test",
            "description": "Synthetic chain", "absolute_tolerance": "0",
        })
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)

    def test_forward_or_unknown_calculation_reference_is_rejected(self):
        self.calculations[0]["expression"] = "C002+1"
        self.assert_blocked()

    def test_unknown_report_citation_is_rejected(self):
        path = self.project / "报告草稿.md"
        path.write_text(path.read_text() + "\n[S999]\n", encoding="utf-8")
        self.assert_blocked()

    def test_code_brackets_are_not_misread_as_citations(self):
        path = self.project / "报告草稿.md"
        path.write_text(path.read_text() + "\nInline `data[1]`.\n\n```python\nvalue = data[1]\n```\n", encoding="utf-8")
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)

    def test_numeric_citations_are_not_silently_ignored(self):
        path = self.project / "报告草稿.md"
        path.write_text(path.read_text() + "\nUnmapped numeric citation [999].\n", encoding="utf-8")
        self.assert_blocked()

    def test_report_placeholders_are_rejected(self):
        path = self.project / "报告草稿.md"
        path.write_text(path.read_text() + "\n{{unresolved}}\n", encoding="utf-8")
        self.assert_blocked()

    def test_full_mode_pending_module_is_rejected(self):
        self.coverage["01"]["status"] = "pending"
        self.assert_blocked()

    def test_topic_mode_allows_out_of_scope_modules(self):
        brief = json.loads((self.project / "brief.json").read_text())
        brief["mode"] = "topic"
        self.save("brief.json", brief)
        self.coverage["01"]["status"] = "pending"
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)

    def test_all_modules_marked_not_applicable_is_not_research(self):
        for item in self.coverage.values():
            item.update(status="not_applicable", reason="Synthetic non-applicability claim")
        self.assert_blocked()

    def test_not_applicable_requires_reason(self):
        self.coverage["01"].update(status="not_applicable", reason="")
        self.assert_blocked()

    def test_complete_module_requires_report_section(self):
        self.coverage["01"]["section"] = "A nonexistent heading"
        self.assert_blocked()

    def test_same_origin_is_warned_not_counted_as_independent(self):
        self.sources.append({**self.sources[0], "id": "S002"})
        self.facts[0]["source_ids"].append("S002")
        self.facts[0]["locators"].append({**self.facts[0]["locators"][0], "source_id": "S002"})
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)
        self.assertTrue(any("not independent" in warning for warning in result["warnings"]))

    def test_malformed_field_types_return_errors_not_crash(self):
        self.sources[0]["origin_id"] = ["wrong type"]
        self.facts[0]["locators"] = "wrong type"
        self.assert_blocked()

    def test_null_report_field_returns_errors_not_crash(self):
        brief = json.loads((self.project / "brief.json").read_text())
        brief["report"] = None
        self.save("brief.json", brief)
        self.assert_blocked()

    def test_invalid_source_url_type_returns_errors_not_crash(self):
        self.sources[0]["url"] = ["not", "a URL"]
        self.assert_blocked()

    def test_invalid_origin_type_with_valid_locators_returns_errors_not_crash(self):
        self.sources[0]["origin_id"] = ["not a string"]
        self.assert_blocked()

    def test_module_section_type_returns_errors_not_crash(self):
        self.coverage["01"]["section"] = ["not a string"]
        self.assert_blocked()

    def test_unicode_evidence_is_read_without_ascii_loss(self):
        self.evidence = "离线合成测试：上一期100单位，本期120单位，不是真实行业数据。"
        (self.project / "研究底稿/来源/test.txt").write_text(self.evidence, encoding="utf-8")
        for row in self.facts:
            row["locators"][0]["quote"] = "上一期100单位，本期120单位"
        self.flush()
        result = self.tool.check_project(self.project)
        self.assertTrue(result["mechanical_pass"], result)

    def test_malformed_jsonl_returns_errors(self):
        (self.project / "研究底稿/facts.jsonl").write_text("{not json}\n", encoding="utf-8")
        result = self.tool.check_project(self.project)
        self.assertFalse(result["mechanical_pass"])


class CommandTests(unittest.TestCase):
    def test_init_command_creates_an_empty_package(self):
        with tempfile.TemporaryDirectory(prefix="industry-init-cli-test-") as directory:
            project = Path(directory) / "new"
            completed = subprocess.run([
                sys.executable, str(SCRIPT), "init", "--project", str(project),
                "--industry", "Synthetic only", "--region", "Test region", "--as-of", "2026-01-31",
            ], check=False, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result = json.loads(completed.stdout)
            self.assertFalse(result["contains_research_data"])
            self.assertEqual(result["files_created"], 8)
            self.assertTrue((project / "研究任务书.md").is_file())

    def test_calc_command_outputs_machine_readable_result(self):
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), "calc", "--expression", "(b/a-1)*100", "--variables", '{"a":"100","b":"120"}'],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(completed.stdout.strip(), "CLI must print actual calculation output")
        self.assertEqual(json.loads(completed.stdout)["value"], "20.0")

    def test_check_command_uses_nonzero_exit_for_empty_package(self):
        with tempfile.TemporaryDirectory(prefix="industry-cli-test-") as directory:
            load_tool().init_project(directory, "Test", "Test", "2026-01-31")
            completed = subprocess.run([sys.executable, str(SCRIPT), "check", "--project", directory], check=False, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 1)
            self.assertFalse(json.loads(completed.stdout)["mechanical_pass"])

    def test_calc_command_rejects_malformed_input(self):
        for arguments in (["--expression", "1/0"], ["--expression", "1", "--variables", "[]"]):
            with self.subTest(arguments=arguments):
                completed = subprocess.run([sys.executable, str(SCRIPT), "calc", *arguments], check=False, capture_output=True, text=True)
                self.assertEqual(completed.returncode, 2)
                self.assertIn("error", json.loads(completed.stderr))


if __name__ == "__main__":
    unittest.main(verbosity=2)
