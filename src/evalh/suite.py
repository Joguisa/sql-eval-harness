"""Loading the cases of a suite, and the plain request used until the text2sql task exists."""

import hashlib
from pathlib import Path

from pydantic import ValidationError

from evalh.models import Case, Message, Request, Variant

CASES_FILE = "cases.jsonl"
PLAIN_SYSTEM = (
    "You write one SQLite query that answers the question. Reply with the query only. If the "
    "question cannot be answered from the database, reply UNANSWERABLE and a short reason."
)


class SuiteError(Exception):
    """A suite directory or one of its cases is invalid."""


def load_cases(suite_dir: Path) -> tuple[list[Case], str]:
    """Return the cases of `suite_dir/cases.jsonl` and the SHA-256 of that file."""
    path = suite_dir / CASES_FILE
    try:
        data = path.read_bytes()
    except FileNotFoundError as error:
        raise SuiteError(f"no {CASES_FILE} in {suite_dir}") from error
    cases: list[Case] = []
    for number, line in enumerate(data.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            cases.append(Case.model_validate_json(line))
        except ValidationError as error:
            raise SuiteError(f"{path}:{number}: {error}") from error
    if not cases:
        raise SuiteError(f"{path} has no cases")
    # Line endings are normalized so that a checkout on Windows gives the same checksum.
    return cases, hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def plain_request(case: Case, variant: Variant) -> Request:
    """Return the fixed M1 request for a case; the text2sql task replaces it with templates."""
    return Request(system=PLAIN_SYSTEM, messages=(Message(role="user", content=case.question),))
