import unittest

from openai import AsyncOpenAI

from goedel_architect.llm import chat_request_timeout


class OpenAITimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_sdk_transport_preserves_phase_timeouts(self):
        for seconds in (120.0, 240.0):
            with self.subTest(seconds=seconds):
                async with AsyncOpenAI(
                    api_key="test", timeout=chat_request_timeout(seconds),
                ) as client:
                    timeout = client._client.timeout
                    self.assertEqual(timeout.connect, 15.0)
                    self.assertEqual(timeout.read, seconds)
                    self.assertEqual(timeout.write, seconds)
                    self.assertEqual(timeout.pool, seconds)
