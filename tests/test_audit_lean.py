"""Open findings in the Lean client, blueprint parser, and verifier."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from goedel_architect import graph, lean, negation, verify


class LeanClientBugs(unittest.TestCase):
    @unittest.expectedFailure
    def test_sync_check_retries_classified_gateway_failure(self):
        results = iter([
            {"kind": "backend_unreachable", "error": "No worker available"},
            {"response": {"messages": []}},
        ])
        client = httpx.Client
        requests = []

        def respond(request):
            snippet, = json.loads(request.content)["snippets"]
            requests.append(snippet["code"])
            return httpx.Response(200, json={"results": [
                {"id": snippet["id"], **next(results)},
            ]})

        code = "#check Nat"
        with (
            patch.object(lean.httpx, "Client", side_effect=lambda **kwargs: client(
                transport=httpx.MockTransport(respond), **kwargs,
            )),
            patch.object(lean.time, "sleep"),
        ):
            result = lean.check_lean_sync(code, "https://lean.test/check", 5)
        self.assertEqual((requests, result.get("response")), ([code, code], {"messages": []}))


class BlueprintParserBugs(unittest.TestCase):
    @unittest.expectedFailure
    def test_dependency_context_keeps_imports_after_a_module_comment(self):
        code = (
            "/- Copyright Example Authors -/\n"
            "import Mathlib\nimport Architect\n\n"
            "@[blueprint]\ntheorem t (s : Finset Nat) : s.card = s.card := by\n"
            "  sorry_using []\n"
        )
        header, nodes = graph.parse_blueprint_file(code)
        target, = nodes
        _, context = graph.build_dependency_block(target, nodes, header)
        self.assertIn("import Mathlib", context)

    @unittest.expectedFailure
    def test_parser_ignores_placeholder_example_in_a_comment(self):
        code = (
            "@[blueprint]\ntheorem t : True := by\n"
            "  -- An unfinished proof might use sorry_using [oldLemma] here.\n"
            "  trivial\n"
        )
        _, nodes = graph.parse_blueprint_file(code)
        node, = nodes
        self.assertEqual((node.is_target, node.depends_on), (False, []))

    @unittest.expectedFailure
    def test_parser_keeps_default_binder_in_signature(self):
        signature = "theorem t (n : Nat := 0) : n = n"
        code = f"@[blueprint]\n{signature} := by\n  sorry_using []\n"
        _, nodes = graph.parse_blueprint_file(code)
        node, = nodes
        self.assertEqual(node.signature, signature)


class VerifierInputBugs(unittest.IsolatedAsyncioTestCase):
    @unittest.expectedFailure
    async def test_proof_with_trailing_apostrophe_in_name_is_verified(self):
        name = "identity'"
        proof = f"theorem {name} : True := by trivial"
        report = {"response": {"messages": [
            {"severity": "info", "data": f"'{name}' does not depend on any axioms"},
        ]}}
        with patch.object(verify, "check_lean_async", AsyncMock(return_value=report)) as check:
            result = await verify.verify_one(
                "identity", {"final_code": proof}, f"theorem {name} : True := by sorry",
                "https://lean.test/check", 1, False,
            )
        self.assertEqual(result, ("identity", "CLEAN", set()))
        check.assert_awaited_once_with(f"{proof}\n\n#print axioms {name}\n", "https://lean.test/check", 1)

    @unittest.expectedFailure
    def test_candidate_reader_keeps_proofs_after_blank_line(self):
        rows = [{
            "problem_id": pid,
            "assembly_passed": True,
            "final_code": f"theorem {pid} : True := by trivial",
        } for pid in ("first", "second")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "iter00" / "prove" / "traces.jsonl"
            path.parent.mkdir(parents=True)
            path.write_text("\n\n".join(map(json.dumps, rows)) + "\n", encoding="utf-8")
            candidates = verify.solved_candidates(directory)
        self.assertEqual(candidates, {row["problem_id"]: row for row in rows})


class NegationBugs(unittest.TestCase):
    @unittest.expectedFailure
    def test_negation_handles_bracket_characters_inside_binder_strings(self):
        binder = '(h : "[" = "[")'
        statement = f"theorem t {binder} : False := by sorry"
        result = negation.build_negation_formal_statement(statement, "t")
        self.assertEqual(result, f"theorem t_negation : ¬ (∀ {binder}, False) := by sorry\n")
