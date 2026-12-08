"""
backend/app/tools/sanitizer.py

Server-side sanitization gate for every declarative visual Agent 3 generates.
Nothing with is_sanitized=False is allowed to leave agent_personalizer.py.

Implementation note: SVG sanitization is done via a pure-Python allowlist walk over
a parsed XML tree (using defusedxml, not the stdlib xml.etree, to avoid XXE/billion-
laughs attacks on untrusted input) rather than shelling out to a Node DOMPurify
subprocess. This keeps sanitize_visual() synchronous and dependency-free of a Node
runtime on the backend — the frontend's MermaidRenderer.tsx additionally re-renders
with securityLevel:'strict' as a second layer, and SVG output here is inert markup
with no <script>/event-handler capability by construction, so no further client-side
sanitization pass is required for that path.

Requires `defusedxml` — add to requirements.txt if not already present.
"""

import json
import re

import defusedxml.ElementTree as ET
from xml.etree.ElementTree import Element  # type: only used for typing; parsing goes through defusedxml

from app.schemas.course_schemas import VisualSpec, VisualType

PLOTLY_ALLOWED_KEYS = {"data", "layout", "config"}   # Schema bound — reject anything else

# ----------------------------------------------------------------------------------
# SVG sanitization
# ----------------------------------------------------------------------------------

_ALLOWED_SVG_TAGS = {
    "svg", "g", "path", "circle", "rect", "line", "polyline", "polygon", "ellipse",
    "text", "tspan", "textpath", "defs", "marker", "lineargradient", "radialgradient",
    "stop", "title", "desc", "use", "clippath", "symbol", "pattern", "mask", "filter",
    "fecolormatrix", "fegaussianblur", "femerge", "femergenode", "feoffset", "fecomponenttransfer",
    "fefunca", "fefuncr", "fefuncg", "fefuncb", "polyline", "image",
}

# Tags that must never survive sanitization regardless of allowlist logic elsewhere —
# checked explicitly as a defense-in-depth belt-and-suspenders measure.
_HARD_BLOCKED_SVG_TAGS = {"script", "foreignobject", "iframe", "object", "embed", "animate", "set"}


def _local_name(tag: str) -> str:
    """Strips the XML namespace URI from an ElementTree tag/attribute name and
    lowercases it, e.g. '{http://www.w3.org/2000/svg}path' -> 'path'."""
    return tag.split("}")[-1].lower() if "}" in tag else tag.lower()


def _is_safe_uri(value: str) -> bool:
    """Only bare internal fragment references (#someId) are permitted for href/
    xlink:href — no http(s), no protocol-relative //, no javascript:, no data:."""
    return value.strip().startswith("#")


def _sanitize_element(elem: Element) -> bool:
    """
    Recursively strips disallowed attributes from `elem` in place and drops any
    disallowed descendant subtrees entirely. Returns False if `elem` itself is
    disallowed and must be removed by its caller (the root call handles this via
    an explicit check; child removal happens here).
    """
    tag = _local_name(elem.tag)
    if tag in _HARD_BLOCKED_SVG_TAGS or tag not in _ALLOWED_SVG_TAGS:
        return False

    for attr_name in list(elem.attrib.keys()):
        local_attr = _local_name(attr_name)
        value = elem.attrib[attr_name]

        if local_attr.startswith("on"):  # onload, onclick, onerror, onmouseover, ...
            del elem.attrib[attr_name]
            continue

        if local_attr == "href":
            if not _is_safe_uri(value):
                del elem.attrib[attr_name]
            continue

        if local_attr == "style":
            lowered = value.lower()
            if "url(" in lowered or "expression(" in lowered or "javascript:" in lowered:
                del elem.attrib[attr_name]
            continue

    for child in list(elem):
        if not _sanitize_element(child):
            elem.remove(child)

    return True


def _sanitize_svg(raw_svg: str) -> str:
    """
    Parses raw_svg with defusedxml (XXE-safe), walks the tree dropping any
    disallowed tag/attribute, and re-serializes. Raises ValueError on malformed
    input or a root element that isn't <svg>.
    """
    try:
        root = ET.fromstring(raw_svg)
    except ET.ParseError as exc:
        raise ValueError(f"Malformed SVG, cannot sanitize: {exc}") from exc

    if _local_name(root.tag) != "svg":
        raise ValueError("SVG root element must be <svg>")

    if not _sanitize_element(root):
        raise ValueError("Root <svg> element was rejected during sanitization")

    import xml.etree.ElementTree as _ETStdlib  # serialization only — safe, no parsing of untrusted input

    return _ETStdlib.tostring(root, encoding="unicode")


# ----------------------------------------------------------------------------------
# Mermaid strict-mode validation
# ----------------------------------------------------------------------------------

_ALLOWED_MERMAID_DIAGRAM_TYPES = {
    "flowchart", "graph", "sequencediagram", "statediagram-v2", "statediagram",
    "classdiagram", "erdiagram", "journey", "gantt", "pie", "mindmap", "timeline",
}

# Each pattern targets a known Mermaid/HTML injection vector: `click` directives can
# bind arbitrary callback names, and raw HTML-ish fragments in node labels can smuggle
# script execution even under securityLevel:'strict' in some renderer versions.
_MERMAID_DANGEROUS_PATTERNS = [
    re.compile(r"\bclick\s+\S+", re.IGNORECASE),
    re.compile(r"<\s*script\b", re.IGNORECASE),
    re.compile(r"\bon\w+\s*=", re.IGNORECASE),
    re.compile(r"javascript:", re.IGNORECASE),
    re.compile(r"<\s*iframe\b", re.IGNORECASE),
    re.compile(r"\bhref\s*=", re.IGNORECASE),
]


def _validate_mermaid_strict(raw_mermaid: str) -> str:
    """
    Confirms the diagram type is in an allowlist and rejects any `click` directive
    or raw HTML/script injection inside node labels. The frontend additionally
    renders with securityLevel:'strict' as a second layer of defense.
    """
    stripped = raw_mermaid.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()

    if not stripped:
        raise ValueError("Empty Mermaid diagram source")

    first_line = stripped.splitlines()[0].strip().lower()
    diagram_type = first_line.split()[0] if first_line else ""
    if diagram_type not in _ALLOWED_MERMAID_DIAGRAM_TYPES:
        raise ValueError(f"Unsupported or missing Mermaid diagram type: {diagram_type!r}")

    for pattern in _MERMAID_DANGEROUS_PATTERNS:
        if pattern.search(stripped):
            raise ValueError(f"Mermaid source contains disallowed content ({pattern.pattern!r})")

    return stripped


# ----------------------------------------------------------------------------------
# Plotly schema-bound validation
# ----------------------------------------------------------------------------------

# Substrings that indicate an attempt to smuggle executable JS or reach outside the
# declarative chart-spec surface, regardless of which top-level key they appear under.
_PLOTLY_DISALLOWED_SUBSTRINGS = ("__proto__", "constructor(", "eval(", "function(", "<script")

# Plotly's built-in slider/updatemenu "method" values — anything else would either be
# invalid or (in principle) a custom-handler injection vector.
_PLOTLY_ALLOWED_CONTROL_METHODS = {"animate", "restyle", "relayout", "update", "skip"}


def _validate_plotly_schema(raw_json: str) -> str:
    """
    Parses raw_json, asserts top-level keys are a subset of PLOTLY_ALLOWED_KEYS,
    rejects custom modebar button injection and other known JS-smuggling vectors,
    and bounds-checks any slider/updatemenu control methods against Plotly's
    built-in set. Returns a re-serialized, validated JSON string.
    """
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Malformed Plotly spec JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise ValueError("Plotly spec must be a JSON object")

    extra_keys = set(parsed.keys()) - PLOTLY_ALLOWED_KEYS
    if extra_keys:
        raise ValueError(f"Plotly spec has disallowed top-level keys: {sorted(extra_keys)}")

    serialized_lower = json.dumps(parsed).lower()
    for bad in _PLOTLY_DISALLOWED_SUBSTRINGS:
        if bad in serialized_lower:
            raise ValueError(f"Plotly spec contains disallowed content: {bad!r}")

    config = parsed.get("config", {})
    if config is not None:
        if not isinstance(config, dict):
            raise ValueError("Plotly 'config' must be an object")
        if "modeBarButtonsToAdd" in config:
            # Custom modebar buttons carry arbitrary onclick handlers — a known
            # Plotly XSS vector. Removal (custom modeBarButtonsToRemove) is fine.
            raise ValueError("Custom modebar buttons ('modeBarButtonsToAdd') are not permitted")

    layout = parsed.get("layout", {})
    if layout is not None:
        if not isinstance(layout, dict):
            raise ValueError("Plotly 'layout' must be an object")
        _validate_control_methods(layout.get("sliders", []), "sliders")
        _validate_control_methods(layout.get("updatemenus", []), "updatemenus")

    return json.dumps(parsed)


def _validate_control_methods(controls: list, field_name: str) -> None:
    """Walks layout.sliders / layout.updatemenus entries and asserts every
    step/button's `method` is one of Plotly's built-in control methods."""
    if not isinstance(controls, list):
        raise ValueError(f"Plotly layout.{field_name} must be an array")

    for control in controls:
        if not isinstance(control, dict):
            continue
        steps = control.get("steps") or control.get("buttons") or []
        for step in steps:
            if not isinstance(step, dict):
                continue
            method = step.get("method")
            if method is not None and method not in _PLOTLY_ALLOWED_CONTROL_METHODS:
                raise ValueError(
                    f"Plotly layout.{field_name} step has disallowed method: {method!r}"
                )


# ----------------------------------------------------------------------------------
# Public dispatch
# ----------------------------------------------------------------------------------


def sanitize_visual(spec: VisualSpec) -> VisualSpec:
    """
    Dispatches on spec.visual_type to the correct sanitizer, and returns a copy
    with is_sanitized=True. Raises ValueError on anything that can't be cleaned.
    """
    if spec.visual_type == VisualType.SVG:
        clean_code = _sanitize_svg(spec.raw_code)
    elif spec.visual_type == VisualType.MERMAID:
        clean_code = _validate_mermaid_strict(spec.raw_code)
    elif spec.visual_type == VisualType.PLOTLY_INTERACTIVE:
        clean_code = _validate_plotly_schema(spec.raw_code)
    else:
        raise ValueError(f"Unknown visual_type: {spec.visual_type}")

    return spec.model_copy(update={"raw_code": clean_code, "is_sanitized": True})


# ----------------------------------------------------------------------------------
# Mathematical LaTeX delimiter normalization
# ----------------------------------------------------------------------------------

_COMMON_PROSE_WORDS = frozenset({
    "the", "is", "are", "was", "were", "of", "to", "in", "and", "or", "when", "for", "where",
    "according", "which", "from", "with", "that", "this", "these", "those", "lesson", "formula",
    "equation", "symmetric", "axis", "located", "value", "roots", "both", "real", "find", "calculate",
    "determine", "given", "standard", "form", "true", "false", "none", "above", "all", "select", "correct",
    "statement", "following", "options", "which", "what", "how", "why", "whose", "distinct", "repeated",
    "complex", "conjugate", "exist", "projectile", "motion", "example", "modeled", "discriminant",
    "linear", "quadratic", "cubic", "polynomial", "graph", "parabola", "vertex", "intercept",
})

_LATEX_COMMANDS_RE = re.compile(
    r"\\(?:frac|sqrt|pm|mp|times|div|cdot|sum|prod|int|partial|alpha|beta|gamma|delta|theta|lambda|pi|sigma|phi|psi|omega|Delta|Omega|Theta|le|ge|leq|geq|neq|ne|approx|equiv|in|notin|subset|cup|cap|to|rightarrow|leftarrow|infty|vec|mathbf|text|left|right|degree|circ)\b"
)


def normalize_latex_math(text: str) -> str:
    """
    Normalizes mathematical formulas in prompts, MCQ options, and hints so they
    are properly wrapped in LaTeX math delimiters ($...$) for KaTeX rendering.
    """
    if not text or not isinstance(text, str):
        return ""

    s = text.strip()

    # 1. Convert standard LaTeX display and inline delimiters \( ... \) -> $...$ and \[ ... \] -> $$...$$
    s = re.sub(r"\\\[([\s\S]*?)\\\]", r"$$\1$$", s)
    s = re.sub(r"\\\(([\s\S]*?)\\\)", r"$\1$", s)

    # 2. If already completely wrapped in $...$ or $$...$$, return as-is
    if (s.startswith("$$") and s.endswith("$$")) or (s.startswith("$") and s.endswith("$") and s.count("$") == 2):
        return s

    has_latex = bool(_LATEX_COMMANDS_RE.search(s))
    lower_words = {w.lower() for w in re.findall(r"\b[a-zA-Z]{2,}\b", s)}
    has_prose = bool(lower_words.intersection(_COMMON_PROSE_WORDS))
    has_math_chars = bool(re.search(r"[\^=]", s) and re.search(r"[0-9a-zA-Z]", s))

    if "$" not in s:
        # Pure math expression/option (e.g. 'x = -\frac{b}{2a}', 'b^2 - 4ac', '-5t^2 + 20t + 15 = 0')
        if not has_prose and (has_latex or (has_math_chars and len(s) < 80)):
            return f"${s}$"

        # If it contains prose with embedded LaTeX commands:
        if has_latex:
            s = re.sub(
                r"(?:[a-zA-Z]\s*=\s*)?-?\\(?:frac|sqrt|pm|mp|times|div|cdot|sum|prod|int|partial|alpha|beta|gamma|delta|theta|lambda|pi|sigma|phi|psi|omega|Delta|Omega|Theta|le|ge|leq|geq|neq|ne|approx|equiv|in|notin|subset|cup|cap|to|rightarrow|leftarrow|infty|vec|mathbf|text|left|right)\b(?:\{[^{}]*\}|\[[^\[\]]*\]|[a-zA-Z0-9_\^]+|\s*[\+\-\*\/\=\>\<]\s*|\\[a-zA-Z]+)*",
                lambda m: f"${m.group(0).strip()}$",
                s,
            )

        # Embedded equations like '-5t^2 + 20t + 15 = 0' inside text:
        s = re.sub(
            r"(?:-?\b[a-zA-Z0-9_]+\^[0-9a-zA-Z]+|\b[a-zA-Z]\s*=\s*[\-0-9a-zA-Z\^]+)(?:[\s\+\-\*\/]+[a-zA-Z0-9_\^]+)*\s*=\s*[\-0-9a-zA-Z]+",
            lambda m: f"${m.group(0).strip()}$",
            s,
        )

    return s
