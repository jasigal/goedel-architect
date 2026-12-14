import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from goedel_architect import lean, verify


def compiler_result(text, severity="info"):
    return {"response": {"messages": [{"severity": severity, "data": text}]}}


NO_AXIOMS = compiler_result("'t' does not depend on any axioms")


class VerifyTests(unittest.IsolatedAsyncioTestCase):
    async def verify_results(self, results, *, allow_native=False):
        client = httpx.AsyncClient
        remaining = iter(results)
        calls = []

        def respond(request):
            snippet, = json.loads(request.content)["snippets"]
            self.assertTrue(snippet["code"].endswith("#print axioms t\n"))
            calls.append(snippet["id"])
            return httpx.Response(200, json={"results": [
                {"id": snippet["id"], **next(remaining)},
            ]})

        with (
            patch.object(lean.httpx, "AsyncClient", side_effect=lambda **kwargs: client(
                transport=httpx.MockTransport(respond), **kwargs
            )),
            patch.object(verify.asyncio, "sleep", new_callable=AsyncMock) as sleep,
        ):
            _, verdict, axioms = await verify.verify_one(
                "example", {"final_code": "theorem t : True := by trivial"},
                "theorem t : True := by sorry", "http://lean.test/api/check", 1, allow_native,
            )
        return verdict, axioms, len(calls), sleep.await_count

    async def test_worker_timeout_has_bounded_retries(self):
        for timeout in (
            {"error": "Lean REPL command timed out in 1.0 seconds"},
            {"kind": "repl_timeout", "error": "Worker expired"},
        ):
            with self.subTest(timeout=timeout):
                self.assertEqual(
                    await self.verify_results([timeout] * 3),
                    ("INCONCLUSIVE_TIMEOUT", set(), 3, 2),
                )

    async def test_timeout_can_recover_with_explicit_evidence(self):
        self.assertEqual(
            await self.verify_results([{"error": "Lean REPL command timed out"}, NO_AXIOMS]),
            ("CLEAN", set(), 2, 1),
        )

    async def test_server_errors_and_missing_compiler_results_are_inconclusive(self):
        for result in (
            {},
            {"response": None},
            {"response": {"message": "unknown constant"}},
            {"error": "worker crashed", **NO_AXIOMS},
            {"response": {"messages": "malformed"}},
        ):
            with self.subTest(result=result):
                self.assertEqual(
                    await self.verify_results([result]),
                    ("INCONCLUSIVE_LEAN", set(), 1, 0),
                )

    async def test_axiom_report_must_be_explicit_and_match_the_theorem(self):
        for result in (
            {"response": {"messages": []}},
            compiler_result("'other' does not depend on any axioms"),
            compiler_result("'other' depends on axioms: [propext]"),
            compiler_result("'t' depends on axioms: []"),
            compiler_result("'t' depends on axioms: [propext,]"),
            compiler_result("arbitrary log: 't' does not depend on any axioms"),
        ):
            with self.subTest(result=result):
                self.assertEqual(
                    await self.verify_results([result]),
                    ("INCONCLUSIVE_AXIOMS", set(), 1, 0),
                )

    async def test_existing_proof_verdicts(self):
        for result, allow_native, verdict, axioms in (
            (NO_AXIOMS, False, "CLEAN", set()),
            (compiler_result("'t' depends on axioms: [propext,\n Classical.choice]"),
             False, "CLEAN", {"propext", "Classical.choice"}),
            (compiler_result("'t' depends on axioms: [sorryAx]"),
             False, "FAIL_SORRY", {"sorryAx"}),
            (compiler_result("'t' depends on axioms: [«custom, axiom»]"),
             False, "FAIL_AXIOM", {"«custom, axiom»"}),
            (compiler_result("'t' depends on axioms: [Lean.ofReduceBool]"),
             True, "NATIVE", {"Lean.ofReduceBool"}),
            (compiler_result("'t' depends on axioms: [Lean.ofReduceBool]"),
             False, "FAIL_AXIOM", {"Lean.ofReduceBool"}),
            (compiler_result("unsolved goals", severity="error"),
             False, "FAIL_COMPILE", set()),
        ):
            with self.subTest(result=result, allow_native=allow_native):
                self.assertEqual(
                    await self.verify_results([result], allow_native=allow_native),
                    (verdict, axioms, 1, 0),
                )
