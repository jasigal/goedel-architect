"""Final audit: re-verify every claimed proof in a run against the official statements.

`#print axioms` alone is NOT enough: a proof can be axiom-clean yet prove a
*mutated* statement (dropped hypothesis, weakened goal, defeq trick). Lean
compiling does not mean you proved the intended theorem. This verifier closes
that gap with three independent gates per claimed solve:

  1. STATEMENT FIDELITY — the proof's main theorem signature must match the
     official benchmark statement VERBATIM (whitespace-normalized). Catches
     statement-munging that axiom-checking misses.
  2. COMPILES — the full assembled file recompiles against Mathlib with no
     error diagnostics.
  3. AXIOM HONESTY — `#print axioms <main>` shows no `sorryAx` and no custom
     axioms. `Lean.ofReduceBool` (from `native_decide`) is allowed-but-FLAGGED
     so you can eyeball every native_decide proof before submitting.

Verdicts: CLEAN (foundational axioms only) | NATIVE (clean + ofReduceBool,
review before submit) | FAIL_SIG (statement mismatch) | FAIL_COMPILE |
FAIL_SORRY | FAIL_AXIOM (custom axiom) | NO_PROOF |
INCONCLUSIVE_TIMEOUT | INCONCLUSIVE_LEAN | INCONCLUSIVE_AXIOMS.

Usage:
  python -m goedel_architect.verify <run_dir> --statements official.jsonl [--allow-native]
  (official.jsonl: one {"problem_id","formal_statement"} per line — the
   canonical benchmark statements, NOT the pipeline's internal copies.)
"""
from __future__ import annotations

import argparse
import asyncio
import glob
import json
import os
import re
from collections import Counter

from .lean import DEFAULT_LEAN_SERVER, check_lean_async

FOUNDATIONAL = {"propext", "Classical.choice", "Quot.sound"}
NATIVE_AXIOM = "Lean.ofReduceBool"   # what native_decide adds
_NAME_PART = r"(?:[\w'!?]+|«[^»]+»)"
_AXIOM_NAME = rf"{_NAME_PART}(?:\.{_NAME_PART})*"
_AXIOM_LIST = re.compile(rf"\[\s*({_AXIOM_NAME}(?:\s*,\s*{_AXIOM_NAME})*)\s*\]")


def theorem_sig(formal_statement: str, name: str | None = None) -> str | None:
    """Return the whitespace-normalized signature `theorem <name> ... :`
    (everything up to the `:=` that begins the proof), or None."""
    s = formal_statement
    m = re.search(r"\b(theorem|lemma)\s+([A-Za-z0-9_'.]+)", s)
    if not m:
        return None
    start = m.start()
    # find the ':=' that opens the body (first top-level := after the decl)
    body = re.search(r":=", s[start:])
    if not body:
        return None
    sig = s[start:start + body.start()]
    return re.sub(r"\s+", " ", sig).strip()


def main_theorem_name(formal_statement: str) -> str | None:
    m = re.search(r"\b(?:theorem|lemma)\s+([A-Za-z0-9_'.]+)", formal_statement)
    return m.group(1) if m else None


def solved_candidates(run_dir: str):
    """Return the first claimed proof per problem from the prover traces of
    every iteration (`iterNN/prove/traces.jsonl`)."""
    best: dict[str, dict] = {}
    for root in [run_dir]:
        for tf in sorted(glob.glob(os.path.join(root, "iter*/prove/traces.jsonl"))):
            try:
                for line in open(tf):
                    t = json.loads(line)
                    # accept either the assembly gate OR the pipeline's
                    # `success` flag — both claim a complete proof; the
                    # rigorous gates below are the real arbiter.
                    if not (t.get("assembly_passed") or t.get("success")):
                        continue
                    pid = t.get("problem_id")
                    if pid and t.get("final_code") and pid not in best:
                        best[pid] = t
            except (OSError, json.JSONDecodeError):
                continue
    return best


def _reported_axioms(messages: list[dict], theorem: str) -> set[str] | None:
    """Return an explicit report for the expected theorem, including an empty set."""
    prefix = f"'{theorem}' "
    report = None
    for message in messages:
        data = message.get("data")
        if message.get("severity") != "info" or not isinstance(data, str):
            continue
        data = data.strip()
        if not data.startswith(prefix):
            continue
        text = data[len(prefix):]
        if text == "does not depend on any axioms":
            axioms = set()
        elif text.startswith("depends on axioms:"):
            match = _AXIOM_LIST.fullmatch(text.removeprefix("depends on axioms:").strip())
            if match is None:
                return None
            axioms = set(re.findall(_AXIOM_NAME, match.group(1)))
        else:
            continue
        if report is not None and report != axioms:
            return None
        report = axioms
    return report


async def verify_one(pid, trace, official_stmt, lean_server, timeout, allow_native):
    code = trace.get("final_code") or ""
    if not code:
        return pid, "NO_PROOF", set()
    name = main_theorem_name(official_stmt)
    # gate 1: statement fidelity — proof must contain the official signature verbatim
    off_sig = theorem_sig(official_stmt)
    proof_sig = None
    if name:
        m = re.search(r"\b(?:theorem|lemma)\s+" + re.escape(name) + r"\b", code)
        if m:
            proof_sig = theorem_sig(code[m.start():], name)
    if off_sig is None or proof_sig is None or off_sig != proof_sig:
        return pid, "FAIL_SIG", set()
    # A worker timeout can arrive as a normal HTTP response.
    probe = code.rstrip() + f"\n\n#print axioms {name}\n"
    for attempt in range(3):
        try:
            resp = await check_lean_async(probe, lean_server, timeout)
        except (asyncio.TimeoutError, TimeoutError):
            retry_verdict = "INCONCLUSIVE_TIMEOUT"
        except Exception:
            retry_verdict = "INCONCLUSIVE_LEAN"
        else:
            if not isinstance(resp, dict):
                return pid, "INCONCLUSIVE_LEAN", set()
            error = resp.get("error")
            if resp.get("kind") == "repl_timeout" or (
                isinstance(error, str) and re.search(r"\b(?:timed out|timeout)\b", error, re.I)
            ):
                retry_verdict = "INCONCLUSIVE_TIMEOUT"
            else:
                break
        if attempt < 2:
            await asyncio.sleep(5)
    else:
        return pid, retry_verdict, set()

    response = resp.get("response")
    if resp.get("error") not in (None, "") or not isinstance(response, dict) or "message" in response:
        return pid, "INCONCLUSIVE_LEAN", set()
    msgs = response.get("messages", [])
    if not isinstance(msgs, list) or any(not isinstance(m, dict) for m in msgs):
        return pid, "INCONCLUSIVE_LEAN", set()
    if any(m.get("severity") == "error" for m in msgs):
        return pid, "FAIL_COMPILE", set()
    axioms = _reported_axioms(msgs, name)
    if axioms is None:
        return pid, "INCONCLUSIVE_AXIOMS", set()
    if "sorryAx" in axioms:
        return pid, "FAIL_SORRY", axioms
    extra = axioms - FOUNDATIONAL
    if not extra:
        return pid, "CLEAN", axioms
    if extra == {NATIVE_AXIOM} and allow_native:
        return pid, "NATIVE", axioms
    return pid, "FAIL_AXIOM", axioms


async def main():
    ap = argparse.ArgumentParser(description="Re-verify the claimed proofs of a run.")
    ap.add_argument("run_dir")
    ap.add_argument("--statements", required=True, help="official {problem_id,formal_statement} jsonl")
    ap.add_argument("--lean-server", default=os.environ.get("LEAN_SERVER", DEFAULT_LEAN_SERVER))
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--allow-native", action="store_true",
                    help="accept Lean.ofReduceBool (native_decide) as NATIVE (flagged), else FAIL_AXIOM")
    ap.add_argument("--concurrency", type=int, default=8)
    args = ap.parse_args()

    official = {}
    for line in open(args.statements):
        if line.strip():
            r = json.loads(line)
            official[r["problem_id"]] = r["formal_statement"]

    cands = solved_candidates(args.run_dir)
    sem = asyncio.Semaphore(args.concurrency)

    async def run(pid, t):
        if pid not in official:
            return pid, "NO_OFFICIAL_STMT", set()
        async with sem:
            return await verify_one(pid, t, official[pid], args.lean_server,
                                    args.timeout, args.allow_native)

    results = await asyncio.gather(*(run(pid, t) for pid, t in cands.items()))
    buckets = Counter(v for _, v, _ in results)
    submittable = sorted(p for p, v, _ in results if v in ("CLEAN", "NATIVE"))
    native = sorted(p for p, v, _ in results if v == "NATIVE")
    inconclusive = sorted((p, v) for p, v, _ in results if v.startswith("INCONCLUSIVE_"))
    failed = sorted((p, v) for p, v, _ in results if v.startswith(("FAIL", "NO_")))
    print(f"candidates: {len(cands)}  |  verdicts: {dict(buckets)}")
    print(f"\nSUBMITTABLE (CLEAN+NATIVE): {len(submittable)}")
    if native:
        print(f"  ⚠ uses native_decide (review before submit): {native}")
    if inconclusive:
        print("\nINCONCLUSIVE:")
        for p, v in inconclusive:
            print(f"  {v:22s} {p}")
    if failed:
        print("\nREJECTED (would be a mis-proof / incomplete):")
        for p, v in failed:
            print(f"  {v:18s} {p}")
    json.dump({"submittable": submittable, "native": native,
               "inconclusive": [p for p, _ in inconclusive],
               "rejected": [p for p, _ in failed]},
              open(os.path.join(args.run_dir, "submission_verdicts.json"), "w"), indent=2)


def cli() -> None:
    raise SystemExit(asyncio.run(main()))


if __name__ == "__main__":
    cli()
