# Desktop Catalog Upgrade

2026-12-09. The clean committed backend fixed the original preparation error,
but the existing user's database correctly rejected changed implementation
bytes under the previously published tool versions. Stable `tools.py` had
gained retained validation preparation since the earlier installed bundle.
Clean Windows checkouts also used CRLF where the earlier bundle contained LF.

New independent catalogs: read14, patch12, process11, observation5, text4,
index3. New combined ToolRefs: read15, patch13, process12, observation6,
text5, index4. Combined catalogs are version4 without indexing and version5
with indexing. The gaps avoid identifiers already occupied by combined tools.

Each new implementation digest explicitly declares
`source_format=utf8-crlf-to-lf-v1`. It requires valid UTF-8 and normalizes only
CRLF to LF; lone CR, whitespace, BOM and all other source differences remain
distinct. The observation proposal JSON digest uses the same declared format.
No stored old digest, definition, availability record, artifact, claim, Run or
profile is rewritten. Changing code under an already published version still
fails registration. Old ToolRefs cannot silently select new bindings.

Verification: 26 distinct focused cases passed with no skips, including
combined LF/CRLF reinstall with zero new artifacts, prior-version enabled
state preservation, refusal of conflicting replacement and actual Gateway
rejection of old bindings. Eight production modules passed strict mypy.
The 20-case primary group took 402.391 seconds; additional upgrade/index
assertions were run separately. No model/provider request was made.

This is a new publication, not an edit to frozen wire contracts or a migration.
Existing user-data startup passed after installing the coherent wheel and
registering one new profile through the original CAS/receipt service. See
`conversation-first-stage.md` for the exact package identity and maintenance
scope. Original profile v1 and Run rows were verified unchanged; profile v2
selects combined catalog v5. Actual normal desktop logs report ready/healthy.
