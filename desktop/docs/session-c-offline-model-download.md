# C94 Offline Model Download

Date: 2026-12-08 (Asia/Shanghai).

C93's explicit local model selection now has a confirmed download path. The
Settings / Tools panel shows the pinned model name and approximately 252 MB size,
asks for confirmation, reports streamed byte progress, and supports cancellation
and retry. Download is never started by a query, startup, semantic search toggle,
or renderer-provided URL.

## Transport And Publication

`OfflineModelDownload` constructs every file URL from the compiled manifest's
repository and immutable revision. A dedicated memory-only Electron session
uses GET, no cookies, no credentials, no referrer and no persistent cache. Every
redirect is checked before the next request against the approved HTTPS download
hosts and a six-hop limit. Unexpected hosts, ports, credentials, content encoding,
status, length, truncation, extra bytes and SHA-256 mismatches are refused.

Each response is streamed to a new 0600 file in an application-data staging
directory. Parent and staging directory identities are checked while bytes are
written. The six files are verified again with C92's original verifier before a
same-filesystem rename publishes `model-<revision>-<uuid>`. Only after that
rename does the settings owner atomically save encrypted metadata. A failed save,
cancel or changed staging path removes only files whose original identities are
still present; unexpected files are preserved and cleanup reports a fixed error.
No recursive delete is used.

The published model is still observation metadata, not an inference lease or
semantic-index authorization. Backend `locked_model`, A's index job and the
existing Gateway remain required. Download completion leaves semantic search
disabled and the workspace index disconnected.

## Verification

The isolated C94 tree is `.local/c94-staged-source`; its node_modules is a shared
junction and must not be recursively deleted. The final local model directory was
the existing developer fixture outside Git. No real credentials or paid model
request was used. The final tested source tree is
`fe0feaecc7183fcaa43a99a13778ea538ce7be8b`.

```text
npm run build:desktop
  Renderer/main/preload compilation, contract bundles and pinned manifest pass.
node --test tests/offline-model-download.test.mjs tests/offline-model-settings.test.mjs tests/offline-model.test.mjs
  Final 34 tests passed in 2.193s, no skips.
node tests/offline-model-download-local.mjs C:/Users/24586/.codex/tmp/devflow-t-index-model
  252139978 pinned bytes, six streamed responses, atomic publication and failed metadata rollback passed in 7.715s.
node tests/offline-model-download.electron.mjs C:/Users/24586/.codex/tmp/devflow-t-index-model
  Production main/preload and local HTTP fixture: cancellation, retry and verified install passed in 12.047s.
node tests/offline-model-download.electron.mjs --probe
  Production Electron session followed the official redirect and verified the exact 673-byte config hash in 11.893s.
node tests/offline-model-download.electron.mjs --live
  Production official source: all 252139978 bytes downloaded, verified and installed in 330986ms.
node tests/offline-model-settings.browser.mjs
  Selection, download confirmation, progress, cancellation, retry and 1280/640/390 layouts passed.
```

The Electron transport fixture also proves a forbidden redirect target is rejected
before request, redirect loops are bounded, and Cookie/Authorization headers are
not sent. The full official download preceded the final pre-fetch header stripping
and custom-protocol bypass additions. The exact final code passed the complete
local HTTP download and official small-file probe; the 252 MB official download
was not repeated after those additions. SafeStorage deprecation warnings are from
the current Electron version.
The live source was used only for this explicit test download and the staged model
was removed with its temporary profile afterward. No packaged distribution was
rebuilt, and no model inference/index build was started.

## Earlier Failures And Corrections

- The initial local installation fixture had a missing `};` before `try`; it
  exited before product code and was corrected before the successful run.
- Two initial official-source runs failed in 3.649s and 3.730s because Electron
  `net.fetch` with manual redirects throws `Redirect was cancelled`. Neither
  downloaded the complete model. The dedicated session now follows redirects
  while checking each network request before sending it.
- A custom-protocol fixture incorrectly assumed every request passed through all
  `webRequest` stages. It exposed missing early removal of explicitly supplied
  Cookie/Authorization headers, so the transport now removes them before fetch.
  A subsequent custom handler could still run before the network guard. Production
  now uses `bypassCustomProtocolHandlers: true`; guard tests use actual HTTP.
- One failed Electron fixture overlapped startup and opened `showErrorBox`, leaving
  its process pending. Only the identified test process (PID 22032) was stopped;
  its parent reported failure 4294967295. The fixture now waits for window load and
  makes startup errors exit with code 1. No test Electron process remains.
- Earlier 32- and 33-test runs passed; the final 34-test run is the reported result.

No useful independent subagent review was obtained this round. The evidence above
comes from the recorded automated checks and direct screenshot inspection.

This round does not enable semantic search, build a workspace index, add a backend
capability, or claim installed active-shutdown acceptance. The C/G3/G4/G5 goal and
loop-only production creation/observation remain active.
