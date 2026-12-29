from __future__ import annotations

import argparse
import errno
import hashlib
import os
import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

if not __package__:  # run by path, as install.sh and the justfile do
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.plugin_mcp import (
    CLIENT_DEVICE_CHOICES,
    DEFAULT_CLIENT_DEVICE,
    DISTRIBUTIONS,
    mcp_config,
    resolve_distribution,
    validate_client_device,
)
from scripts.plugin_payload import (
    copy_payload,
    plugin_root_in,
    read_json,
    write_json,
    write_manifests,
)
from scripts.plugin_runtime import (
    LOCAL_BIN_DIR_ENV,
    RUNTIME_ROOT_ENV,
)
from scripts.plugin_spec import DEFAULT_WHEEL_DIR, ROOT, PluginBuildSpec
from scripts.plugin_version import plugin_version, release_pin

DEFAULT_REPO_URL = "https://github.com/sengine-team/agent-practice-docs"
BUILD_MARKER = ".agent-practice-docs-plugin-build"


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Stage agent-practice-docs host plugin artifacts.")
    parser.add_argument("--host", choices=("codex", "claude", "grok", "agy"), required=True)
    parser.add_argument("--mode", choices=("local", "repo", "client", "bridge"), required=True)
    parser.add_argument("--target", type=Path, default=None)
    parser.add_argument(
        "--snapshot-parent",
        type=Path,
        default=None,
        help=(
            "Publish an immutable, content-addressed build beneath this directory. "
            "The target name remains the host-mode label."
        ),
    )
    parser.add_argument("--local-source", type=Path, default=ROOT)
    parser.add_argument("--repo-url", default=DEFAULT_REPO_URL)
    parser.add_argument("--repo-ref", default=None)
    parser.add_argument(
        "--distribution",
        choices=DISTRIBUTIONS,
        default=os.environ.get("AGENT_PRACTICE_DOCS_DISTRIBUTION") or None,
        help="Package name override for repo mode and client install guidance.",
    )
    parser.add_argument(
        "--wheel-dir",
        default=os.environ.get("AGENT_PRACTICE_DOCS_WHEEL_DIR", DEFAULT_WHEEL_DIR),
        help="Shared directory holding the published base wheel (client mode).",
    )
    parser.add_argument(
        "--tool-bin-dir",
        default=os.environ.get("AGENT_PRACTICE_DOCS_TOOL_BIN_DIR"),
        help=(
            "Directory holding the installed Agent Practice Docs entry point (client mode). "
            "Defaults to `uv tool dir --bin`."
        ),
    )
    parser.add_argument(
        "--local-bin-dir",
        default=os.environ.get(LOCAL_BIN_DIR_ENV),
        help="Installed entry point dir outside the checkout (local mode; skips the build).",
    )
    parser.add_argument(
        "--bridge-command",
        default=os.environ.get("AGENT_PRACTICE_DOCS_BRIDGE_COMMAND"),
        help=(
            "Absolute host wrapper the bridge-mode MCP manifest launches. Defaults to "
            "AGENT_PRACTICE_DOCS_BRIDGE_COMMAND."
        ),
    )
    parser.add_argument(
        "--client-device",
        choices=CLIENT_DEVICE_CHOICES,
        default=DEFAULT_CLIENT_DEVICE,
        help="Shared embedding daemon device to connect to (client mode; default: cpu).",
    )
    parser.add_argument("--cachebuster", default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _argument_parser().parse_args(argv)

    target = args.target or ROOT / "dist" / f"{args.host}-{args.mode}"
    spec = PluginBuildSpec(
        host=args.host,
        mode=args.mode,
        local_source=args.local_source,
        repo_url=args.repo_url,
        repo_ref=args.repo_ref or release_pin(),
        distribution=args.distribution,
        wheel_dir=args.wheel_dir,
        tool_bin_dir=args.tool_bin_dir,
        local_bin_dir=args.local_bin_dir,
        bridge_command=args.bridge_command,
        client_device=args.client_device,
        cachebuster=args.cachebuster,
    )
    if args.snapshot_parent is None:
        build_plugin(spec, target=target)
    else:
        target = _build_snapshot(
            spec, snapshot_parent=args.snapshot_parent, target_name=target.name
        )
    print(target)
    return 0


def _build_snapshot(spec: PluginBuildSpec, *, snapshot_parent: Path, target_name: str) -> Path:
    snapshot_parent.mkdir(parents=True, exist_ok=True)
    temporary_parent = Path(tempfile.mkdtemp(prefix=f".{target_name}.", dir=snapshot_parent))
    temporary_target = temporary_parent / "artifact"
    try:
        build_plugin(replace(spec, cachebuster="snapshot"), target=temporary_target)
        version_digest = _tree_digest(temporary_target)
        _rewrite_snapshot_version(spec, target=temporary_target, content_digest=version_digest)
        digest = _tree_digest(temporary_target)
        published_target = snapshot_parent / f"{target_name}-{digest}"
        try:
            temporary_target.replace(published_target)
        except OSError as exc:
            if (
                exc.errno not in {errno.EEXIST, errno.ENOTEMPTY, errno.EACCES}
                or not published_target.is_dir()
            ):
                raise
            shutil.rmtree(temporary_target)
        temporary_parent.rmdir()
        return published_target
    except BaseException:
        if temporary_parent.exists():
            shutil.rmtree(temporary_parent)
        raise


def build_plugin(spec: PluginBuildSpec, *, target: Path) -> None:
    """Stage one plugin artifact at *target*."""
    spec = replace(
        spec,
        local_bin_dir=spec.local_bin_dir or os.environ.get(LOCAL_BIN_DIR_ENV),
        runtime_root=spec.runtime_root or os.environ.get(RUNTIME_ROOT_ENV),
    )
    validate_client_device(spec.client_device)
    distribution = resolve_distribution(spec.distribution)
    version = plugin_version(mode=spec.mode, repo_ref=spec.repo_ref, cachebuster=spec.cachebuster)
    server_config = mcp_config(spec, distribution=distribution)

    _prepare_target(target)
    plugin_root = plugin_root_in(target, spec.host)
    plugin_root.mkdir(parents=True)
    copy_payload(plugin_root, host=spec.host)
    if spec.host not in {"agy", "codex", "claude", "grok"}:
        raise ValueError(f"unsupported host: {spec.host}")
    write_manifests(
        host=spec.host,
        mode=spec.mode,
        target=target,
        version=version,
        mcp_config=server_config,
    )
    _write_build_marker(target)


def _rewrite_snapshot_version(spec: PluginBuildSpec, *, target: Path, content_digest: str) -> None:
    if spec.mode == "repo":
        return
    plugin_root = plugin_root_in(target, spec.host)
    manifest_dir = (
        ".antigravity-plugin"
        if spec.host == "agy"
        else ".claude-plugin"
        if spec.host in {"claude", "grok"}
        else ".codex-plugin"
    )
    manifest_path = plugin_root / manifest_dir / "plugin.json"
    manifest = read_json(manifest_path)
    manifest["version"] = plugin_version(
        mode=spec.mode, repo_ref=spec.repo_ref, cachebuster=content_digest[:16]
    )
    write_json(manifest_path, manifest)


def _prepare_target(target: Path) -> None:
    resolved = target.resolve(strict=False)
    if _is_dangerous_target(resolved):
        raise ValueError(f"refusing to build plugin into unsafe target: {target}")
    if target.exists():
        marker = target / BUILD_MARKER
        if not resolved.is_relative_to((ROOT / "dist").resolve()) and not marker.is_file():
            raise ValueError(f"refusing to remove existing unmarked target outside dist/: {target}")
        shutil.rmtree(target)


def _write_build_marker(target: Path) -> None:
    (target / BUILD_MARKER).write_text(
        "agent-practice-docs plugin build artifact\n", encoding="utf-8"
    )


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        if path.is_dir():
            digest.update(b"directory\\0")
            digest.update(relative)
            digest.update(b"\\0")
            continue
        if not path.is_file():
            raise ValueError(f"snapshot contains an unsupported path: {path}")
        digest.update(b"file\\0")
        digest.update(relative)
        digest.update(b"\\0")
        with path.open("rb") as stream:
            hashlib.file_digest(stream, lambda: digest)
    return digest.hexdigest()


def _is_dangerous_target(path: Path) -> bool:
    home = Path.home().resolve()
    dist = (ROOT / "dist").resolve()
    return path in {Path(path.anchor), home, ROOT.resolve(), dist}


if __name__ == "__main__":
    sys.exit(main())
