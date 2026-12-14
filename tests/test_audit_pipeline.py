"""Open findings in stage orchestration, resume, and model calls."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from openai import BadRequestError, _base_client

from goedel_architect import blueprint, graph, llm, nl_proof, pipeline, prover, refine, search


FORMAL_STATEMENT = "theorem t : True := by sorry"
SKELETON = "@[blueprint]\ntheorem t : True := by\n  sorry_using []\n"


def write_jsonl(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class PipelinePreflightBugs(unittest.TestCase):
    @unittest.expectedFailure
    def test_unused_nl_api_key_is_not_required(self):
        args = pipeline.parse_args([
            "problems.jsonl", "--model-url", "https://models.test/v1",
            "--api-key-env", "MAIN_TEST_KEY", "--nl-api-key-env", "NL_TEST_KEY",
        ])
        with (
            patch.dict(os.environ, {"MAIN_TEST_KEY": "test-key"}, clear=True),
            patch.object(pipeline.httpx, "get", return_value=httpx.Response(200)) as get,
        ):
            pipeline.check_llm(args)
        get.assert_called_once()

    @unittest.expectedFailure
    def test_lean_preflight_rejects_missing_compiler_response(self):
        args = pipeline.parse_args(["problems.jsonl", "--lean-server", "https://lean.test/check"])
        response = httpx.Response(
            200, request=httpx.Request("POST", args.lean_server),
            json={"results": [{"id": "preflight"}]},
        )
        with patch.object(pipeline.httpx, "post", return_value=response):
            with self.assertRaises(SystemExit):
                pipeline.check_lean(args)


class PipelineStageBugs(unittest.IsolatedAsyncioTestCase):
    @unittest.expectedFailure
    async def test_rollup_counts_only_passing_assemblies_as_solved(self):
        node = {"success": True, "proof_body": "trivial"}
        failed_assembly = {"response": {"messages": [
            {"severity": "error", "data": "assembled file failed to compile"},
        ]}}
        with (
            patch.object(prover, "_node_results_cache", {}),
            patch.object(prover, "_node_results_path", None),
            patch.object(prover, "run_node", AsyncMock(return_value=node)),
            patch.object(prover, "check_lean_async", AsyncMock(return_value=failed_assembly)),
        ):
            trace = await prover.run_problem(
                None, "unused", {
                    "problem_id": "rejected", "formal_statement": FORMAL_STATEMENT,
                    "skeleton_code": SKELETON, "upstream_skeleton": SKELETON,
                },
                "https://lean.test/check", None, prover.CountingSemaphore(1),
                None, prune_dead=False,
            )
        self.assertTrue(trace["node_results"]["t"]["success"])
        self.assertFalse(trace["assembly_passed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_jsonl(root / "iter00" / "prove" / "traces.jsonl", trace, {
                "problem_id": "assembled_after_pruning", "success": False, "assembly_passed": True,
            })
            summary = pipeline.rollup(root, 0)
        self.assertEqual(summary["solved_ids"], ["assembled_after_pruning"])

    @unittest.expectedFailure
    async def test_blueprint_resume_recovers_after_a_partial_last_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, traces = root / "problems.jsonl", root / "blueprint" / "traces.jsonl"
            write_jsonl(input_path, {"problem_id": "p", "formal_statement": FORMAL_STATEMENT})
            first = {"problem_id": "p", "sample": 0, "success": False}
            write_jsonl(traces, first)
            with traces.open("a", encoding="utf-8") as handle:
                handle.write('{"problem_id":"p","sample":1')
            second = {"problem_id": "p", "sample": 1, "success": False}
            with (
                patch.object(sys, "argv", [
                    "blueprint", "--input", str(input_path), "--output", str(traces.parent),
                    "--resume", "--num-samples", "2", "--search-server", "none",
                ]),
                patch.object(blueprint, "setup_logger"),
                patch.object(blueprint, "read_api_key", return_value="test-key"),
                patch.object(blueprint, "AsyncOpenAI"),
                patch.object(blueprint, "run_problem", AsyncMock(return_value=second)) as run,
            ):
                await blueprint.async_main()
            run.assert_awaited_once()
            self.assertEqual(run.await_args.kwargs["sample_idx"], 1)
            self.assertEqual([json.loads(line) for line in traces.read_text().splitlines()], [first, second])

    @unittest.expectedFailure
    async def test_nl_resume_summary_includes_completed_proofs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            input_path, out = root / "problems.jsonl", root / "nl_proof"
            row = {"problem_id": "p", "formal_statement": FORMAL_STATEMENT}
            write_jsonl(input_path, row)
            prior = {**row, "status": "solved", "proof": "True is immediate.", "total_calls": 2}
            result_path = out / "p" / "result.json"
            result_path.parent.mkdir(parents=True)
            result_path.write_text(json.dumps(prior), encoding="utf-8")
            write_jsonl(out / "traces.jsonl", prior)
            with (
                patch.object(sys, "argv", ["nl_proof", "--input", str(input_path), "--output", str(out), "--resume"]),
                patch.object(nl_proof, "_get_api_key", return_value="test-key"),
                patch.object(nl_proof.openai, "AsyncOpenAI"),
                patch.object(nl_proof, "solve_problem_multipass", AsyncMock()) as run,
            ):
                await nl_proof.main_async(nl_proof._parse_args())
            run.assert_not_awaited()
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["completed"], summary["solved"], summary["total_calls"]), (1, 1, 2))


class EndpointCompatibilityBugs(unittest.IsolatedAsyncioTestCase):
    @unittest.expectedFailure
    async def test_custom_search_host_uses_gateway_protocol(self):
        client = httpx.AsyncClient
        url = "https://example-leansearch.net/search"
        records = {"records": [{"name_pp": "Nat.add_comm"}], "count": 1}
        payloads = []

        def respond(request):
            payloads.append(json.loads(request.content))
            return httpx.Response(200, json=records)

        with (
            patch.object(search.httpx, "AsyncClient", side_effect=lambda **kwargs: client(
                transport=httpx.MockTransport(respond), **kwargs,
            )),
            patch.dict(search._LEANSEARCH_CACHE, clear=True),
        ):
            result = await search.search_mathlib_async("addition commutativity", url, top_k=3)
        self.assertEqual(payloads, [{"query": "addition commutativity", "top_k": 3}])
        self.assertEqual(result, records)

    @unittest.expectedFailure
    async def test_chat_recovers_when_endpoint_requires_max_completion_tokens(self):
        error_text = "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead."
        response = httpx.Response(400, request=httpx.Request("POST", "https://models.test/v1/chat/completions"))
        params = []

        async def stream():
            yield SimpleNamespace(usage=None, choices=[SimpleNamespace(
                delta=SimpleNamespace(content="Proof complete"), finish_reason="stop",
            )])

        async def create(**kwargs):
            params.append({name: kwargs[name] for name in ("max_tokens", "max_completion_tokens") if name in kwargs})
            if "max_tokens" in kwargs:
                raise BadRequestError(error_text, response=response, body={"param": "max_tokens"})
            return stream()

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        result = await llm.chat_with_retry(
            client, tag="token-cap", model="strict-model",
            messages=[{"role": "user", "content": "Prove True."}], max_tokens=1024,
        )
        self.assertEqual(result.choices[0].message.content, "Proof complete")
        self.assertEqual(params[-1], {"max_completion_tokens": 1024})

    @unittest.skipUnless(
        any(cls.__module__.startswith("httpx2.") for cls in _base_client.AsyncHttpxClientWrapper.__mro__),
        "requires the OpenAI SDK's HTTPX2 transport",
    )
    @unittest.expectedFailure
    async def test_prover_starts_with_httpx2_backed_openai_sdk(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            skeletons, out = root / "blueprint", root / "prove"
            write_jsonl(skeletons / "traces.jsonl", {
                "problem_id": "p", "success": True, "formal_statement": FORMAL_STATEMENT,
                "final_code": SKELETON, "final_skeleton": SKELETON,
            })
            write_jsonl(out / "traces.jsonl", {"problem_id": "p", "sample": 0, "success": True})
            with (
                patch.object(sys, "argv", [
                    "prover", "--skeleton-results", str(skeletons), "--output", str(out),
                    "--resume", "--search-server", "none", "--model-url", "https://models.test/v1",
                ]),
                patch.object(prover, "setup_logger"),
                patch.object(prover, "read_api_key", return_value="test-key"),
                patch.object(prover, "_node_results_path", None),
                patch.object(prover, "_node_results_cache", {}),
            ):
                await prover.async_main()
            self.assertTrue((out / "summary.json").is_file())


class RefinementBugs(unittest.IsolatedAsyncioTestCase):
    @unittest.expectedFailure
    async def test_revision_does_not_publish_assembly_that_failed_its_final_check(self):
        skeleton = (
            "import Mathlib\nimport Architect\n\n"
            "@[blueprint (statement := /-- True holds. -/) (proof := /-- Trivial. -/)]\n"
            "theorem t : True := by\n  sorry_using []\n"
        )
        ok = {"response": {"messages": []}}
        error = {"response": {"messages": [
            {"severity": "error", "data": "combined assembly did not compile"},
        ]}}
        trace = {"total_lean_time": 0}
        with (
            patch.object(graph, "check_dep_blocks_compile", AsyncMock(return_value=None)),
            patch.object(refine, "check_lean_async", AsyncMock(side_effect=[ok, ok, error])) as compile_lean,
        ):
            await refine._handle_lean_compile_revise(
                skeleton, "https://lean.test/check", 1, FORMAL_STATEMENT, "t", "p/s0", 0, {}, trace,
                {"t": {"success": True, "proof_body": "trivial"}},
            )
        self.assertEqual(compile_lean.await_count, 3)
        rejected_code = compile_lean.await_args.args[0]
        self.assertFalse(trace.get("success") and trace.get("final_code") == rejected_code)
