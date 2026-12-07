"""Run the existing transport contracts against the optional ChatModel candidate."""

from contextlib import ExitStack
import unittest
from unittest.mock import patch

from devflow.infrastructure.models.langchain_transport import ADAPTER_VERSION, LangChainTransport
from tests.models import generic_fixtures, provider_fixtures, streaming_fixtures
from tests.models import test_request_projection, test_response_json, test_sdk_transport, test_streaming
from tests.models import test_retry_advice
from tests.context import test_meter_v2
from tests.models.langchain_candidate_contract import LangChainCandidateContracts


def suite():
    loader = unittest.defaultTestLoader
    return unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in (
        test_sdk_transport.SDKTransportTests,
        test_request_projection.RequestProjectionTests,
        test_response_json.ResponseJSONTests,
        test_streaming.StreamingProviderContracts,
        test_meter_v2.GenericRequestMeterTests,
        test_retry_advice.RetryAdviceSDKTests,
        LangChainCandidateContracts,
    ))


def main():
    original = provider_fixtures.profile

    def profile(provider):
        return {**original(provider), "adapter_version": ADAPTER_VERSION}

    with ExitStack() as stack:
        for module in (provider_fixtures, generic_fixtures, test_sdk_transport, test_meter_v2):
            stack.enter_context(patch.object(module, "profile", profile))
        for module in (streaming_fixtures, test_sdk_transport, test_request_projection, test_response_json,
                       test_streaming, test_meter_v2, test_retry_advice):
            stack.enter_context(patch.object(module, "OpenAISDKTransport", LangChainTransport))
        result = unittest.TextTestRunner(verbosity=2).run(suite())
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
