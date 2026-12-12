from __future__ import annotations

import os
from importlib.metadata import distribution

import agent_practice_docs
from tests.conftest import linux_only_node, short_af_unix_directory


def test_package_imports() -> None:
    installed = distribution("agent-practice-docs")
    assert agent_practice_docs.__version__ == installed.version
    assert agent_practice_docs.__version__
    assert agent_practice_docs.__version__[0].isdigit()
    assert {entry.name: entry.value for entry in installed.entry_points} == {
        "agent-practice-docs": "agent_practice_docs.interfaces.cli:app",
    }


def test_linux_only_node_covers_daemon_and_host_checks() -> None:
    assert linux_only_node("tests/project/installer/test_install_host_clis.py::test_x")
    assert linux_only_node("tests/semantic/embedding/server/test_embed_daemon_server.py::test_x")
    assert linux_only_node("tests/semantic/daemon_client/test_embed_daemon_requests.py::test_x")
    assert linux_only_node("tests/semantic/test_embed_daemon_socket_files.py::test_x")
    assert linux_only_node("tests/semantic/test_embed_daemon_machine_settings.py::test_x")
    assert linux_only_node(
        "tests/benchmarks/runtime_trials/test_daemon_runtime_trial_provider.py::test_x"
    )
    host_install = (
        "tests/project/scripts/plugins/test_build_plugin.py::"
        "test_real_install_run_leaves_the_checkout_dist_untouched"
    )
    assert linux_only_node(host_install)
    assert linux_only_node(f"{host_install}[both]")
    assert not linux_only_node("tests/project/test_smoke.py::test_package_imports")
    assert not linux_only_node(
        "tests/semantic/test_embed_daemon_split.py::test_server_does_not_import_client_modules"
    )
    assert not linux_only_node(
        "tests/semantic/test_peer_credentials.py::"
        "test_verify_peer_uid_accepts_the_local_user_without_so_peercred"
    )


def test_short_af_unix_directory_fits_an_embed_socket() -> None:
    with short_af_unix_directory() as directory:
        path = directory / f"embed-{'a' * 24}.sock"
        assert len(os.fsencode(path)) <= 103
