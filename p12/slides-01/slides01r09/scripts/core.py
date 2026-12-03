#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""slides-01 core implementation (pure standard library).

Responsibilities kept deliberately narrow: discover the input/output contract,
scaffold a valid partial result immediately, validate an agent-authored draft
with per-page evidence traceability, and deterministically produce an editable
PPTX (with real template inheritance when a template is supplied). It never
fabricates scientific content; gaps are recorded, not filled.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

STATUSES = ("ok", "partial", "insufficient_evidence", "input_error")
ROLES = {
    "title", "problem", "method", "result", "discussion", "limitations",
    "conclusion", "transition", "references",
}
KINDS = {"figure", "table", "data", "formula", "schematic", "text"}
FIDELITIES = {"verbatim", "paraphrase", "numeric_inference", "inference"}

MAX_FILE_BYTES = 2 * 1024 * 1024  # skip larger inputs, record degradations
DEFAULT_OUTPUT = Path("/app/output")
DEFAULT_INPUT = Path("/input")


# --------------------------------------------------------------------------
# JSON / filesystem helpers
# --------------------------------------------------------------------------

def ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def read_text(path: Path) -> tuple[str | None, str | None]:
    """Return (text, error). Tolerates BOM and broken encodings."""
    if not path.is_file():
        return None, f"missing: {path}"
    if path.stat().st_size > MAX_FILE_BYTES:
        return None, f"skipped (>{MAX_FILE_BYTES // (1024 * 1024)}MB): {path}"
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return path.read_text(encoding=enc, errors="strict"), None
        except (UnicodeDecodeError, OSError) as exc:
            last = str(exc)
    return path.read_text(encoding="utf-8", errors="replace"), last


def read_json(path: Path) -> tuple[object, str | None]:
    """Return (value, error). Broken JSON degrades instead of crashing."""
    text, err = read_text(path)
    if err:
        return None, err
    try:
        return json.loads(text), None
    except (ValueError, TypeError) as exc:
        return None, f"bad json: {exc}"


def write_json(path: Path, obj: object) -> bool:
    try:
        ensure_dir(path.parent)
        path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
        return True
    except OSError as exc:
        print(f"[write_json] failed {path}: {exc}", file=sys.stderr)
        return False


def xml_escape(value: str) -> str:
    return (value.replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;").replace("'", "&apos;"))


def now_ts() -> int:
    return int(time.time())


# --------------------------------------------------------------------------
# Contract discovery & scaffolding
# --------------------------------------------------------------------------

def discover_contract(case: dict) -> tuple[str, list[str], bool]:
    """Return (case_id, contract_keys, degraded). Never assumes fixed key names."""
    case = case if isinstance(case, dict) else {}
    case_id = str(case.get("case_id") or "unknown-case")
    contract = case.get("output_contract")
    degraded = False
    if isinstance(contract, dict):
        keys = [str(k) for k in contract.keys()]
        if not keys:
            degraded = True
    elif isinstance(contract, list):
        keys = [str(k) for k in contract]
        degraded = True
    else:
        keys = []
        degraded = True
    return case_id, keys, degraded


def _placeholder(value: object) -> object:
    """Mimic the declared type with an empty value (null / [] / {})."""
    if isinstance(value, str):
        low = value.lower()
        if any(t in low for t in ("list", "array", "[]", "seq")):
            return []
        if any(t in low for t in ("dict", "object", "map", "{}")):
            return {}
        return None
    if isinstance(value, dict):
        return {str(k): _placeholder(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_placeholder(v) for v in value]
    return None


def scaffold_result(case: dict, status: str = "partial") -> dict:
    """First legal deliverable: fill every contract key with an honest placeholder."""
    case_id, keys, degraded = discover_contract(case)
    contract = case.get("output_contract") if isinstance(case, dict) else None
    result: dict = {"case_id": case_id, "status": status if status in STATUSES else "partial"}
    if isinstance(contract, dict) and keys:
        for key, value in contract.items():
            result[str(key)] = _placeholder(value)
    elif keys:
        for key in keys:
            result[key] = None
    else:
        # Fallback seven-field envelope when no contract is provided.
        for key in ("editable_source", "export_artifact", "content_map",
                    "compliance_checks", "exceptions"):
            result[key] = None
    result.update({
        "sources": [],
        "uncertainty": [],
        "pending_human": [],
        "errors": [],
        "degradations": [],
        "evidence_map": [],
        "change_log": [],
        "runtime": {"started_at": now_ts(), "updated_at": now_ts()},
    })
    if degraded:
        result.setdefault("degradations", []).append(
            "output_contract absent or non-dict; used fallback keys")
    return result


def inventory_input(root: Path) -> list[dict]:
    """Deterministic scan of the input directory (sorted for repeatability)."""
    root = Path(root)
    items: list[dict] = []
    if not root.is_dir():
        return items
    for path in sorted(root.rglob("*")):
        if path.is_file():
            size = path.stat().st_size
            kind = _classify(path)
            items.append({
                "path": str(path.relative_to(root)).replace("\\", "/"),
                "bytes": size,
                "kind": kind,
                "skipped": size > MAX_FILE_BYTES,
            })
    return items


def _classify(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    if suffix in (".pptx", ".potx", ".ppt"):
        return "template"
    if suffix in (".png", ".jpg", ".jpeg", ".svg", ".gif", ".tif", ".tiff"):
        return "image"
    if suffix in (".md", ".txt", ".tex", ".json", ".yaml", ".yml", ".csv"):
        return "text"
    if suffix in (".docx", ".doc", ".xlsx", ".xls"):
        return "office"
    return "other"


# --------------------------------------------------------------------------
# PDF helpers (best-effort; platform pdf-text-tool is authoritative)
# --------------------------------------------------------------------------

def run_tool(argv: list[str], timeout: int = 30) -> bytes | None:
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout,
                              check=False, shell=False)
        if proc.returncode == 0:
            return proc.stdout
        return None
    except (OSError, subprocess.SubprocessError):
        return None


def pdf_page_count(path: Path) -> int:
    """Count pages. Returns -1 when not a PDF, 0 when undetermined."""
    path = Path(path)
    if not path.is_file():
        return -1
    raw = path.read_bytes()
    if not raw.startswith(b"%PDF"):
        return -1
    out = run_tool(["pdfinfo", str(path)])
    if out is not None:
        match = re.search(rb"Pages:\s*(\d+)", out)
        if match:
            return int(match.group(1))
    text = raw.decode("latin-1", "replace")
    pages = len(re.findall(r"/Type\s*/Page(?![s])", text))
    if pages == 0:
        # Compressed object streams hide /Type; report as undetermined.
        return 0
    return pages


def extract_pdf_text(path: Path) -> tuple[str | None, str | None]:
    """Best-effort plain text extraction; the platform pdf-text-tool is preferred."""
    path = Path(path)
    if not path.is_file():
        return None, f"missing: {path}"
    if path.stat().st_size > MAX_FILE_BYTES:
        return None, "skipped (too large)"
    out = run_tool(["pdftotext", "-layout", str(path), "-"])
    if out is not None:
        return out.decode("utf-8", "replace"), None
    return None, "pdftotext unavailable"


# --------------------------------------------------------------------------
# Draft validation (evidence traceability)
# --------------------------------------------------------------------------

def validate_draft(draft: object) -> list[dict]:
    findings: list[dict] = []
    draft = draft if isinstance(draft, dict) else {}
    slides = draft.get("slides")
    if not isinstance(slides, list) or not slides:
        findings.append({"level": "error", "page": None,
                         "message": "draft.slides must be a non-empty list"})
        return findings
    for slide in slides:
        if not isinstance(slide, dict):
            findings.append({"level": "error", "page": None,
                             "message": "each slide must be an object"})
            continue
        idx = slide.get("index")
        role = slide.get("role")
        claim = slide.get("claim")
        evidence = slide.get("evidence")
        if not isinstance(idx, int):
            findings.append({"level": "error", "page": idx,
                             "message": "slide.index must be an int"})
        if role not in ROLES:
            findings.append({"level": "error", "page": idx,
                             "message": f"role must be one of {sorted(ROLES)}"})
        if not isinstance(claim, str) or not claim.strip():
            findings.append({"level": "error", "page": idx,
                             "message": "claim must be a non-empty string"})
        if role not in ("title", "transition", "references"):
            if not isinstance(evidence, list) or not evidence:
                findings.append({"level": "error", "page": idx,
                                 "message": "content slide needs >=1 evidence entry"})
            else:
                for ev in evidence:
                    findings += _validate_evidence(idx, ev)
        # numeric-consistency heuristic: numbers+units in claim should hit a quote
        # unless the slide explicitly declares numeric_inference.
        if isinstance(claim, str) and _numbers_in(claim) and not slide.get("numeric_inference"):
            quoted = " ".join(_evidence_quotes(slide.get("evidence")))
            if not quoted or not _numbers_match(claim, quoted):
                findings.append({"level": "warning", "page": idx,
                                 "message": "claim contains numbers/units not found verbatim "
                                            "in any quote; set numeric_inference or fix quote"})
    return findings


def _evidence_quotes(evidence: object) -> list[str]:
    if not isinstance(evidence, list):
        return []
    out = []
    for ev in evidence:
        if isinstance(ev, dict) and isinstance(ev.get("quote"), str):
            out.append(ev["quote"])
    return out


def _validate_evidence(idx: int, ev: object) -> list[dict]:
    findings: list[dict] = []
    if not isinstance(ev, dict):
        return [{"level": "error", "page": idx, "message": "evidence entry must be an object"}]
    for field in ("source_id", "locator", "quote"):
        value = ev.get(field)
        if not isinstance(value, str) or not value.strip():
            findings.append({"level": "error", "page": idx,
                             "message": f"evidence.{field} must be a non-empty string"})
    kind = ev.get("kind")
    if kind not in KINDS:
        findings.append({"level": "error", "page": idx,
                         "message": f"evidence.kind must be one of {sorted(KINDS)}"})
    fidelity = ev.get("fidelity")
    if fidelity not in FIDELITIES:
        findings.append({"level": "error", "page": idx,
                         "message": f"evidence.fidelity must be one of {sorted(FIDELITIES)}"})
    if ev.get("fidelity") in ("numeric_inference", "inference"):
        # allowed, but the claim must not present inferred numbers as verbatim.
        pass
    return findings


_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?\s*(?:%|[A-Za-zµμÅ×/·°-]{1,8})?")


def _numbers_in(text: str) -> bool:
    return bool(re.search(r"\d", text))


def _numbers_match(claim: str, quoted: str) -> bool:
    for token in _NUM_RE.findall(claim):
        token = token.strip()
        if token and token not in quoted:
            return False
    return True


# --------------------------------------------------------------------------
# result.json validation
# --------------------------------------------------------------------------

def validate_result(result: dict, contract_keys: list[str]) -> list[dict]:
    findings: list[dict] = []
    if not isinstance(result, dict):
        return [{"level": "error", "page": None, "message": "result must be an object"}]
    for field in ("case_id", "status"):
        if not result.get(field):
            findings.append({"level": "error", "page": None,
                             "message": f"result.{field} is missing"})
    if result.get("status") not in STATUSES:
        findings.append({"level": "error", "page": None,
                         "message": f"status must be one of {STATUSES}"})
    for key in contract_keys:
        if key not in result:
            findings.append({"level": "error", "page": None,
                             "message": f"contract key missing in result: {key}"})
    return findings


# --------------------------------------------------------------------------
# PPTX generation (deterministic; stdlib zip + XML)
# --------------------------------------------------------------------------

def build_pptx(draft: dict, out_path: Path, template_path: Path | None = None):
    """Return (ok, error, info). Uses template when a valid .pptx is supplied."""
    out_path = Path(out_path)
    ensure_dir(out_path.parent)
    if template_path and Path(template_path).is_file() and zipfile.is_zipfile(template_path):
        return _build_from_template(draft, out_path, Path(template_path))
    return _build_from_scratch(draft, out_path)


def _slide_payloads(draft: dict) -> list[dict]:
    slides = draft.get("slides") or []
    out = []
    for slide in slides:
        if not isinstance(slide, dict):
            continue
        title = (slide.get("title") or slide.get("claim") or "").strip()
        points = []
        raw_points = slide.get("points") or slide.get("key_points") or []
        if isinstance(raw_points, str):
            raw_points = [raw_points]
        for point in raw_points:
            if isinstance(point, str) and point.strip():
                points.append(point.strip())
        if not points and slide.get("claim") and slide.get("claim") != title:
            points.append(slide["claim"].strip())
        out.append({
            "index": slide.get("index"),
            "role": slide.get("role") or "result",
            "title": title,
            "points": points[:6],
            "notes": (slide.get("speaker_notes") or "").strip(),
        })
    return out


# --- from scratch (self-contained minimal valid deck) ----------------------

def _build_from_scratch(draft: dict, out_path: Path):
    payloads = _slide_payloads(draft)
    if not payloads:
        return False, "no valid slides to render", {}
    # Deterministic ordering: keep draft order, but renumber by position.
    parts: dict[str, bytes] = {}
    slide_count = len(payloads)

    content_types = [_CT_DEFAULTS]
    for n in range(1, slide_count + 1):
        content_types.append(
            f'<Override PartName="/ppt/slides/slide{n}.xml" '
            f'ContentType="application/vnd.openxmlformats-officedocument.'
            f'presentationml.slide+xml"/>')
        content_types.append(
            f'<Override PartName="/ppt/notesSlides/notesSlide{n}.xml" '
            f'ContentType="application/vnd.openxmlformats-officedocument.'
            f'presentationml.notesSlide+xml"/>')
    content_types += _CT_OVERRIDES
    parts["[Content_Types].xml"] = ("<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>"
                                    f"<Types xmlns=\"{CT_NS}\">{''.join(content_types)}</Types>").encode("utf-8")
    parts["_rels/.rels"] = _ROOT_RELS.encode("utf-8")

    sld_ids = "".join(
        f'<p:sldId id="{255 + n}" r:id="rId{n + 2}"/>' for n in range(1, slide_count + 1))
    notes_ids = "".join(
        f'<p:notesMasterId r:id="rId{slide_count + 2}"/>')  # single notes master
    pres_xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<p:presentation xmlns:a="{A_NS}" xmlns:r="{R_NS}" xmlns:p="{P_NS}">'
                f'<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
                f'<p:notesMasterIdLst>{notes_ids}</p:notesMasterIdLst>'
                f'<p:sldIdLst>{sld_ids}</p:sldIdLst>'
                f'<p:sldSz cx="12192000" cy="6858000" type="screen16x9"/>'
                f'<p:notesSz cx="6858000" cy="9144000"/>'
                f'</p:presentation>')
    parts["ppt/presentation.xml"] = pres_xml.encode("utf-8")

    rels = ['<Relationship Id="rId1" Type="%s/slideMaster" Target="slideMasters/slideMaster1.xml"/>' % R_NS,
            '<Relationship Id="rId2" Type="%s/theme" Target="theme/theme1.xml"/>' % R_NS,
            '<Relationship Id="rId3" Type="%s/notesMaster" Target="notesMasters/notesMaster1.xml"/>' % R_NS]
    for n in range(1, slide_count + 1):
        rels.append(f'<Relationship Id="rId{n + 2}" Type="{R_NS}/slide" '
                    f'Target="slides/slide{n}.xml"/>')
    for n in range(1, slide_count + 1):
        rels.append(f'<Relationship Id="rId{slide_count + n + 2}" Type="{R_NS}/notesSlide" '
                    f'Target="notesSlides/notesSlide{n}.xml"/>')
    parts["ppt/_rels/presentation.xml.rels"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{REL_NS}">{"".join(rels)}</Relationships>').encode("utf-8")

    parts["ppt/theme/theme1.xml"] = _THEME_XML.encode("utf-8")
    parts["ppt/slideMasters/slideMaster1.xml"] = _MASTER_XML.encode("utf-8")
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _MASTER_RELS.encode("utf-8")
    parts["ppt/slideLayouts/slideLayout1.xml"] = _LAYOUT_XML.encode("utf-8")
    parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = _LAYOUT_RELS.encode("utf-8")
    parts["ppt/notesMasters/notesMaster1.xml"] = _NOTES_MASTER_XML.encode("utf-8")
    parts["ppt/notesMasters/_rels/notesMaster1.xml.rels"] = _NOTES_MASTER_RELS.encode("utf-8")

    for n, payload in enumerate(payloads, start=1):
        parts[f"ppt/slides/slide{n}.xml"] = _slide_xml(payload, from_scratch=True).encode("utf-8")
        parts[f"ppt/slides/_rels/slide{n}.xml.rels"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="{REL_NS}">'
            f'<Relationship Id="rId1" Type="{R_NS}/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
            f'<Relationship Id="rId2" Type="{R_NS}/notesSlide" Target="../notesSlides/notesSlide{n}.xml"/>'
            f'</Relationships>').encode("utf-8")
        parts[f"ppt/notesSlides/notesSlide{n}.xml"] = _notes_slide_xml(payload).encode("utf-8")
        parts[f"ppt/notesSlides/_rels/notesSlide{n}.xml.rels"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="{REL_NS}">'
            f'<Relationship Id="rId1" Type="{R_NS}/notesMaster" Target="../notesMasters/notesMaster1.xml"/>'
            f'<Relationship Id="rId2" Type="{R_NS}/slide" Target="../slides/slide{n}.xml"/>'
            f'</Relationships>').encode("utf-8")

    _write_zip(out_path, parts)
    return True, None, {"slides": slide_count, "inherited_template": False}


# --- from template (keep master/layout/theme; reuse real placeholders) -----

def _build_from_template(draft: dict, out_path: Path, template_path: Path):
    payloads = _slide_payloads(draft)
    if not payloads:
        return False, "no valid slides to render", {}
    try:
        src = zipfile.ZipFile(template_path)
        names = set(src.namelist())
    except (OSError, zipfile.BadZipFile) as exc:
        return False, f"cannot read template: {exc}", {}

    try:
        pres_xml = src.read("ppt/presentation.xml").decode("utf-8", "replace")
        pres_rels = src.read("ppt/_rels/presentation.xml.rels").decode("utf-8", "replace")
    except KeyError as exc:
        return False, f"template missing required part: {exc}", {}

    layouts = [n for n in names if re.fullmatch(r"ppt/slideLayouts/slideLayout\d+\.xml", n)]
    layouts.sort(key=_layout_sort_key)
    chosen = _choose_layout(src, layouts)
    if chosen is None:
        return False, "template has no usable slide layout", {}
    layout_path, placeholders = chosen

    # Build new parts over the template's existing parts (theme/master/layouts kept).
    parts: dict[str, bytes] = {}
    for name in names:
        if name.startswith("ppt/slides/") or name.startswith("ppt/notesSlides/"):
            continue  # replaced below
        try:
            parts[name] = src.read(name)
        except KeyError:
            continue

    # Rewrite presentation.xml: replace the sldIdLst (and drop stale slide rels).
    old_sld_lst = re.search(r"<p:sldIdLst>.*?</p:sldIdLst>", pres_xml, re.S)
    new_sld_ids = "".join(
        f'<p:sldId id="{255 + n}" r:id="rId{900 + n}"/>' for n in range(1, len(payloads) + 1))
    new_lst = f"<p:sldIdLst>{new_sld_ids}</p:sldIdLst>"
    if old_sld_lst:
        pres_xml = pres_xml[:old_sld_lst.start()] + new_lst + pres_xml[old_sld_lst.end():]
    else:
        pres_xml = pres_xml.replace("</p:presentation>", new_lst + "</p:presentation>")
    parts["ppt/presentation.xml"] = pres_xml.encode("utf-8")

    # Drop stale slide relationships and append fresh ones.
    pres_rels = _drop_stale_rels(pres_rels,
                                 {f"{R_NS}/slide", f"{R_NS}/notesSlide"})
    extra = "".join(
        f'<Relationship Id="rId{900 + n}" Type="{R_NS}/slide" Target="slides/slide{n}.xml"/>'
        for n in range(1, len(payloads) + 1))
    pres_rels = pres_rels.replace("</Relationships>", extra + "</Relationships>")
    parts["ppt/_rels/presentation.xml.rels"] = pres_rels.encode("utf-8")

    # Remove stale slide/notes entries from Content_Types, add fresh slide overrides.
    ct = parts.get("[Content_Types].xml", b"").decode("utf-8", "replace")
    ct = re.sub(r'<Override PartName="/ppt/slides/[^"]+"/>', "", ct)
    ct = re.sub(r'<Override PartName="/ppt/notesSlides/[^"]+"/>', "", ct)
    overrides = "".join(
        f'<Override PartName="/ppt/slides/slide{n}.xml" '
        f'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        for n in range(1, len(payloads) + 1))
    ct = ct.replace("</Types>", overrides + "</Types>")
    parts["[Content_Types].xml"] = ct.encode("utf-8")

    # Slide parts live under ppt/slides/, so layout targets must be relative
    # (../slideLayouts/...), not package-root absolute.
    layout_target = "../" + layout_path.removeprefix("ppt/")
    for n, payload in enumerate(payloads, start=1):
        parts[f"ppt/slides/slide{n}.xml"] = _template_slide_xml(payload, placeholders).encode("utf-8")
        parts[f"ppt/slides/_rels/slide{n}.xml.rels"] = (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="{REL_NS}">'
            f'<Relationship Id="rId1" Type="{R_NS}/slideLayout" Target="{layout_target}"/>'
            f'</Relationships>').encode("utf-8")

    _write_zip(out_path, parts)
    return True, None, {"slides": len(payloads), "inherited_template": True,
                        "layout": layout_path}


def _write_zip(out_path: Path, parts: dict[str, bytes]) -> None:
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        # stable order for deterministic output
        for name in sorted(parts.keys()):
            zf.writestr(name, parts[name])


def _layout_sort_key(name: str) -> tuple[int, int]:
    match = re.search(r"slideLayout(\d+)\.xml", name)
    return (0, int(match.group(1))) if match else (1, 0)


def _choose_layout(src: zipfile.ZipFile, layouts: list[str]):
    """Prefer title+body, then title+subtitle, then any layout with placeholders."""
    candidates = []
    for layout in layouts:
        text = src.read(layout).decode("utf-8", "replace")
        placeholders = _extract_placeholders(text)
        if placeholders:
            candidates.append((layout, placeholders))
    if not candidates:
        return None
    def score(item):
        types = {ph["type"] for ph in item[1]}
        s = 0
        if "title" in types or "ctrTitle" in types:
            s += 4
        if "body" in types or "obj" in types:
            s += 3
        if "subTitle" in types:
            s += 2
        return -s
    candidates.sort(key=score)
    return candidates[0]


def _extract_placeholders(layout_xml: str) -> list[dict]:
    out = []
    root = ET.fromstring(layout_xml)
    for ph in root.iter(f"{{{P_NS}}}ph"):
        ptype = ph.get("type")
        idx = ph.get("idx")
        if ptype:
            out.append({"type": ptype, "idx": idx})
    return out


def _drop_stale_rels(rels_xml: str, drop_types: set[str]) -> str:
    """Drop relationships whose exact Type value matches (no substring match,
    so slideMaster / slideLayout relationships are preserved)."""
    out_lines = []
    for line in rels_xml.splitlines():
        match = re.search(r'Type="([^"]+)"', line)
        if match and match.group(1) in drop_types:
            continue
        out_lines.append(line)
    return "\n".join(out_lines)


# --- slide XML builders ----------------------------------------------------

def _slide_xml(payload: dict, from_scratch: bool) -> str:
    title = payload.get("title") or ""
    points = payload.get("points") or []
    shapes = _title_shape(2, title, from_scratch)
    if points:
        shapes += _body_shape(3, points, from_scratch)
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:sld xmlns:a="{A_NS}" xmlns:r="{R_NS}" xmlns:p="{P_NS}">'
            f'<p:cSld><p:spTree>'
            f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            f'<p:grpSpPr/>{shapes}'
            f'</p:spTree></p:cSld>'
            f'<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


def _template_slide_xml(payload: dict, placeholders: list[dict]) -> str:
    title = payload.get("title") or ""
    points = payload.get("points") or []
    shapes = []
    shape_id = 2
    used_body = False
    for ph in placeholders:
        ptype = ph["type"]
        idx = ph.get("idx")
        if ptype in ("title", "ctrTitle"):
            shapes.append(_ph_shape(shape_id, ptype, idx, "Title",
                                    [title] if title else [], bulleted=False))
            shape_id += 1
        elif ptype in ("body", "obj") and not used_body:
            shapes.append(_ph_shape(shape_id, ptype, idx, "Content",
                                    points, bulleted=True))
            shape_id += 1
            used_body = True
        elif ptype == "subTitle" and payload.get("role") == "title":
            claim = (payload.get("points") or [""])[0] if payload.get("points") else ""
            shapes.append(_ph_shape(shape_id, ptype, idx, "Subtitle",
                                    [claim] if claim else [], bulleted=False))
            shape_id += 1
    if not shapes:
        shapes.append(_ph_shape(2, "body", "1", "Content", points, bulleted=True))
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:sld xmlns:a="{A_NS}" xmlns:r="{R_NS}" xmlns:p="{P_NS}">'
            f'<p:cSld><p:spTree>'
            f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            f'<p:grpSpPr/>{''.join(shapes)}'
            f'</p:spTree></p:cSld>'
            f'<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


def _title_shape(shape_id: int, title: str, from_scratch: bool) -> str:
    size = ' sz="2800" b="1"' if from_scratch else ''
    paras = "".join(
        f'<a:p><a:r><a:rPr lang="en-US"{size}/><a:t>{xml_escape(line)}</a:t></a:r></a:p>'
        for line in (title.splitlines() or [""]))
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="Title"/><p:cNvSpPr/>'
            f'<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>')


def _body_shape(shape_id: int, points: list[str], from_scratch: bool) -> str:
    size = ' sz="1800"' if from_scratch else ''
    paras = "".join(
        f'<a:p><a:pPr marL="285750" indent="-285750">'
        f'<a:buFont typeface="Arial"/><a:buChar char="&#8226;"/></a:pPr>'
        f'<a:r><a:rPr lang="en-US"{size}/><a:t>{xml_escape(line)}</a:t></a:r></a:p>'
        for line in points)
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="Content"/><p:cNvSpPr/>'
            f'<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>')


def _ph_shape(shape_id: int, ptype: str, idx: str | None, name: str,
              lines: list[str], bulleted: bool) -> str:
    idx_attr = f' idx="{xml_escape(str(idx))}"' if idx else ""
    paras = ""
    for line in lines or [""]:
        if bulleted:
            paras += (f'<a:p><a:pPr marL="285750" indent="-285750">'
                      f'<a:buChar char="&#8226;"/></a:pPr>'
                      f'<a:r><a:rPr lang="en-US"/><a:t>{xml_escape(line)}</a:t></a:r></a:p>')
        else:
            paras += (f'<a:p><a:r><a:rPr lang="en-US"/><a:t>{xml_escape(line)}</a:t></a:r></a:p>')
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{xml_escape(name)}"/>'
            f'<p:cNvSpPr/><p:nvPr><p:ph type="{xml_escape(ptype)}"{idx_attr}/></p:nvPr></p:nvSpPr>'
            f'<p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>')


def _notes_slide_xml(payload: dict) -> str:
    notes = payload.get("notes") or ""
    paras = "".join(
        f'<a:p><a:r><a:rPr lang="en-US" sz="1400"/><a:t>{xml_escape(line)}</a:t></a:r></a:p>'
        for line in (notes.splitlines() or [""]))
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:notes xmlns:a="{A_NS}" xmlns:r="{R_NS}" xmlns:p="{P_NS}">'
            f'<p:cSld><p:spTree>'
            f'<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            f'<p:grpSpPr/>'
            f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes"/><p:cNvSpPr/>'
            f'<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/>{paras}</p:txBody></p:sp>'
            f'</p:spTree></p:cSld>'
            f'<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:notes>')


def validate_pptx(path: Path) -> tuple[bool, str | None]:
    path = Path(path)
    if not path.is_file():
        return False, "missing file"
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad:
                return False, f"corrupt member: {bad}"
            names = set(zf.namelist())
            if "ppt/presentation.xml" not in names:
                return False, "ppt/presentation.xml missing"
            ET.fromstring(zf.read("ppt/presentation.xml"))
            slides = [n for n in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
            if not slides:
                return False, "no slides"
            for slide in sorted(slides):
                ET.fromstring(zf.read(slide))
        return True, None
    except (OSError, zipfile.BadZipFile, ET.ParseError) as exc:
        return False, str(exc)


# --------------------------------------------------------------------------
# Finalize: merge draft + artifacts into the contract result
# --------------------------------------------------------------------------

def ensure_list(result: dict, key: str) -> list:
    value = result.get(key)
    if not isinstance(value, list):
        value = []
        result[key] = value
    return value


def fill_contract(result: dict, draft: dict, pptx: str | None, pdf: str | None) -> dict:
    """Best-effort mapping of artifacts onto the runtime contract keys."""
    result = dict(result)
    slides = draft.get("slides") if isinstance(draft, dict) else None
    emap = []
    if isinstance(slides, list):
        for slide in slides:
            if not isinstance(slide, dict):
                continue
            emap.append({
                "page_id": slide.get("index"),
                "role": slide.get("role"),
                "claim": slide.get("claim"),
                "evidence": slide.get("evidence") or [],
                "numeric_inference": bool(slide.get("numeric_inference")),
                "speaker_notes": slide.get("speaker_notes"),
            })
    result["evidence_map"] = emap
    ensure_list(result, "content_map").extend(
        [{"index": s.get("index"), "role": s.get("role"), "claim": s.get("claim"),
          "points": s.get("points")} for s in (slides or []) if isinstance(s, dict)])
    if pptx:
        result["editable_source"] = pptx
    if pdf:
        result["export_artifact"] = pdf

    # Fuzzy-fill any other contract keys that were left as placeholders.
    changed = []
    for key, value in list(result.items()):
        if key in ("editable_source", "export_artifact", "content_map", "evidence_map"):
            continue
        low = key.lower()
        if pptx and any(t in low for t in ("source", "editable", "pptx", "present", "slide_file")):
            if result.get(key) in (None, "", []):
                result[key] = pptx
                changed.append(key)
        elif pdf and any(t in low for t in ("export", "pdf", "render", "preview", "artifact")):
            if result.get(key) in (None, "", []):
                result[key] = pdf
                changed.append(key)
        elif any(t in low for t in ("content", "map", "outline", "structure")):
            if result.get(key) in (None, "", []):
                result[key] = result.get("content_map", [])
                changed.append(key)
        elif any(t in low for t in ("compliance", "check", "valid")):
            if result.get(key) in (None, "", []):
                result[key] = result.get("compliance_checks", [])
                changed.append(key)
    if changed:
        result.setdefault("change_log", []).append(
            {"at": now_ts(), "action": "contract_fill", "keys": changed})
    result["runtime"]["updated_at"] = now_ts()
    return result


# --------------------------------------------------------------------------
# Static OOXML parts (from-scratch deck)
# --------------------------------------------------------------------------

_CT_DEFAULTS = (
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>')

_CT_OVERRIDES = (
    '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
    '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
    '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
    '<Override PartName="/ppt/notesMasters/notesMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml"/>'
    '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>')

_ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<Relationships xmlns="{REL_NS}">'
    f'<Relationship Id="rId1" Type="{R_NS}/officeDocument" Target="ppt/presentation.xml"/>'
    f'</Relationships>')

_THEME_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<a:theme xmlns:a="{A_NS}" name="Slides Theme">'
    '<a:themeElements>'
    '<a:clrScheme name="Office">'
    '<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
    '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
    '<a:dk2><a:srgbClr val="1F497D"/></a:dk2>'
    '<a:lt2><a:srgbClr val="EEECE1"/></a:lt2>'
    '<a:accent1><a:srgbClr val="4F81BD"/></a:accent1>'
    '<a:accent2><a:srgbClr val="C0504D"/></a:accent2>'
    '<a:accent3><a:srgbClr val="9BBB59"/></a:accent3>'
    '<a:accent4><a:srgbClr val="8064A2"/></a:accent4>'
    '<a:accent5><a:srgbClr val="4BACC6"/></a:accent5>'
    '<a:accent6><a:srgbClr val="F79646"/></a:accent6>'
    '<a:hlink><a:srgbClr val="0000FF"/></a:hlink>'
    '<a:folHlink><a:srgbClr val="800080"/></a:folHlink>'
    '</a:clrScheme>'
    '<a:fontScheme name="Office">'
    '<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>'
    '<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>'
    '</a:fontScheme>'
    '<a:fmtScheme name="Office">'
    '<a:fillStyleLst>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '</a:fillStyleLst>'
    '<a:lnStyleLst>'
    '<a:ln w="6350" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
    '<a:ln w="12700" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
    '<a:ln w="19050" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
    '</a:lnStyleLst>'
    '<a:effectStyleLst>'
    '<a:effectStyle><a:effectLst/></a:effectStyle>'
    '<a:effectStyle><a:effectLst/></a:effectStyle>'
    '<a:effectStyle><a:effectLst/></a:effectStyle>'
    '</a:effectStyleLst>'
    '<a:bgFillStyleLst>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    '</a:bgFillStyleLst>'
    '</a:fmtScheme>'
    '</a:themeElements>'
    '</a:theme>')

_MASTER_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<p:sldMaster xmlns:a="{A_NS}" xmlns:r="{R_NS}" xmlns:p="{P_NS}">'
    '<p:cSld><p:bg><p:bgPr>'
    '<a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/>'
    '</p:bgPr></p:bg>'
    '<p:spTree>'
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr/>'
    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title Placeholder 1"/><p:cNvSpPr/>'
    '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="685800" y="274320"/><a:ext cx="10515600" cy="1325560"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/>'
    '<a:p><a:r><a:rPr lang="en-US" sz="2800" b="1"/><a:t>Title</a:t></a:r></a:p>'
    '</p:txBody></p:sp>'
    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body Placeholder 2"/><p:cNvSpPr/>'
    '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="685800" y="1828800"/><a:ext cx="10515600" cy="4626360"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/>'
    '<a:p><a:r><a:rPr lang="en-US" sz="1800"/><a:t>Body</a:t></a:r></a:p>'
    '</p:txBody></p:sp>'
    '</p:spTree></p:cSld>'
    '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
    'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" '
    'hlink="hlink" folHlink="folHlink"/>'
    '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
    '</p:sldMaster>')

_MASTER_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<Relationships xmlns="{REL_NS}">'
    f'<Relationship Id="rId1" Type="{R_NS}/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
    f'<Relationship Id="rId2" Type="{R_NS}/theme" Target="../theme/theme1.xml"/>'
    f'</Relationships>')

_LAYOUT_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<p:sldLayout xmlns:a="{A_NS}" xmlns:r="{R_NS}" xmlns:p="{P_NS}" type="title" preserve="1">'
    '<p:cSld name="Title and Content">'
    '<p:spTree>'
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr/>'
    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr/>'
    '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="685800" y="274320"/><a:ext cx="10515600" cy="1325560"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/>'
    '<a:p><a:r><a:rPr lang="en-US" sz="2800" b="1"/><a:t>Title</a:t></a:r></a:p>'
    '</p:txBody></p:sp>'
    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Content Placeholder 2"/><p:cNvSpPr/>'
    '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="685800" y="1828800"/><a:ext cx="10515600" cy="4626360"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/>'
    '<a:p><a:r><a:rPr lang="en-US" sz="1800"/><a:t>Content</a:t></a:r></a:p>'
    '</p:txBody></p:sp>'
    '</p:spTree></p:cSld>'
    '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>'
    '</p:sldLayout>')

_LAYOUT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<Relationships xmlns="{REL_NS}">'
    f'<Relationship Id="rId1" Type="{R_NS}/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
    f'</Relationships>')

_NOTES_MASTER_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<p:notesMaster xmlns:a="{A_NS}" xmlns:r="{R_NS}" xmlns:p="{P_NS}">'
    '<p:cSld><p:spTree>'
    '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
    '<p:grpSpPr/>'
    '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Slide Placeholder"/><p:cNvSpPr/>'
    '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/>'
    '<p:txBody><a:bodyPr/><a:lstStyle/></p:txBody></p:sp>'
    '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Body Placeholder"/><p:cNvSpPr/>'
    '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr></p:nvSpPr>'
    '<p:spPr><a:xfrm><a:off x="685800" y="914400"/><a:ext cx="10515600" cy="6217920"/></a:xfrm></p:spPr>'
    '<p:txBody><a:bodyPr/><a:lstStyle/>'
    '<a:p><a:r><a:rPr lang="en-US" sz="1400"/><a:t>Notes</a:t></a:r></a:p>'
    '</p:txBody></p:sp>'
    '</p:spTree></p:cSld>'
    '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
    'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" '
    'hlink="hlink" folHlink="folHlink"/>'
    '</p:notesMaster>')

_NOTES_MASTER_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    f'<Relationships xmlns="{REL_NS}">'
    f'<Relationship Id="rId1" Type="{R_NS}/theme" Target="../theme/theme1.xml"/>'
    f'</Relationships>')
