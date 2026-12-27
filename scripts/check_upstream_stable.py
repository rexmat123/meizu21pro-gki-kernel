"""Check upstream SukiSU-Nova (Forgejo) builtin branch and decide whether to trigger an automated kernel build.

规则：
1. 主源为 Forgejo `git.nya.shirkneko.top:20003/shirkneko/SukiSU`，跟踪 `builtin` 分支最新提交
   （该实例无 GitHub Release 概念，因此以 SHA 变化作为唯一触发条件）。
2. 可选附带 GitHub 探测作为辅助信息（非必要，不作触发依据）。
3. 只要 `builtin` 分支 SHA 与上次记录不同即触发构建。
4. 计算下一个不冲突的仓库 release tag（例如 v1.5 -> v1.6）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATE = ROOT / "specs" / "upstream-release-state.json"

UAPI_RE = re.compile(r"KERNEL_SU_UAPI_VERSION\s*[,)\s=]+(\d+)")
RELEASE_VER_RE = re.compile(r"^v(\d+)\.(\d+)$")

# 主源：自建 Forgejo 实例
FORGEJO_BASE = "https://git.nya.shirkneko.top:20003"
FORGEJO_REPO = "shirkneko/SukiSU"
# 辅助源（不参与触发判定，仅用于日志参考）
GITHUB_REPO = "SukiSU-Nova/SukiSU-Nova"
SUSFS_GITLAB_API = "https://gitlab.com/api/v4/projects/simonpunk%2Fsusfs4ksu/repository/commits/gki-android14-6.1"


@dataclass
class Candidate:
    source: str
    tag: str
    repo_url: str
    branch: str
    builtin_sha: str
    uapi: int
    published_at: str


def http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 15) -> object:
    req_headers = {"User-Agent": "KernelGKI-AutoRelease/2.0", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def http_get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 15) -> str:
    req_headers = {"User-Agent": "KernelGKI-AutoRelease/2.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_uapi_version(header_text: str) -> int:
    m = UAPI_RE.search(header_text)
    return int(m.group(1)) if m else 0


def probe_forgejo() -> Candidate | None:
    """查询自建 Forgejo 的 builtin 分支最新提交。"""
    base_api = f"{FORGEJO_BASE}/api/v1/repos/{FORGEJO_REPO}"
    try:
        br = http_get_json(f"{base_api}/branches/builtin", timeout=20)
        assert isinstance(br, dict)
        sha = str(br["commit"]["id"])
        commit_msg = str(br["commit"].get("message") or "").splitlines()[0]
        commit_date = str((br["commit"].get("timestamp") or br["commit"].get("committer", {}).get("date") or ""))
    except Exception as exc:
        print(f"[error] Forgejo builtin branch unavailable: {exc}", file=sys.stderr)
        return None

    uapi = 0
    for url in (
        f"{FORGEJO_BASE}/{FORGEJO_REPO}/raw/commit/{sha}/kernel/include/uapi/supercall.h",
        f"{base_api}/raw-file/{sha}/kernel/include/uapi/supercall.h",
        f"{base_api}/contents/kernel/include/uapi/supercall.h?ref={sha}",
    ):
        try:
            raw = http_get_text(url, timeout=20)
            uapi = parse_uapi_version(raw)
            if uapi:
                break
        except Exception as exc:
            print(f"[info] UAPI probe failed on {url}: {exc}", file=sys.stderr)

    # 自建实例没有 Release/tag，用提交短码作为版本标识
    tag = sha[:8]

    return Candidate(
        source="forgejo",
        tag=tag,
        repo_url=f"{FORGEJO_BASE}/{FORGEJO_REPO}.git",
        branch="builtin",
        builtin_sha=sha,
        uapi=uapi,
        published_at=commit_date,
    )


def probe_susfs_sha(fallback_sha: str) -> str:
    try:
        data = http_get_json(SUSFS_GITLAB_API, timeout=12)
        if isinstance(data, dict) and data.get("id"):
            return str(data["id"])
    except Exception as exc:
        print(f"[info] GitLab susfs4ksu probe skipped ({exc}); using cached sha", file=sys.stderr)
    return fallback_sha


def get_existing_tags(repo_slug: str | None, token: str | None) -> set[str]:
    tags: set[str] = set()
    try:
        out = subprocess.check_output(["git", "tag", "-l"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL)
        tags.update(t.strip() for t in out.splitlines() if t.strip())
    except Exception:
        pass
    if repo_slug:
        try:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            rels = http_get_json(
                f"https://api.github.com/repos/{repo_slug}/releases?per_page=30",
                headers=headers,
                timeout=15,
            )
            if isinstance(rels, list):
                for r in rels:
                    if r.get("tag_name"):
                        tags.add(str(r["tag_name"]))
        except Exception as exc:
            print(f"[warn] Failed to list repo releases for tag collision check: {exc}", file=sys.stderr)
    return tags


def compute_next_release_tag(current_ver: str, existing_tags: set[str], override: str | None) -> str:
    if override:
        return override.strip()
    best_major, best_minor = 1, 5
    for t in [current_ver, *existing_tags]:
        m = RELEASE_VER_RE.match(t.strip())
        if m:
            maj, mn = int(m.group(1)), int(m.group(2))
            if (maj, mn) > (best_major, best_minor):
                best_major, best_minor = maj, mn
    cand = f"v{best_major}.{best_minor + 1}"
    while cand in existing_tags:
        best_minor += 1
        cand = f"v{best_major}.{best_minor + 1}"
    return cand


def main() -> int:
    ap = argparse.ArgumentParser(description="Check SukiSU-Nova Forgejo builtin branch for automated GKI builds.")
    ap.add_argument("--state", type=Path, default=DEFAULT_STATE, help="Path to upstream-release-state.json")
    ap.add_argument("--force-build", action="store_true", help="Force build even if SHA unchanged")
    ap.add_argument("--dry-run", action="store_true", help="Report decision without setting run_build=true")
    ap.add_argument("--release-tag", default="", help="Optional explicit release tag override (e.g. v1.6)")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""), help="Target GitHub repo owner/name")
    ap.add_argument("--no-forgejo", action="store_true", help="(deprecated) no-op, kept for compatibility")
    ap.add_argument("--github-output", type=Path, default=None, help="Write outputs to GITHUB_OUTPUT file")
    args = ap.parse_args()

    state = json.loads(args.state.read_text(encoding="utf-8"))
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None

    chosen = probe_forgejo()
    if chosen is None:
        print("ERROR: 无法访问 Forgejo 源，检查 git.nya.shirkneko.top:20003 是否可达。", file=sys.stderr)
        return 1

    cur_tag = str(state.get("sukisu_tag", ""))
    cur_sha = str(state.get("sukisu_sha", ""))
    cur_uapi = int(state.get("sukisu_uapi", 0))
    susfs_sha = probe_susfs_sha(str(state.get("susfs_sha", "")))

    sha_changed = chosen.builtin_sha != cur_sha

    if args.force_build:
        should_build = True
        reason = f"手动强制构建 (SukiSU-Nova {chosen.tag} @ {chosen.builtin_sha[:8]}, UAPI {chosen.uapi})"
    elif sha_changed:
        should_build = True
        reason = (
            f"builtin 分支有新提交 {chosen.builtin_sha[:8]}（原 {cur_sha[:8] or '无记录'}），"
            f"UAPI {cur_uapi} -> {chosen.uapi}"
        )
    else:
        should_build = False
        reason = (
            f"已是最新：builtin {chosen.builtin_sha[:8]}（UAPI {chosen.uapi}），"
            f"已发布为 {state.get('release_version')}"
        )

    run_build = should_build and (not args.dry_run)
    existing_tags = get_existing_tags(args.repo or None, token)
    next_tag = compute_next_release_tag(
        str(state.get("release_version", "v1.5")),
        existing_tags,
        args.release_tag or None,
    )

    outputs = {
        "should_build": "true" if should_build else "false",
        "run_build": "true" if run_build else "false",
        "reason": reason,
        "release_tag": next_tag,
        "sukisu_source": chosen.source,
        "sukisu_tag": chosen.tag,
        "sukisu_repo": chosen.repo_url,
        "sukisu_branch": chosen.branch,
        "sukisu_sha": chosen.builtin_sha,
        "sukisu_short_sha": chosen.builtin_sha[:8],
        "sukisu_uapi": str(chosen.uapi),
        "susfs_sha": susfs_sha,
        "prev_release_version": str(state.get("release_version", "")),
        "prev_sukisu_tag": cur_tag,
    }

    print(json.dumps(outputs, indent=2, ensure_ascii=False))
    if args.github_output is not None:
        with args.github_output.open("a", encoding="utf-8") as fh:
            for k, v in outputs.items():
                fh.write(f"{k}={v}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
