"""
backend/app/tools/_sympy_worker.py

Isolated subprocess entrypoint for symbolic math verification. Invoked exclusively
via `python -m app.tools._sympy_worker <expr_a> <expr_b> <bindings_json>` from
tools/sympy_verifier.py — never imported or called in-process. Running as a genuine
separate OS process means a pathological expression that hangs or exhausts memory
inside sympy cannot affect the main FastAPI event loop; the parent simply kills this
process on timeout.

Contract: prints exactly one line of JSON to stdout —
  {"is_equivalent": bool}  on a successful comparison, or
  {"error": "<message>"}   on any parse/evaluation/validation failure
— and always exits 0 for "handled" outcomes (both cases above). A non-zero exit
means something escaped this module's own error handling entirely (e.g. an OOM
kill), which the parent treats as a harder failure and reports via stderr instead.
"""

import json
import sys


def main() -> None:
    if len(sys.argv) != 4:
        print(json.dumps({"error": "Worker expects exactly 3 arguments: expr_a expr_b bindings_json"}))
        return

    expr_a_raw, expr_b_raw, bindings_raw = sys.argv[1], sys.argv[2], sys.argv[3]

    try:
        bindings: dict[str, float] = json.loads(bindings_raw)
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"Invalid bindings JSON: {exc}"}))
        return

    try:
        from sympy import simplify, symbols
        from sympy.parsing.sympy_parser import (
            convert_xor,
            implicit_multiplication_application,
            parse_expr,
            standard_transformations,
        )

        # standard_transformations alone doesn't cover two notations this system
        # explicitly relies on: "^" for exponentiation (EXPR_ALLOWLIST permits it,
        # and the blueprint's own LaTeX examples use ax^2+bx+c=0) and implicit
        # multiplication like "2x" (natural to write, and nothing in the allowlist
        # forces explicit "2*x"). Both transformations are standard, well-understood
        # sympy parsing behaviors — neither introduces arbitrary code execution or
        # function-call capability beyond ordinary algebraic notation.
        transformations = standard_transformations + (convert_xor, implicit_multiplication_application)

        symbol_names = set(bindings.keys())
        local_symbols = {name: symbols(name) for name in symbol_names}

        expr_a = parse_expr(expr_a_raw, local_dict=local_symbols, transformations=transformations, evaluate=True)
        expr_b = parse_expr(expr_b_raw, local_dict=local_symbols, transformations=transformations, evaluate=True)

        # Restrict to exactly the symbols declared in bindings — any other free
        # symbol appearing in either expression is treated as an error rather than
        # left unconstrained, since "equivalence" under an unbound variable isn't a
        # meaningful yes/no answer for a quiz grader to act on.
        unexpected = (expr_a.free_symbols | expr_b.free_symbols) - set(local_symbols.values())
        if unexpected:
            print(json.dumps({"error": f"Unbound symbols in expression: {sorted(str(s) for s in unexpected)}"}))
            return

        substituted_a = expr_a.subs(bindings) if bindings else expr_a
        substituted_b = expr_b.subs(bindings) if bindings else expr_b

        difference = simplify(substituted_a - substituted_b)
        print(json.dumps({"is_equivalent": bool(difference == 0)}))

    except Exception as exc:  # noqa: BLE001 — any parse/eval failure becomes a reported error, not a crash
        print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}))


if __name__ == "__main__":
    main()