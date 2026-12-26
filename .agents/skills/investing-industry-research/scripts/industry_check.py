"""Offline arithmetic and evidence-package checks; never a research verdict."""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from datetime import date, datetime
from decimal import Decimal, DecimalException, localcontext
from pathlib import Path
from urllib.parse import urlsplit

MODES = {"full", "topic", "update", "review", "discussion"}
MODULES = (
    "行业边界与生意本质", "历史演变与制度转折", "当前规模与结构画像",
    "终端需求与购买决策", "成长空间与饱和约束", "供给能力与资本周期",
    "供需平衡、库存与贸易", "价格形成与成本传导", "产业链价值与利润分配",
    "竞争格局与市场份额", "商业模式、渠道与单位经济", "技术路线与替代风险",
    "政策、监管与外部性", "国际比较与区域差异", "景气位置与周期机制",
    "核心矛盾与条件推演", "逆向论证与证伪条件", "跟踪体系与综合结论",
)


def _iso_date(value):
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("Date must be YYYY-MM-DD")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Date must be YYYY-MM-DD")
    return parsed


def _inside(root, relative):
    if not isinstance(relative, str) or not relative.strip() or Path(relative).is_absolute():
        raise ValueError("A nonempty project-relative path is required")
    target = (root / relative).resolve()
    if not target.is_relative_to(root):
        raise ValueError("Path leaves the project")
    return target


def init_project(project, industry, region, as_of, mode="full"):
    """Create blank templates only; reject existing target files."""
    _iso_date(as_of)
    if mode not in MODES or not str(industry).strip() or not str(region).strip():
        raise ValueError("Industry, region and valid mode are required")
    root = Path(project).expanduser().resolve()
    templates = Path(__file__).resolve().parent.parent / "templates"
    brief = {
        "schema_version": 1, "industry": industry, "region": region,
        "as_of": as_of, "timezone": str(datetime.now().astimezone().tzinfo),
        "mode": mode, "core_question": "", "report": "报告草稿.md",
    }
    coverage = {
        f"{number:02d}": {
            "name": name, "status": "pending", "finding": "", "evidence_ids": [],
            "counterevidence": "", "section": "", "reason": "",
        }
        for number, name in enumerate(MODULES, 1)
    }
    payloads = {
        "brief.json": json.dumps(brief, ensure_ascii=False, indent=2) + "\n",
        "研究任务书.md": (templates / "research-brief.md").read_text(encoding="utf-8"),
        "报告草稿.md": (templates / "report-outline.md").read_text(encoding="utf-8"),
        "审核清单.md": (templates / "review-checklist.md").read_text(encoding="utf-8"),
        "研究底稿/sources.jsonl": "", "研究底稿/facts.jsonl": "",
        "研究底稿/calculations.jsonl": "",
        "研究底稿/coverage.json": json.dumps(coverage, ensure_ascii=False, indent=2) + "\n",
    }
    targets = {relative: _inside(root, relative) for relative in payloads}
    if any(target.exists() for target in targets.values()):
        raise FileExistsError("Initializer never overwrites existing package files")
    for relative in ("研究底稿/来源", "研究底稿/检索记录"):
        _inside(root, relative).mkdir(parents=True, exist_ok=True)
    written = []
    try:
        for relative, text in payloads.items():
            target = targets[relative]
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as output:
                output.write(text)
            written.append(target)
    except OSError:
        for target in written:
            target.unlink(missing_ok=True)
        raise
    return {"project": str(root), "files_created": len(written), "contains_research_data": False}


def _decimal(value):
    if isinstance(value, bool) or value is None:
        raise ValueError("A finite decimal is required")
    try:
        result = Decimal(str(value))
    except (DecimalException, TypeError, ValueError) as exc:
        raise ValueError("Invalid decimal") from exc
    if not result.is_finite() or (result and abs(result.adjusted()) > 10000):
        raise ValueError("Non-finite or excessively large decimal")
    return result


def safe_eval(expression, variables=None):
    """Evaluate bounded Decimal arithmetic without executing Python code."""
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 2000:
        raise ValueError("Expression must contain 1..2000 characters")
    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise ValueError("Invalid arithmetic expression") from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > 160:
        raise ValueError("Expression is too complex")
    values = variables or {}

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            token = ast.get_source_segment(expression, node)
            return _decimal(token.replace("_", ""))
        if isinstance(node, ast.Name) and node.id in values:
            return _decimal(values[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)):
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add):
                result = left + right
            elif isinstance(node.op, ast.Sub):
                result = left - right
            elif isinstance(node.op, ast.Mult):
                result = left * right
            elif isinstance(node.op, ast.Div):
                result = left / right
            else:
                if abs(right) > 1000 or (left and abs(left.adjusted()) * abs(right) > 10000):
                    raise ValueError("Power exceeds resource limit")
                result = left ** right
            return _decimal(result)
        raise ValueError("Only decimal arithmetic and declared variables are allowed")

    try:
        with localcontext() as context:
            context.prec = 40
            return visit(tree.body)
    except (DecimalException, OverflowError, ZeroDivisionError, RecursionError) as exc:
        raise ValueError("Undefined or excessively large arithmetic") from exc


def check_project(project):
    """Check local structure and arithmetic, not factual or economic validity."""
    root = Path(project).expanduser().resolve()
    errors, warnings = [], []

    def error(message):
        errors.append(message)

    def text_at(relative):
        target = _inside(root, relative)
        if not target.is_file():
            raise ValueError(f"Missing file: {relative}")
        return target.read_text(encoding="utf-8")

    def read_json(relative, fallback):
        try:
            return json.loads(text_at(relative))
        except (ValueError, OSError, UnicodeError) as exc:
            error(f"{relative}: {exc}")
            return fallback

    def read_records(relative):
        try:
            content = text_at(relative)
        except (ValueError, OSError, UnicodeError) as exc:
            error(f"{relative}: {exc}")
            return []
        result = []
        for line_number, line in enumerate(content.splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError as exc:
                error(f"{relative}:{line_number}: {exc}")
                continue
            if isinstance(row, dict):
                result.append(row)
            else:
                error(f"{relative}:{line_number}: JSONL row must be an object")
        return result

    def index_rows(rows, prefix):
        indexed = {}
        for row in rows:
            identifier = row.get("id")
            if not isinstance(identifier, str) or not re.fullmatch(prefix + r"\d{3,}", identifier):
                error(f"Invalid {prefix} identifier: {identifier!r}")
            elif identifier in indexed:
                error(f"Duplicate identifier: {identifier}")
            else:
                indexed[identifier] = row
        return indexed

    def required_strings(row, names, label):
        for name in names:
            if not isinstance(row.get(name), str) or not row[name].strip():
                error(f"{label}: missing or empty {name}")

    def parse_date(value, label, allow_none=False):
        if value is None and allow_none:
            return None
        try:
            return _iso_date(value)
        except (ValueError, TypeError):
            error(f"{label}: invalid ISO date {value!r}")
            return None

    brief = read_json("brief.json", {})
    if not isinstance(brief, dict):
        error("brief.json must be an object")
        brief = {}
    required_strings(brief, ("industry", "region", "timezone", "core_question", "report"), "brief")
    if brief.get("schema_version") != 1:
        error("Unsupported brief schema_version")
    mode = brief.get("mode")
    if mode not in MODES:
        error("Invalid research mode")
    cutoff = parse_date(brief.get("as_of"), "brief.as_of")
    source_rows = read_records("研究底稿/sources.jsonl")
    fact_rows = read_records("研究底稿/facts.jsonl")
    calculation_rows = read_records("研究底稿/calculations.jsonl")
    sources = index_rows(source_rows, "S")
    facts = index_rows(fact_rows, "F")
    calculations = index_rows(calculation_rows, "C")
    if not sources:
        error("No source records; an empty package is not research")
    if not facts:
        error("No fact records; an empty package is not research")

    evidence, published = {}, {}
    for identifier, row in sources.items():
        required_strings(row, ("url", "title", "publisher", "origin_id", "access"), identifier)
        url = row.get("url", "")
        try:
            parsed_url = urlsplit(url if isinstance(url, str) else "")
            if parsed_url.scheme in ("http", "https"):
                valid_url = bool(parsed_url.hostname)
            elif parsed_url.scheme == "file":
                valid_url = bool(parsed_url.path)
            else:
                valid_url = False
            if not valid_url:
                error(f"{identifier}: invalid source URL")
        except (ValueError, TypeError):
            error(f"{identifier}: invalid source URL")
        publication = parse_date(row.get("published_on"), f"{identifier}.published_on", allow_none=True)
        published[identifier] = publication
        accessed = parse_date(row.get("accessed_on"), f"{identifier}.accessed_on")
        if publication is None:
            warnings.append(f"{identifier}: publication date is unverified")
        if cutoff and publication and publication > cutoff:
            error(f"{identifier}: publication is later than research cutoff")
        if accessed and publication and accessed < publication:
            error(f"{identifier}: access predates publication")
        if row.get("access") not in ("full_text", "excerpt", "snippet", "blocked"):
            error(f"{identifier}: invalid access status")
        if row.get("access") in ("full_text", "excerpt"):
            try:
                raw_text = text_at(row.get("evidence_file"))
                if not raw_text.strip():
                    error(f"{identifier}: empty evidence text")
                evidence[identifier] = "".join(raw_text.split()).casefold()
            except (ValueError, OSError, UnicodeError, TypeError) as exc:
                error(f"{identifier}: evidence file unavailable: {exc}")

    numeric_values = {}
    for identifier, row in facts.items():
        required_strings(row, ("metric", "unit", "period", "scope", "basis"), identifier)
        status = row.get("status")
        if status not in ("verified", "limited", "conflict", "missing"):
            error(f"{identifier}: invalid fact status")
        if row.get("kind") not in ("observed", "estimate", "forecast", "guidance"):
            error(f"{identifier}: invalid fact kind")
        if type(row.get("critical")) is not bool:
            error(f"{identifier}: critical must be boolean")
        if row.get("critical") is True and status != "verified":
            error(f"{identifier}: unresolved critical fact")
        if status != "verified" or row.get("kind") in ("estimate", "forecast", "guidance"):
            required_strings(row, ("notes",), identifier)
            warnings.append(f"{identifier}: {status}/{row.get('kind')} requires human scope review")
        value = row.get("value")
        if status == "missing" and value is not None:
            error(f"{identifier}: missing fact must have null value")
        if value is not None:
            try:
                numeric_value = _decimal(value)
                if status == "verified":
                    numeric_values[identifier] = numeric_value
            except ValueError as exc:
                error(f"{identifier}: {exc}")
        elif status == "verified" and not (isinstance(row.get("statement"), str) and row["statement"].strip()):
            error(f"{identifier}: verified null needs a qualitative statement")
        source_ids = row.get("source_ids")
        if not isinstance(source_ids, list) or any(not isinstance(item, str) for item in source_ids):
            error(f"{identifier}: source_ids must be a string array")
            source_ids = []
        if status == "verified" and not source_ids:
            error(f"{identifier}: verified fact lacks a source")
        locators = row.get("locators", [])
        if not isinstance(locators, list) or any(not isinstance(item, dict) for item in locators):
            error(f"{identifier}: locators must be an object array")
            locators = []
        located = set()
        for locator in locators:
            sid = locator.get("source_id")
            if not isinstance(sid, str) or sid not in source_ids:
                error(f"{identifier}: locator references unlinked source {sid!r}")
                continue
            required_strings(locator, ("location", "quote"), identifier + ".locator")
            quote = locator.get("quote")
            if isinstance(quote, str) and quote.strip() and sid in evidence:
                if "".join(quote.split()).casefold() in evidence[sid]:
                    located.add(sid)
                else:
                    error(f"{identifier}: quote not found in {sid} evidence")
        origins = []
        for sid in source_ids:
            if sid not in sources:
                error(f"{identifier}: unknown source {sid}")
                continue
            origin_id = sources[sid].get("origin_id")
            if isinstance(origin_id, str) and origin_id.strip():
                origins.append(origin_id)
            if status == "verified" and sid not in located:
                error(f"{identifier}: no matched quotation for {sid}")
            if status == "verified" and sources[sid].get("access") not in ("full_text", "excerpt"):
                error(f"{identifier}: snippet/blocked source cannot verify a fact")
            if row.get("critical") is True and published.get(sid) is None:
                error(f"{identifier}: critical source publication date is unknown")
        if len(origins) > len(set(origins)):
            warnings.append(f"{identifier}: repeated origin is not independent corroboration")

    computed = {}
    for identifier, row in calculations.items():
        required_strings(row, ("expression", "unit", "description"), identifier)
        try:
            tolerance = _decimal(row.get("absolute_tolerance", "0"))
            if tolerance < 0:
                raise ValueError("Negative absolute tolerance")
            result = safe_eval(row.get("expression"), {**numeric_values, **computed})
            expected = _decimal(row.get("value"))
            if abs(result - expected) > tolerance:
                error(f"{identifier}: calculation mismatch: computed {result}, recorded {expected}")
            computed[identifier] = result
        except (ValueError, TypeError) as exc:
            error(f"{identifier}: invalid calculation: {exc}")

    try:
        report = text_at(brief.get("report"))
    except (ValueError, OSError, UnicodeError, TypeError) as exc:
        error(f"Report unavailable: {exc}")
        report = ""
    if not report.strip():
        error("Report is empty")
    if re.search(r"\{\{.*?\}\}|\b(?:TODO|TBD)\b|待补充|稍后填充", report, re.IGNORECASE):
        error("Report contains unresolved placeholders")
    headings = {match.strip() for match in re.findall(r"^#{1,6}\s+(.+?)\s*$", report, re.MULTILINE)}
    if not re.search(r"^#\s+\S", report, re.MULTILINE):
        error("Report lacks a primary title")
    known_ids = set(sources) | set(facts) | set(calculations)
    citation_prose = re.sub(r"^\s*(`{3,}|~{3,})[^\n]*\n.*?^\s*\1\s*$", "", report, flags=re.MULTILINE | re.DOTALL)
    citation_prose = re.sub(r"(`+)[^`\n]*?\1", "", citation_prose)
    cited_ids = set(re.findall(r"\[((?:S|F|C)\d+)\]", citation_prose))
    for identifier in sorted(cited_ids - known_ids):
        error(f"Report cites unknown identifier {identifier}")
    if re.search(r"\[\d+\]", citation_prose):
        error("Numeric citations are unmapped; export a stable [S001]-style mapping first")
    if sources and not (cited_ids & set(sources)):
        error("Report contains no registered source citations")

    coverage = read_json("研究底稿/coverage.json", {})
    if not isinstance(coverage, dict):
        error("coverage.json must be an object")
        coverage = {}
    expected_modules = {f"{number:02d}" for number in range(1, len(MODULES) + 1)}
    for missing in sorted(expected_modules - set(coverage)):
        error(f"Missing module {missing}")
    for unexpected in sorted(set(coverage) - expected_modules):
        error(f"Unknown module {unexpected}")
    complete_modules = 0
    for identifier, row in coverage.items():
        if not isinstance(row, dict):
            error(f"Module {identifier} must be an object")
            continue
        status = row.get("status")
        if status not in ("pending", "complete", "limited", "not_applicable"):
            error(f"Module {identifier}: invalid coverage status")
        if mode in ("full", "review") and status in ("pending", "limited"):
            error(f"Module {identifier}: incomplete full-scope coverage")
        if status in ("limited", "not_applicable"):
            required_strings(row, ("reason",), f"Module {identifier}")
        if status == "complete":
            complete_modules += 1
            required_strings(row, ("finding", "counterevidence", "section"), f"Module {identifier}")
            ids = row.get("evidence_ids")
            if not isinstance(ids, list) or not ids or any(not isinstance(item, str) for item in ids):
                error(f"Module {identifier}: nonempty evidence_ids array is required")
                ids = []
            for evidence_id in ids:
                if evidence_id not in facts and evidence_id not in calculations:
                    error(f"Module {identifier}: unknown fact/calculation {evidence_id}")
            section = row.get("section")
            if not isinstance(section, str) or section not in headings:
                error(f"Module {identifier}: report section is absent")
    if complete_modules == 0:
        error("No completed applicable module; non-applicability alone is not research")
    return {
        "mechanical_pass": not errors,
        "scope": "Offline structure, evidence substring and arithmetic checks; not a research verdict",
        "errors": errors, "warnings": warnings,
        "counts": {"sources": len(sources), "facts": len(facts), "calculations": len(calculations),
                   "complete_modules": complete_modules, "cited_identifiers": len(cited_ids)},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    initialize = commands.add_parser("init", help="Create a blank project; never overwrite")
    initialize.add_argument("--project", required=True)
    initialize.add_argument("--industry", required=True)
    initialize.add_argument("--region", required=True)
    initialize.add_argument("--as-of", required=True)
    initialize.add_argument("--mode", choices=sorted(MODES), default="full")
    calculator = commands.add_parser("calc", help="Safe Decimal arithmetic")
    calculator.add_argument("--expression", required=True)
    calculator.add_argument("--variables", default="{}", help="JSON object of decimal values")
    checker = commands.add_parser("check", help="Offline mechanical check; not a research verdict")
    checker.add_argument("--project", required=True)
    arguments = parser.parse_args(argv)
    try:
        if arguments.command == "init":
            result = init_project(arguments.project, arguments.industry, arguments.region, arguments.as_of, arguments.mode)
        elif arguments.command == "calc":
            variables = json.loads(arguments.variables)
            if not isinstance(variables, dict) or any(not isinstance(key, str) for key in variables):
                raise ValueError("variables must be a JSON object")
            value = safe_eval(arguments.expression, variables)
            result = {"value": str(value), "variables": variables, "precision": 40}
        else:
            result = check_project(arguments.project)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("mechanical_pass") is False else 0
    except (ValueError, TypeError, OSError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
