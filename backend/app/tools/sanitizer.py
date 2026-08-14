"""
backend/app/tools/sanitizer.py

Server-side sanitization gate for every declarative visual Agent 3 generates.
Nothing with is_sanitized=False is allowed to leave agent_personalizer.py.
"""

import json

from app.schemas.course_schemas import VisualSpec, VisualType

PLOTLY_ALLOWED_KEYS = {"data", "layout", "config"}   # Schema bound — reject anything else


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


def _sanitize_svg(raw_svg: str) -> str:
    """
    TODO: shell out to a Node DOMPurify subprocess (or an equivalent Python SVG
    sanitizer) to strip <script>, on*= handlers, external hrefs, etc.
    """
    raise NotImplementedError


def _validate_mermaid_strict(raw_mermaid: str) -> str:
    """
    TODO: confirm the diagram type is in an allowlist (flowchart, sequenceDiagram,
    stateDiagram-v2, etc.) and reject any `click` directives or raw HTML injection
    inside node labels. Frontend will additionally render with securityLevel:'strict'.
    """
    raise NotImplementedError


def _validate_plotly_schema(raw_json: str) -> str:
    """TODO: json.loads(raw_json), assert keys are a subset of PLOTLY_ALLOWED_KEYS,
    assert no 'config.modeBarButtonsToAdd' custom JS injection, re-dump clean JSON."""
    parsed = json.loads(raw_json)
    # TODO: validate parsed.keys() <= PLOTLY_ALLOWED_KEYS, bounds-check slider ranges
    raise NotImplementedError