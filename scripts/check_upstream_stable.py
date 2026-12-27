#!/usr/bin/env python3
"""Check upstream SukiSU-Nova (Forgejo) builtin branch and decide whether to
trigger an automated kernel build.

规则：
1. 主源为 Forgejo `git.nya.shirkneko.top:20003/shirkneko/SukiSU`，跟踪 `builtin` 分支最新提交
   （该实例无 GitHub Release 概念，因此以 SHA 变化作为唯一触发条件）。
2. 可选附带 GitHub 探测作为辅助信息（非必要，不作触发依据）。
3. 只要 `builtin` 分支 SHA 与上次记录不同即触发构建。
4. 计算下一个不冲突的仓库 release tag（例如 v1.5 -> v1.6）。

v2.1 修复：
- UAPI 头路径随上游布局迁移（kernel/include/uapi/supercall.h -> uapi/supercall.h），
  改为“候选路径 + API raw + contents(base64) + 递归树自动发现”四级兜底。
- 探测失败不再把 UAPI 记为 0 覆盖已知值（避免污染 state 与 release notes）。
- SHA 比较改为前缀比较，state 里存短码不会再导致每轮 cron 重复触发构建。
"""

from __future__ import annotations

import argparse
import base64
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

# 支持旧版 #define 和新版 DECLARE(__u32, KERNEL_SU_UAPI_VERSION, 6) 布局，
# 同时排除注释里的 /* Output: KERNEL_SU_UAPI_VERSION */。
UAPI_DEFINE_RE = re.compile(r"#\s*define\s+KERNEL_SU_UAPI_VERSION\s*=?\s*(0[xX][0-9a-fA-F]+|\d+)\b")
UAPI_DECLARE_RE = re.compile(r"DECLARE\(\s*[^,]+,\s*KERNEL_SU_UAPI_VERSION\s*,\s*(0[xX][0-9a-fA-F]+|\d+)\s*\)")
UAPI_RE = re.compile(r"(?:#\s*define\s+KERNEL_SU_UAPI_VERSION|DECLARE\(\s*[^,]+,\s*KERNEL_SU_UAPI_VERSION)")
RELEASE_VER_RE = re.compile(r"^v(\d+)\.(\d+)$")

# 主源：自建 Forgejo 实例
FORGEJO_BASE = os.environ.get("FORGEJO_BASE", "https://git.nya.shirkneko.top:20003")
FORGEJO_REPO = os.environ.get("FORGEJO_REPO", "shirkneko/SukiSU")
FORGEJO_BRANCH = os.environ.get("FORGEJO_BRANCH", "builtin")
# 辅助源（不参与触发判定，仅用于日志参考）
GITHUB_REPO = "SukiSU-Nova/SukiSU-Nova"
SUSFS_GITLAB_API = "https://gitlab.com/api/v4/projects/simonpunk%2Fsusfs4ksu/repository/commits/gki-android14-6.1"

# 上游布局漂移的历史轨迹，按“当前布局优先”顺序尝试
UAPI_CANDIDATE_PATHS = (
    "kernel/include/uapi/supercall.h",  # 当前 GitHub builtin 布局
    "uapi/supercall.h",                 # 新/精简布局兜底
)


@dataclass
class Candidate:
    source: str
    tag: str
    repo_url: str
    branch: str
    builtin_sha: str
    uapi: int
    published_at: str
    uapi_path: str = ""
    commit_subject: str = ""


def http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 15) -> object:
    req_headers = {"User-Agent": "KernelGKI-AutoRelease/2.1", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def http_get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 15, retries: int = 2) -> str:
    req_headers = {"User-Agent": "KernelGKI-AutoRelease/2.1"}
    if headers:
        req_headers.update(headers)
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            # 404 是确定性结果（路径不对），重试无意义
            if exc.code == 404:
                raise
            last = exc
        except Exception as exc:  # 连接抖动 / TLS / 超时
            last = exc
        if attempt < retries:
            print(f"[info] retry {attempt} for {url}", file=sys.stderr)
    assert last is not None
    raise last


def parse_uapi_version(header_text: str) -> int:
    m = UAPI_DEFINE_RE.search(header_text) or UAPI_DECLARE_RE.search(header_text)
    if not m:
        return 0
    raw = m.group(1)
    return int(raw, 16) if raw.lower().startswith("0x") else int(raw)


def forgejo_api(path: str) -> str:
    return f"{FORGEJO_BASE}/api/v1/repos/{FORGEJO_REPO}{path}"


def forgejo_fetch_text(rel_path: str, sha: str) -> str | None:
    """取仓库内某个文件的原文，覆盖该实例上所有可用路由。"""
    routes = (
        ("web-raw-commit", f"{FORGEJO_BASE}/{FORGEJO_REPO}/raw/commit/{sha}/{rel_path}"),
        ("api-raw", forgejo_api(f"/raw/{rel_path}?ref={sha}")),
        ("web-raw-branch", f"{FORGEJO_BASE}/{FORGEJO_REPO}/raw/branch/{FORGEJO_BRANCH}/{rel_path}"),
    )
    for name, url in routes:
        try:
            return http_get_text(url, timeout=20)
        except Exception as exc:
            print(f"[info] raw({name}) failed: {exc}", file=sys.stderr)
    # contents API 兜底：该实例返回 encoding=base64 的 JSON，必须解码后再匹配
    try:
        data = http_get_json(forgejo_api(f"/contents/{rel_path}?ref={sha}"), timeout=20)
        if isinstance(data, dict) and data.get("content"):
            enc = str(data.get("encoding") or "base64").lower()
            body = data["content"]
            return body if enc == "none" else base64.b64decode(body).decode("utf-8", errors="replace")
    except Exception as exc:
        print(f"[info] contents api failed: {exc}", file=sys.stderr)
    return None


def discover_uapi_path(sha: str) -> str | None:
    """候选路径全部失效时，递归列树定位真正含该宏的 supercall.h。"""
    try:
        data = http_get_json(forgejo_api(f"/git/trees/{sha}?recursive=true"), timeout=25)
        paths = [t["path"] for t in (data or {}).get("tree", [])  # type: ignore[union-attr]
                 if isinstance(t, dict) and t.get("type") == "blob"
                 and t["path"].endswith("supercall.h")]
    except Exception as exc:
        print(f"[info] tree discovery failed: {exc}", file=sys.stderr)
        return None
    # uapi/ 优先：kernel/supercall/supercall.h 是内核内部头，不含 UAPI 宏
    paths.sort(key=lambda p: (not p.startswith("uapi/"), len(p)))
    for p in paths:
        text = forgejo_fetch_text(p, sha)
        if text and UAPI_RE.search(text):
            print(f"[info] UAPI header auto-resolved at {p}", file=sys.stderr)
            return p
    return None


def probe_forgejo() -> Candidate | None:
    """查询自建 Forgejo 的 builtin 分支最新提交。"""
    try:
        br = http_get_json(forgejo_api(f"/branches/{FORGEJO_BRANCH}"), timeout=20)
        assert isinstance(br, dict)
        sha = str(br["commit"]["id"])
        commit_msg = str(br["commit"].get("message") or "")
        commit_subject = commit_msg.splitlines()[0].strip() if commit_msg else ""
        commit_date = str(br["commit"].get("timestamp") or "")
    except Exception as exc:
        print(f"[error] Forgejo {FORGEJO_BRANCH} branch unavailable: {exc}", file=sys.stderr)
        return None

    uapi, uapi_path = 0, ""
    for cand in UAPI_CANDIDATE_PATHS:
        text = forgejo_fetch_text(cand, sha)
        if not text:
            continue
        uapi = parse_uapi_version(text)
        if uapi:
            uapi_path = cand
            break
    if not uapi:
        found = discover_uapi_path(sha)
        if found:
            uapi = parse_uapi_version(forgejo_fetch_text(found, sha) or "")
            if uapi:
                uapi_path = found

    # 自建实例没有 Release/tag，用提交短码作为版本标识
    return Candidate(
        source="forgejo",
        tag=sha[:8],
        repo_url=f"{FORGEJO_BASE}/{FORGEJO_REPO}.git",
        branch=FORGEJO_BRANCH,
        builtin_sha=sha,
        uapi=uapi,
        published_at=commit_date,
        uapi_path=uapi_path,
        commit_subject=commit_subject,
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
        cand = override.strip()
        if cand in existing_tags:
            print(f"[warn] 显式指定的 release tag {cand} 已存在，gh release create 会失败", file=sys.stderr)
        return cand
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


def same_sha(a: str, b: str) -> bool:
    """前缀比较：state 里存 8 位短码或全码都能正确判定。"""
    a, b = (a or "").strip().lower(), (b or "").strip().lower()
    if not a or not b:
        return False
    return a.startswith(b) or b.startswith(a)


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
    cur_uapi = int(state.get("sukisu_uapi", 0) or 0)
    susfs_sha = probe_susfs_sha(str(state.get("susfs_sha", "")))

    # 探测失败时沿用上次已知值，绝不把 0 当真实值写进 state / release notes
    uapi_known = chosen.uapi != 0
    eff_uapi = chosen.uapi if uapi_known else cur_uapi
    if not uapi_known:
        print("[warn] UAPI 探测失败，沿用上次记录值（不覆盖 state）", file=sys.stderr)

    sha_changed = not same_sha(cur_sha, chosen.builtin_sha)

    if args.force_build:
        should_build = True
        reason = f"手动强制构建 (SukiSU-Nova {chosen.tag} @ {chosen.builtin_sha[:8]}, UAPI {eff_uapi})"
    elif sha_changed:
        should_build = True
        uapi_note = (f"UAPI {cur_uapi} -> {eff_uapi}" if uapi_known
                     else f"UAPI {cur_uapi} -> {eff_uapi}（本次探测失败，沿用上次值）")
        reason = (f"builtin 分支有新提交 {chosen.builtin_sha[:8]}（原 {cur_sha[:8] or '无记录'}），{uapi_note}")
    else:
        should_build = False
        reason = (f"已是最新：builtin {chosen.builtin_sha[:8]}（UAPI {eff_uapi}），"
                  f"已发布为 {state.get('release_version')}")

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
        "sukisu_uapi": str(eff_uapi),
        "sukisu_uapi_known": "true" if uapi_known else "false",
        "sukisu_uapi_path": chosen.uapi_path,
        "sukisu_commit_subject": chosen.commit_subject,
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
