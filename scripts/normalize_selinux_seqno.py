#!/usr/bin/env python3
"""Apply and verify the two Meizu SELinux seqno normalizations."""

from __future__ import annotations

import pathlib
import sys


class NormalizationError(Exception):
    pass


POLICYLOAD_BLOCK = [
    "",
    "#ifdef CONFIG_KSU_SUSFS",
    "\tif (current_uid().val >= 10000) {",
    "\t\tstruct page *status_page = READ_ONCE(state->status_page);",
    "",
    "\t\tif (status_page) {",
    "\t\t\tstruct selinux_kernel_status *st = page_address(status_page);",
    "\t\t\tu32 policyload = READ_ONCE(st->policyload);",
    "",
    "\t\t\tif (policyload && avd.seqno > policyload)",
    "\t\t\t\tavd.seqno = policyload;",
    "\t\t}",
    "\t}",
    "#endif",
]
SUSFS_SEQNO_BLOCK = ["", "\tavd.seqno = 1;"]


def _body_range(lines: list[str], prefix: str) -> tuple[int, int]:
    definitions = []
    for start, line in enumerate(lines):
        if not line.startswith(prefix):
            continue
        for i in range(start, min(start + 8, len(lines))):
            if "{" in lines[i]:
                definitions.append(start)
                break
            if ";" in lines[i]:
                break
    if len(definitions) != 1:
        raise NormalizationError(
            f"function {prefix!r}: expected exactly one definition, found {len(definitions)}"
        )
    start = definitions[0]
    end = start + 1
    while end < len(lines) and not lines[end].startswith("static "):
        end += 1
    return start, end


def _find_call(lines: list[str], start: int, end: int, target: str) -> int:
    hits = [
        i
        for i in range(start, end)
        if target in lines[i]
        and not lines[i].lstrip().startswith(("//", "/*", "*"))
    ]
    if len(hits) != 1:
        raise NormalizationError(
            f"anchor {target!r}: expected exactly one occurrence, found {len(hits)}"
        )
    return hits[0]


def _ensure_block(
    lines: list[str],
    function: str,
    anchor: str,
    markers: tuple[str, ...],
    block: list[str],
) -> bool:
    start, end = _body_range(lines, function)
    call = _find_call(lines, start, end, anchor)
    body = "\n".join(lines[start:end])
    expected = "\n".join(block[1:] if block and block[0] == "" else block)
    occurrences = body.count(expected)

    if occurrences == 1:
        return False
    if occurrences > 1 or any(marker in body for marker in markers):
        raise NormalizationError(
            f"{function}: found a partial seqno normalization; refusing to guess"
        )

    lines[call + 1 : call + 1] = block
    return True


def normalize_text(text: str) -> tuple[str, int]:
    lines = text.splitlines()
    changed = 0

    changed += _ensure_block(
        lines,
        "static ssize_t sel_write_access(",
        "security_compute_av_user(",
        (
            "current_uid().val >= 10000",
            "READ_ONCE(state->status_page)",
            "policyload && avd.seqno > policyload",
            "avd.seqno = policyload;",
        ),
        POLICYLOAD_BLOCK,
    )
    changed += _ensure_block(
        lines,
        "static ssize_t susfs_sel_write_access(",
        "susfs_security_compute_av_user(",
        ("avd.seqno = 1;",),
        SUSFS_SEQNO_BLOCK,
    )

    for function, block in (
        ("static ssize_t sel_write_access(", POLICYLOAD_BLOCK),
        ("static ssize_t susfs_sel_write_access(", SUSFS_SEQNO_BLOCK),
    ):
        start, end = _body_range(lines, function)
        body = "\n".join(lines[start:end])
        expected = "\n".join(block[1:] if block and block[0] == "" else block)
        if body.count(expected) != 1:
            raise NormalizationError(
                f"{function}: final seqno normalization verification failed"
            )

    result = "\n".join(lines)
    if text.endswith(("\n", "\r")):
        result += "\n"
    return result, changed


def main(argv: list[str]) -> int:
    path = pathlib.Path(argv[1]) if len(argv) > 1 else pathlib.Path(
        "security/selinux/selinuxfs.c"
    )
    if not path.is_file():
        print(f"::error::seqno normalization failed: file not found: {path}", file=sys.stderr)
        return 1

    text = path.read_text(encoding="utf-8")
    try:
        normalized, changed = normalize_text(text)
    except NormalizationError as error:
        print(f"::error::seqno normalization failed: {error}", file=sys.stderr)
        return 1

    if changed:
        path.write_text(normalized, encoding="utf-8")
    print(
        "seqno normalization PASS: sel_write_access and "
        f"susfs_sel_write_access verified (inserted {changed})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
