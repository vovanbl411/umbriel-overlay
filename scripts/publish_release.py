#!/usr/bin/env python3
"""Verify publication context and publish a validated pair."""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from pathlib import Path

from overlay_policy import PolicyError
from release_handoff import DIGEST, git, require, verify_candidate_index, verify_checkout

REPOSITORY = "vovanbl411/umbriel-overlay"
REMOTE_URL = f"https://github.com/{REPOSITORY}.git"
MAIN_REF = "refs/heads/main"
WORKFLOW_REFS = {f"{REPOSITORY}/.github/workflows/{name}@{MAIN_REF}"
                 for name in ("release-watcher.yml", "release-update.yml")}


def gh_api(endpoint: str, *fields: str, paginate: bool = False) -> object:
    """Run a read-only GitHub API request and reject errors or invalid JSON."""
    command = ["gh", "api", "--method", "GET", endpoint]
    if paginate:
        command.extend(("--paginate", "--slurp"))
    for field in fields:
        command.extend(("-f", field))
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=30)
        return json.loads(result.stdout)
    except subprocess.CalledProcessError as error:
        raise ValueError(f"gh API request failed for {endpoint}: {error.stderr.strip()}") from error
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise ValueError(f"gh API request failed for {endpoint}: {error}") from error


def verify_origin(root: Path, remote_url: str, git_env: dict[str, str] | None) -> None:
    allowed = {remote_url}
    if remote_url == REMOTE_URL:
        allowed.add(REMOTE_URL.removesuffix(".git"))
    configured = git(
        root, "config", "--get-regexp", r"^remote\.origin\.(url|pushurl)$", env=git_env
    ).decode("utf-8").splitlines()
    fetch = [line.removeprefix("remote.origin.url ") for line in configured
             if line.startswith("remote.origin.url ")]
    push = [line.removeprefix("remote.origin.pushurl ") for line in configured
            if line.startswith("remote.origin.pushurl ")]
    if len(fetch) != 1 or fetch[0] not in allowed or len(push) > 1 or any(url not in allowed for url in push):
        raise PolicyError("Origin is not the intended release publication remote.")
    for args in (("get-url", "--all", "origin"), ("get-url", "--push", "--all", "origin")):
        urls = git(root, "remote", *args, env=git_env).decode("utf-8").splitlines()
        if len(urls) != 1 or urls[0] not in allowed:
            raise PolicyError("Origin is not the intended release publication remote.")


def remote_ref(root: Path, ref: str, git_env: dict[str, str] | None) -> str | None:
    result = git(root, "ls-remote", "--refs", "origin", ref, env=git_env)
    if not result:
        return None
    match = re.fullmatch(rb"([0-9a-f]{40})\t" + re.escape(ref.encode()) + rb"\n", result)
    if not match:
        raise PolicyError(f"Remote returned inconclusive state for {ref}.")
    return match[1].decode("ascii")


def verify_remote_base(root: Path, base: str, git_env: dict[str, str] | None) -> None:
    if remote_ref(root, MAIN_REF, git_env) != base:
        raise PolicyError("Remote main differs from the validated handoff base.")


def authenticated_git_environment(token: str) -> dict[str, str]:
    credentials = base64.b64encode(f"x-access-token:{token}".encode()).decode("ascii")
    return {
        **os.environ,
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {credentials}",
    }


def positive_id(value: str) -> bool:
    return re.fullmatch(r"[1-9][0-9]*", value) is not None


def publication_preflight(root: Path, env: dict, git_env: dict) -> None:
    require(env.get("GITHUB_REPOSITORY") == REPOSITORY and env.get("GITHUB_REF") == MAIN_REF
            and env.get("GITHUB_WORKFLOW_REF") in WORKFLOW_REFS
            and env.get("GITHUB_EVENT_NAME") in {"schedule", "workflow_dispatch"}
            and env.get("DRY_RUN") == "false" and env.get("PREPARE_RESULT") == "success",
            "Untrusted publication context or unsuccessful Prepare.")
    verify_checkout(root, env["GITHUB_SHA"])
    verify_origin(root, REMOTE_URL, git_env)
    verify_remote_base(root, env["GITHUB_SHA"], git_env)
    run, attempt, current = (env[key] for key in ("GITHUB_RUN_ID", "PREPARE_ATTEMPT", "GITHUB_RUN_ATTEMPT"))
    artifact_id, digest = env["ARTIFACT_ID"], env["ARTIFACT_DIGEST"]
    require(all(positive_id(value) for value in (run, attempt, current, artifact_id))
            and int(attempt) <= int(current) and DIGEST.fullmatch(digest) is not None,
            "Invalid Prepare attempt or artifact identity.")
    # Успешный Prepare может относиться к предыдущей попытке этого запуска.
    result = gh_api(f"repos/{REPOSITORY}/actions/runs/{run}/attempts/{attempt}/jobs", "per_page=100")
    require(isinstance(result, dict) and isinstance(result.get("jobs"), list)
            and result.get("total_count") == len(result["jobs"]), "Incomplete Prepare job listing.")
    jobs = [job for job in result["jobs"] if job.get("name") in {"Prepare", "Update / Prepare"}]
    require(len(jobs) == 1 and jobs[0].get("conclusion") == "success"
            and jobs[0].get("head_sha") == env["GITHUB_SHA"]
            and str(jobs[0].get("run_id")) == run and str(jobs[0].get("run_attempt")) == attempt, "Original Prepare is not confirmed successful.")
    artifact = gh_api(f"repos/{REPOSITORY}/actions/artifacts/{artifact_id}")
    origin = artifact.get("workflow_run") if isinstance(artifact, dict) else None
    require(isinstance(origin, dict) and str(origin.get("id")) == run
            and origin.get("head_sha") == env["GITHUB_SHA"] and origin.get("head_branch") == "main"
            and str(artifact.get("id")) == artifact_id
            and artifact.get("name") == f"release-handoff-{run}-{attempt}"
            and artifact.get("expired") is False and artifact.get("digest") == f"sha256:{digest}",
            "Artifact does not belong to the successful Prepare attempt.")


def pull_requests(branch: str, title: str) -> tuple[list, list]:
    # gh читает все страницы REST API, не полагаясь на задержки поискового индекса.
    def list_pulls(*fields: str) -> list:
        pages = gh_api(f"repos/{REPOSITORY}/pulls", "per_page=100", *fields, paginate=True)
        require(isinstance(pages, list) and all(isinstance(page, list) for page in pages), "Incomplete PR listing.")
        return [pull for page in pages for pull in page]
    exact = list_pulls("state=open", f"head={REPOSITORY.split('/')[0]}:{branch}")
    conflicts = [pull for pull in list_pulls("state=open")
                 if (pull["title"] == title or pull["head"]["ref"].startswith("automation/umbriel-"))
                 and (pull["head"]["ref"] != branch or pull["head"].get("repo") is None
                      or pull["head"]["repo"]["full_name"] != REPOSITORY)]
    require(all(pull["head"]["ref"] == branch and pull["head"]["repo"] is not None
                and pull["head"]["repo"]["full_name"] == REPOSITORY for pull in exact), "Inconclusive exact-head PR lookup.")
    return exact, conflicts


def matches_pr(pull: dict, commit: str, base: str) -> bool:
    return (pull.get("state") == "open" and pull.get("draft") is True
            and pull["head"]["sha"] == commit and pull["base"]["ref"] == "main"
            and pull["base"]["sha"] == base and pull["base"]["repo"]["full_name"] == REPOSITORY)


def stage_candidate(root: Path, evidence: dict, patch: bytes, env: dict) -> tuple[object, str]:
    from overlay_policy import SHA, README_FILES, check_release_update, read_state, update_readme_text, validate_state_ebuilds
    from prepare_release import candidate_pair, validate_candidate_paths, verify_manifests, verify_sources
    from watch_release import GitHubClient

    require(isinstance(evidence, dict) and set(evidence) == {
        'base', 'tree', 'run', 'attempt', 'pair', 'release_tags', 'packaging_changes', 'archives', 'resolver'
    }, 'Invalid candidate evidence.')
    require((evidence['base'], evidence['run'], evidence['attempt']) ==
            (env['GITHUB_SHA'], env['GITHUB_RUN_ID'], env['PREPARE_ATTEMPT']), 'Candidate identity mismatch.')
    require(isinstance(evidence['tree'], str) and SHA.fullmatch(evidence['tree']) is not None
            and evidence['resolver'] == 'passed', 'Invalid candidate tree or resolver result.')
    verify_checkout(root, env['GITHUB_SHA'])
    before = read_state(root)
    candidate = candidate_pair({'pair': evidence['pair']})
    for name in ('umbriel', 'portal'):
        check_release_update(name, getattr(before.current, name), getattr(candidate, name),
                             getattr(before.previous, name) if before.previous else None)
    require(candidate != before.current, 'Candidate does not update either component.')
    require(isinstance(evidence['release_tags'], dict), 'Invalid release tags.')
    verify_sources(GitHubClient(env.get('GH_TOKEN')), candidate, before,
                   evidence['release_tags'], evidence['packaging_changes'])
    readmes = {name: (root / name).read_text() for name in README_FILES}
    git(root, 'apply', '--index', '--whitespace=error', '-', input=patch)
    after = read_state(root)
    require(after.previous == before.current and after.current == candidate, 'Invalid pair rotation.')
    validate_state_ebuilds(root, strict=True)
    validate_candidate_paths(root, before, after)
    for name, language in README_FILES.items():
        expected = update_readme_text(readmes[name], after, language, name)
        require((root / name).read_text() == expected, f'Unexpected README changes: {name}.')
    require(isinstance(evidence['archives'], dict), 'Invalid archive evidence.')
    verify_manifests(root, evidence['archives'])
    tree = verify_candidate_index(root, before, after)
    require(tree == evidence['tree'], 'Candidate tree differs from Prepare.')
    return candidate, tree


def publish_candidate(root: Path, candidate, tree: str, evidence: dict, git_env: dict) -> str:
    base = evidence["base"]
    branch = f"automation/umbriel-release-{candidate.umbriel.sha[:12]}-{candidate.portal.sha[:12]}"
    title = f"[release-update] Umbriel {candidate.umbriel.version} / portal {candidate.portal.version}"
    ref = f"refs/heads/{branch}"
    verify_remote_base(root, base, git_env)
    exact, conflicts = pull_requests(branch, title)
    require(not conflicts, "Another open PR conflicts with this release.")
    head = remote_ref(root, ref, git_env)
    if head is not None:
        # Существующую ветку не перезаписываем; повторно используем только проверенное дерево на той же базе.
        git(root, "fetch", "--no-tags", "--no-recurse-submodules", "origin", ref, env=git_env)
        actual = git(root, "rev-parse", "FETCH_HEAD", "FETCH_HEAD^{tree}").decode().splitlines()
        parents = git(root, "rev-list", "--parents", "-n", "1", "FETCH_HEAD").decode().split()
        require(actual == [head, tree] and parents == [head, base], "Existing branch differs from verified candidate; owner review required.")
        commit = head
        print(f"Reusing verified {ref} at {commit}", flush=True)
        if exact:
            require(len(exact) == 1 and matches_pr(exact[0], commit, base), "Existing PR requires owner review.")
            return exact[0]["html_url"]
    else:
        require(not exact, "Open PR for candidate branch requires owner review.")
        git(root, "-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "-m", f"update: Umbriel {candidate.umbriel.version} / portal {candidate.portal.version}")
        commit = git(root, "rev-parse", "HEAD").decode().strip()
        require(git(root, "rev-parse", "HEAD^{tree}", "HEAD^").decode().splitlines() == [tree, base], "Local commit differs from candidate.")
        verify_remote_base(root, base, git_env)
        require(not any(pull_requests(branch, title)), "PR state changed before push.")
        output = git(root, "push", "--porcelain", f"--force-with-lease={ref}:", "origin", f"HEAD:{ref}", env=git_env)
        require([line for line in output.splitlines() if b"\t" in line] == [f"*\tHEAD:{ref}\t[new branch]".encode()],
                "Push did not confirm creation of a new branch.")
        print(f"Created {ref} at {commit}", flush=True)
    verify_remote_base(root, base, git_env)
    require(remote_ref(root, ref, git_env) == commit, "Candidate branch changed before PR creation.")
    require(not any(pull_requests(branch, title)), "PR state changed before creation.")
    from overlay_policy import UPSTREAM_REPOS, read_state
    previous = read_state(root).previous
    require(previous is not None, "Missing previous pair.")
    lines = ["| Package | Previous version / SHA | Candidate version / SHA | Release | Compare |",
             "| --- | --- | --- | --- | --- |"]
    for name, repo in UPSTREAM_REPOS.items():
        old, new = getattr(previous, name), getattr(candidate, name)
        tag = evidence['release_tags'].get(name)
        url = f'https://github.com/{repo}'
        release = f'[{tag}]({url}/releases/tag/{tag})' if tag else '—'
        compare = f'[compare]({url}/compare/{old.sha}...{new.sha})' if old != new else '—'
        lines.append(f'| {name} | `{old.version}` / `{old.sha}` | `{new.version}` / `{new.sha}` | {release} | {compare} |')
    changes = "\n".join(f"- `{name}`: `{value['old']}` → `{value['new']}`"
                        for name, value in sorted(evidence['packaging_changes'].items()))
    body = ("\n".join(lines) + f"\n\nBase: `{base}`\n"
            f"Prepare: https://github.com/{REPOSITORY}/actions/runs/{evidence['run']}/attempts/{evidence['attempt']}\n\n"
            "Source, Manifest, rotation, pkgcheck and Portage resolver: passed. Unit tests: separate CI.\n\n"
            f"Packaging changes:\n{changes}\n\n"
            "Owner: review the PR and CI, build and test both packages in one Umbriel session before merging.")
    subprocess.run(["gh", "pr", "create", "--repo", REPOSITORY, "--head", branch, "--base", "main",
                    "--title", title, "--body", body, "--draft"], check=True, capture_output=True, text=True, timeout=60)
    exact, conflicts = pull_requests(branch, title)
    require(not conflicts and len(exact) == 1 and matches_pr(exact[0], commit, base), "Draft PR could not be confirmed; inspect remote state.")
    return exact[0]["html_url"]


def main() -> int:
    import argparse
    import sys
    from release_handoff import read_artifact
    from watch_release import DiscoveryError

    parser = argparse.ArgumentParser()
    parser.add_argument('--repository-root', type=Path, default=Path.cwd())
    parser.add_argument('--download', type=Path, required=True)
    args = parser.parse_args()
    env = dict(os.environ)
    try:
        auth = authenticated_git_environment(env['GH_TOKEN'])
        publication_preflight(args.repository_root, env, auth)
        evidence, patch = read_artifact(args.download)
        candidate, tree = stage_candidate(args.repository_root, evidence, patch, env)
        try:
            url = publish_candidate(args.repository_root, candidate, tree, evidence, auth)
        except (PolicyError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            branch = f'automation/umbriel-release-{candidate.umbriel.sha[:12]}-{candidate.portal.sha[:12]}'
            title = f'[release-update] Umbriel {candidate.umbriel.version} / portal {candidate.portal.version}'
            try:
                print(f"Remote branch: {remote_ref(args.repository_root, 'refs/heads/' + branch, auth) or 'absent'}")
                exact, conflicts = pull_requests(branch, title)
                print(f"PRs: {[pull['html_url'] for pull in exact + conflicts] or 'none'}")
            except (PolicyError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                print('Remote state unknown; inspect branch and PRs before retrying.')
            raise
        print(f'Draft PR confirmed: {url}')
        with Path(env['GITHUB_STEP_SUMMARY']).open('a') as summary:
            print(f'Draft PR confirmed: {url}', file=summary)
        return 0
    except (PolicyError, DiscoveryError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print(f'Publish failed: {error}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
