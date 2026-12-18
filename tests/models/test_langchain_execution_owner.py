"""Offline ChatModels reach a native read and the original formal Run result.

This is explicit internal owner composition, not native generation consent,
installed execution or a paid-provider test.
"""

from hashlib import sha256
import os
import unittest
from unittest.mock import patch

from langchain_deepseek import ChatDeepSeek
from langchain_openai import ChatOpenAI

from contracts.validation import loads
from devflow.infrastructure.models import langchain_transport
from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from devflow.runtime import model_dispatch
from devflow.application.common.artifacts import ArtifactRef
from devflow.application.runs.profiles import FrozenRunProfile
from devflow.tools.validation import canonical_bytes
from tests.models.test_execution_owner_read import ExecutionReadContract


class LangChainExecutionReadContract(ExecutionReadContract):
    streaming = True
    result_wait_timeout = 1800

    def create_run(self, profile, key, session=None):
        document = profile.document()
        self.profile = {**document["model_binding"]["profile"], "adapter_version": ADAPTER_VERSION}
        document["profile_id"] = "langchain_owner_stream"
        document["model_binding"]["profile"] = self.profile
        document["streaming"] = self.streaming
        document["estimate_policy"]["profile_sha256"] = sha256(canonical_bytes(self.profile)).hexdigest()
        self.profiled = FrozenRunProfile(canonical_bytes(document))
        return super().create_run(self.profiled, key, session)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.measurements, self.sent_providers, self.chat_models, self.wires = [], [], [], []
        original_measure = model_dispatch.measure_dispatch
        original_model = langchain_transport._chat_model

        def measured(spec, bundle, material, **kwargs):
            measurement = original_measure(spec, bundle, material, **kwargs)
            provider = kwargs.get("provider")
            if provider is not None:
                self.measurements.append((provider, measurement))
            return measurement

        def constructed(*args, **kwargs):
            model = original_model(*args, **kwargs)
            self.chat_models.append(model)
            return model

        self.enterContext(patch.object(model_dispatch, "measure_dispatch", side_effect=measured))
        self.enterContext(patch.object(langchain_transport, "_chat_model", side_effect=constructed))

    def response(self, spec, request):
        provider, measurement = self.measurements[-1]
        transport = provider._transport
        self.assertIs(type(transport), LangChainTransport)
        self.assertIs(transport.supplied_http_transport.inner, self.transports[-1])
        self.assertEqual(measurement.request_bytes, len(request.content))
        self.assertEqual(measurement.profile_sha256, sha256(canonical_bytes(self.profile)).hexdigest())
        self.assertEqual(spec.document()["model_binding"]["profile"], self.profile)
        self.assertTrue(spec.document()["streaming"])
        self.sent_providers.append((provider, measurement))
        return super().response(spec, request)

    def wire_response(self, response):
        reply = super().wire_response(response)
        self.wires.append(reply.stream)
        return reply

    async def test_original_native_read_and_continuation_reach_unique_formal_result(self):
        await super().test_original_native_read_and_continuation_reach_unique_formal_result()
        self.assertEqual((len(self.sent_providers), len(self.chat_models), len(self.wires)), (5, 5, 5))
        self.assertEqual(len({id(provider) for provider, _ in self.sent_providers}), 5)
        expected_type = ChatOpenAI if self.provider_id == "openai" else ChatDeepSeek
        for model in self.chat_models:
            self.assertIsInstance(model, expected_type)
            self.assertEqual(model.max_retries, 0)
        for provider, measurement in self.sent_providers:
            measured = [value for actual, value in self.measurements if actual is provider]
            self.assertGreaterEqual(len(measured), 2)
            self.assertTrue(all(value == measurement for value in measured))
        for attempt, wire in zip(self.rows("model_attempts"), self.wires, strict=True):
            request, result = loads(attempt["request"]), loads(attempt["result"])
            self.assertEqual(request["step"]["model_profile"]["adapter_version"], ADAPTER_VERSION)
            self.assertTrue(result["response_complete"])
            self.assertEqual(result["usage"]["measurement_quality"], "measured")
            continuation = loads(self.store.read_internal(
                ArtifactRef(**result["continuation_ref"]["artifact"]), run_id=self.run["id"]))
            evidence = continuation["transport"]
            self.assertTrue(evidence["terminal_seen"])
            self.assertFalse(evidence["truncated"])
            self.assertEqual(self.store.read_internal(ArtifactRef(**evidence["raw_ref"]),
                run_id=self.run["id"]), b"".join(wire.frames))
            self.assertTrue(wire.closed)


@unittest.skipUnless(os.name == "nt", "Uses the registered Windows root and workspace")
class OpenAILangChainExecutionTests(LangChainExecutionReadContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "openai"


@unittest.skipUnless(os.name == "nt", "Uses the registered Windows root and workspace")
class DeepSeekLangChainExecutionTests(LangChainExecutionReadContract, unittest.IsolatedAsyncioTestCase):
    provider_id = "deepseek"


if __name__ == "__main__":
    unittest.main()
