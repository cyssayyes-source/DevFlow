"""Run with python -m contracts.check from the repository root."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import unittest
from urllib.parse import urljoin

from jsonschema_path import SchemaPath
from openapi_spec_validator import OpenAPIV31SpecValidator
from referencing.exceptions import NoSuchResource

from .migrations import check_baseline, fingerprint
from .validation import ContractError, ROOT, read_json, registry


def public_contract_paths():
    paths = list((ROOT / "schemas").rglob("*.schema.json"))
    for pattern in ("openapi*.json", "tools*.json", "modules*.json"):
        paths.extend(ROOT.glob(pattern))
    return sorted(set(paths))


def check_schema_references() -> int:
    schemas = sorted((ROOT / "schemas").rglob("*.schema.json"))
    resources = registry()

    def visit(value, base):
        if isinstance(value, dict):
            base = urljoin(base, value.get("$id", ""))
            if "$ref" in value:
                resources.resolver(base).lookup(value["$ref"])
            for child in value.values():
                visit(child, base)
        elif isinstance(value, list):
            for child in value:
                visit(child, base)

    for path in schemas:
        schema = read_json(path)
        visit(schema, schema["$id"])
    return len(schemas)


def check_openapi_document(document, *, base_uri: str) -> None:
    resources = registry()

    def resolve_offline(uri):
        try:
            return resources.contents(uri)
        except NoSuchResource:
            raise ContractError("OpenAPI reference is not registered locally") from None

    schema = SchemaPath.from_dict(
        document,
        base_uri=base_uri,
        handlers={scheme: resolve_offline for scheme in ("http", "https", "file", "<all_urls>")},
    )
    OpenAPIV31SpecValidator(schema).validate()


def check_released_baselines(base_ref: str | None = None, *, require_all: bool = True) -> int:
    baselines = sorted((ROOT / "baselines").glob("*.json"))
    if not baselines:
        raise ContractError("A published contract baseline is required")
    published = set()
    for path in baselines:
        baseline = read_json(path)
        check_baseline(baseline)
        published.update(baseline["files"])
    if require_all:
        current = {path.relative_to(ROOT).as_posix() for path in public_contract_paths()}
        if current - published:
            raise ContractError("New public contracts need a release baseline")
    if base_ref and set(base_ref) != {"0"}:
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=ROOT.parent, text=True, encoding="utf-8").strip()

        commit = git("rev-parse", "--verify", "--end-of-options", base_ref + "^{commit}")
        names = git("ls-tree", "-r", "--name-only", commit, "--", "contracts/baselines/")
        for name in names.splitlines():
            if not name.endswith(".json"):
                continue
            from .validation import loads
            previous = loads(git("show", f"{commit}:{name}"))
            current = ROOT.parent / name
            if not current.is_file() or fingerprint(previous) != fingerprint(read_json(current)):
                raise ContractError("An existing release baseline was edited or deleted")
            check_baseline(previous)
    return len(baselines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-ref", default=os.environ.get("CONTRACT_BASE_REF"), help="Verify immutable release baselines against a Git commit")
    args = parser.parse_args()
    try:
        count = check_schema_references()
        for path in ROOT.glob("openapi*.json"):
            check_openapi_document(read_json(path), base_uri=path.as_uri())
        baselines = check_released_baselines(args.base_ref)
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if not result.wasSuccessful():
            return 1
        print(f"Validated {count} schemas, OpenAPI, {baselines} release baseline(s), and {result.testsRun} tests.")
        return 0
    except Exception as exc:
        print(f"Contract check failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
