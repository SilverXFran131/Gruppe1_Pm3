"""Launcher safety checks without Docker, network or external services."""

from pathlib import Path
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import run


@pytest.fixture(autouse=True)
def isolated_launcher_checkout(tmp_path, monkeypatch):
    """Mocked launcher tests must not read or lock the user's real checkout."""
    (tmp_path / "Dockerfile.routing").write_text("FROM test-routing-image\n")
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "LOCAL", tmp_path / ".local")
    monkeypatch.setattr(run, "PROJECT_ID", run.hashlib.sha256(str(tmp_path).encode()).hexdigest()[:10])


@pytest.mark.skipif(os.name == "nt", reason="POSIX virtualenv interpreter aliases")
def test_bootstrap_repairs_missing_aliases_without_copying_over_base_python(tmp_path, monkeypatch):
    environment = tmp_path / ".venv"
    builder = run.venv.EnvBuilder
    builder(symlinks=True).create(environment)
    versioned = environment / "bin" / f"python3.{sys.version_info.minor}"
    assert versioned.is_file()
    (environment / "bin" / "python").unlink()
    (environment / "bin" / "python3").unlink()

    # Exercise the real filesystem repair without installing pip in this fixture.
    def without_pip(**options):
        return builder(**{**options, "with_pip": False})

    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "LOCAL", tmp_path / ".local")
    monkeypatch.setattr(run.venv, "EnvBuilder", without_pip)
    execute = Mock()
    monkeypatch.setattr(run.os, "execv", execute)

    run.bootstrap(["--prepare-only"])

    python = environment / "bin" / "python"
    assert python.is_file()
    assert (environment / "bin" / "python3").is_file()
    assert python.samefile(versioned)
    execute.assert_called_once_with(str(python), [str(python), str(tmp_path / "run.py"), "--prepare-only"])


def test_options_and_conflicting_ports(tmp_path):
    args = run.parse_args(["--data-dir", str(tmp_path), "--bbox", "46", "7", "47", "8", "--padding", "0.2"])
    assert args.data_dir == tmp_path.resolve()
    assert args.bbox == [46, 7, 47, 8]
    assert args.padding == 0.2
    assert args.osrm_threads == 2
    assert args.verify_data is False
    assert run.parse_args(["--verify-data"]).verify_data is True
    assert run.parse_args(["--osrm-threads", "1"]).osrm_threads == 1
    with pytest.raises(SystemExit):
        run.parse_args(["--port", "5002"])


@pytest.mark.parametrize("value", ["0", "-1", "1.5"])
def test_invalid_thread_limits_are_rejected(value):
    with pytest.raises(SystemExit):
        run.parse_args(["--osrm-threads", value])


def test_stage_reports_elapsed_time_and_preserves_failure(monkeypatch, capsys):
    monkeypatch.setattr(run.time, "monotonic", Mock(side_effect=[10, 12, 20, 23]))
    with run.stage("Preparing data"):
        pass
    with pytest.raises(ValueError, match="bad source"):
        with run.stage("Importing data"):
            raise ValueError("bad source")
    output = capsys.readouterr().out
    assert "Preparing data finished in 2.0s" in output
    assert "Importing data stopped after 3.0s" in output


def test_cached_python_packages_are_reported_without_reinstalling(tmp_path, monkeypatch, capsys):
    environment = tmp_path / ".venv"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True)
    python.touch()
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("example==1.0\n")
    (environment / ".requirements.sha256").write_text(run.hashlib.sha256(requirements.read_bytes()).hexdigest())
    monkeypatch.setattr(run, "ROOT", tmp_path)
    monkeypatch.setattr(run, "LOCAL", tmp_path / ".local")
    monkeypatch.setattr(run.sys, "prefix", str(environment))
    command = Mock()
    monkeypatch.setattr(run.subprocess, "run", command)
    run.bootstrap([])
    command.assert_not_called()
    assert "Python packages are up to date" in capsys.readouterr().out


def test_docker_preflight_reports_allocated_memory_and_thread_limit(monkeypatch, capsys):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    monkeypatch.setattr(run.shutil, "which", lambda _: "/usr/local/bin/docker")
    runtime = run.Runtime(run.parse_args([]))
    runtime.run = Mock(side_effect=["28.0.0|4294967296\n", "", "cached-mongo-image\n"])
    runtime.recover_containers = Mock()
    runtime.preflight()
    runtime.recover_containers.assert_called_once()
    output = capsys.readouterr().out
    assert "4.0 GiB RAM allocated" in output
    assert "not disk space; excludes swap" in output
    assert "OSRM will use 2 threads" in output
    assert len(runtime.run.call_args_list) == 3


def test_occupied_port_is_rejected(monkeypatch):
    occupied = Mock()
    occupied.bind.side_effect = OSError("Address in use")
    socket_context = Mock()
    socket_context.__enter__ = Mock(return_value=occupied)
    socket_context.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(run.socket, "socket", lambda: socket_context)
    with pytest.raises(RuntimeError, match="occupied"):
        run.require_free_port(5001)


def test_tool_mounts_only_approved_paths(tmp_path):
    runtime = run.Runtime(run.parse_args(["--data-dir", str(tmp_path)]))
    runtime.docker = Mock(return_value="result")
    path = tmp_path / "a directory" / "roads.osm.pbf"
    assert runtime.tool("osmium", "fileinfo", path, capture=True) == "result"
    command = runtime.docker.call_args.args[0]
    assert command[-1] == "/data/a directory/roads.osm.pbf"
    assert runtime.docker.call_args.kwargs == {"capture": True}
    with pytest.raises(ValueError, match="outside"):
        runtime.container_path(Path("/somewhere/unmounted.osm.pbf"))


@pytest.mark.parametrize("backend", ["docker", "native"])
@pytest.mark.parametrize("tool", ["osrm-extract", "osrm-partition", "osrm-customize"])
def test_preparation_tools_receive_thread_limit(tmp_path, backend, tool):
    runtime = run.Runtime(run.parse_args(["--backend", backend, "--data-dir", str(tmp_path), "--osrm-threads", "1"]))
    runtime.binaries[tool] = tool
    runtime.run = Mock(return_value="")
    runtime.docker = Mock(return_value="")
    runtime.tool(tool, tmp_path / "roads.osrm")
    command = (runtime.run if backend == "native" else runtime.docker).call_args.args[0]
    position = command.index("-t")
    assert str(command[position + 1]) == "1"
    if backend == "docker":
        assert command[command.index("--cpus") + 1] == "1"


@pytest.mark.parametrize("backend", ["docker", "native"])
def test_osmium_limits_worker_pool_and_queues(tmp_path, backend):
    runtime = run.Runtime(run.parse_args(["--backend", backend, "--data-dir", str(tmp_path)]))
    runtime.binaries["osmium"] = "osmium"
    runtime.run = Mock(return_value="")
    runtime.docker = Mock(return_value="")
    runtime.tool("osmium", "merge", tmp_path / "source.osm.pbf")
    command = (runtime.run if backend == "native" else runtime.docker).call_args.args[0]
    assert "-t" not in command
    for key, value in run.OSMIUM_LIMITS.items():
        assert runtime.environment[key] == value == "2"
        if backend == "docker":
            assert f"{key}={value}" in command
    if backend == "docker":
        assert command[command.index("--cpus") + 1] == "2"


@pytest.mark.parametrize("backend", ["docker", "native"])
def test_routing_server_receives_thread_limit(tmp_path, monkeypatch, backend):
    runtime = run.Runtime(run.parse_args(["--backend", backend, "--data-dir", str(tmp_path), "--osrm-threads", "1"]))
    runtime.binaries["osrm-routed"] = "osrm-routed"
    runtime.start = Mock(return_value=SimpleNamespace(poll=lambda: None))
    runtime.docker = Mock()
    connection = Mock()
    connection.__enter__ = Mock(return_value=connection)
    connection.__exit__ = Mock(return_value=False)
    monkeypatch.setattr(run, "require_free_port", lambda _: None)
    monkeypatch.setattr(run.socket, "create_connection", lambda *args, **kwargs: connection)
    runtime.start_osrm(tmp_path / "roads.osrm")
    command = (runtime.start if backend == "native" else runtime.docker).call_args.args[0]
    position = command.index("-t")
    assert str(command[position + 1]) == "1"


def test_docker_oom_is_inspected_before_failed_container_is_removed(monkeypatch):
    runtime = run.Runtime(run.parse_args([]))
    process = SimpleNamespace(returncode=137, communicate=lambda: ("", None))
    runtime.start = Mock(return_value=process)
    inspect_and_remove = Mock(side_effect=[
        SimpleNamespace(returncode=0, stdout="true\n"), SimpleNamespace(returncode=0),
    ])
    monkeypatch.setattr(run.subprocess, "run", inspect_and_remove)

    with pytest.raises(RuntimeError, match="Docker reports that the process ran out of memory") as error:
        runtime.docker([runtime.image, "osrm-extract"])

    command = runtime.start.call_args.args[0]
    name = command[command.index("--name") + 1]
    assert runtime.containers == []
    assert "--rm" not in runtime.start.call_args.args[0]
    assert inspect_and_remove.call_args_list[0].args[0] == ["docker", "inspect", "--format", "{{.State.OOMKilled}}", name]
    assert inspect_and_remove.call_args_list[1].args[0] == ["docker", "rm", "-f", name]
    assert "Cached downloads are kept" in str(error.value)
    assert "RAM, not disk space" in str(error.value)
    assert "Settings > Resources > Advanced" in str(error.value)
    assert "disk image limit controls storage and does not add RAM" in str(error.value)
    assert "--osrm-threads 1 reduces some worker overhead" in str(error.value)
    assert "graph itself still needs memory" in str(error.value)


@pytest.mark.parametrize("returncode", [137, -9])
def test_killed_command_does_not_claim_unconfirmed_oom(returncode):
    runtime = run.Runtime(run.parse_args(["--backend", "native"]))
    runtime.start = Mock(return_value=SimpleNamespace(returncode=returncode, communicate=lambda: ("", None)))
    with pytest.raises(RuntimeError, match="does not confirm it") as error:
        runtime.run(["osrm-extract", "roads.osm.pbf"])
    assert "Make more memory available" in str(error.value)
    assert "Docker reports" not in str(error.value)


def test_inspection_failure_preserves_original_killed_command_error(monkeypatch):
    runtime = run.Runtime(run.parse_args([]))
    runtime.start = Mock(return_value=SimpleNamespace(returncode=137, communicate=lambda: ("", None)))
    monkeypatch.setattr(run.subprocess, "run", Mock(side_effect=OSError("Docker disconnected")))
    with pytest.raises(run.CleanupIncompleteError, match=r"Command failed \(137\)") as error:
        runtime.docker([runtime.image, "osrm-extract"])
    assert "does not confirm it" in str(error.value)
    assert error.value.preserve_working_files is True
    assert len(runtime.containers) == 1


def test_cleanup_targets_only_session_containers(monkeypatch):
    runtime = run.Runtime(run.parse_args([]))
    runtime.containers = ["owned-one", "owned-two"]
    command = Mock(return_value=SimpleNamespace(returncode=0))
    monkeypatch.setattr(run.subprocess, "run", command)
    assert runtime.close() is True
    assert [call.args[0] for call in command.call_args_list] == [
        ["docker", "stop", "--time", "5", "owned-two"], ["docker", "rm", "-f", "owned-two"],
        ["docker", "stop", "--time", "5", "owned-one"], ["docker", "rm", "-f", "owned-one"],
    ]
    assert runtime.containers == []
    runtime.close()
    assert command.call_count == 4


def test_shutdown_stops_pending_docker_client_before_removing_container():
    runtime = run.Runtime(run.parse_args([]))
    runtime.containers = ["starting-service"]
    runtime.processes = [object()]
    events = []
    runtime.stop_process = Mock(side_effect=lambda _: events.append("stop client") or True)
    runtime.remove_container = Mock(side_effect=lambda *args, **kwargs: events.append("remove container") or True)
    assert runtime.close() is True
    assert events == ["stop client", "remove container"]


def test_completed_containers_leave_registry_and_names_are_not_reused(monkeypatch):
    runtime = run.Runtime(run.parse_args([]))
    runtime.run = Mock(return_value="tool output")
    monkeypatch.setattr(run.subprocess, "run", Mock(return_value=SimpleNamespace(returncode=0)))
    for _ in range(2):
        assert runtime.docker([runtime.image, "osmium", "--version"]) == "tool output"
        assert runtime.containers == []
    first, second = [call.args[0] for call in runtime.run.call_args_list]
    assert first[first.index("--name") + 1] != second[second.index("--name") + 1]
    assert f"{run.PROJECT_LABEL}={run.PROJECT_ID}" in first
    assert f"{run.ROOT_LABEL}={run.ROOT}" in first
    assert f"{run.SESSION_LABEL}={runtime.session}" in first


def test_failed_cleanup_is_reported_and_retry_keeps_only_unresolved_containers(monkeypatch, capsys):
    runtime = run.Runtime(run.parse_args([]))
    runtime.containers = ["pending", "finished"]

    def control(arguments, timeout=10):
        if "finished" in arguments:
            return SimpleNamespace(returncode=0, stdout="")
        return None  # Disconnected Docker must not count as an absent container.

    runtime.docker_control = Mock(side_effect=control)
    assert runtime.close() is False
    assert runtime.containers == ["pending"]
    assert "could not confirm removal of pending" in capsys.readouterr().out
    runtime.docker_control = Mock(return_value=SimpleNamespace(returncode=0, stdout=""))
    assert runtime.close() is True
    assert runtime.containers == []
    assert all("finished" not in call.args[0] for call in runtime.docker_control.call_args_list)


def test_already_removed_service_requires_successful_inventory():
    runtime = run.Runtime(run.parse_args([]))
    runtime.containers = ["gone"]
    runtime.docker_control = Mock(side_effect=[
        SimpleNamespace(returncode=1, stdout=""), SimpleNamespace(returncode=0, stdout=""),
    ])
    assert runtime.remove_container("gone") is True
    assert runtime.containers == []
    assert runtime.docker_control.call_args.args[0] == [
        "ps", "-a", "--filter", "name=^/gone$", "--format", "{{.Names}}",
    ]


def test_second_interrupt_during_cleanup_is_ignored_and_handlers_restored():
    runtime = run.Runtime(run.parse_args([]))
    runtime.containers = ["owned"]
    signals = [run.signal.SIGINT, run.signal.SIGTERM]
    if hasattr(run.signal, "SIGHUP"):
        signals.append(run.signal.SIGHUP)
    previous = {signum: run.signal.getsignal(signum) for signum in signals}

    def control(*_args, **_kwargs):
        for signum in signals:
            run.signal.raise_signal(signum)
        return SimpleNamespace(returncode=0)

    runtime.docker_control = control
    assert runtime.close() is True
    assert {signum: run.signal.getsignal(signum) for signum in previous} == previous


@pytest.mark.parametrize("backend", ["docker", "native"])
def test_interrupted_tool_stops_before_callers_file_cleanup(monkeypatch, backend):
    runtime = run.Runtime(run.parse_args(["--backend", backend]))
    events = []
    process = Mock(returncode=None, pid=123456)
    process.communicate.side_effect = KeyboardInterrupt
    process.poll.side_effect = lambda: process.returncode

    def wait(**_kwargs):
        process.returncode = -15
        events.append("client stopped")

    process.wait.side_effect = wait
    monkeypatch.setattr(run.os, "killpg", Mock(), raising=False)
    runtime.start = Mock(return_value=process)
    runtime.processes.append(process)

    def control(arguments, **_kwargs):
        assert arguments[:2] == ["rm", "-f"]
        events.append("container removed")
        return SimpleNamespace(returncode=0)

    runtime.docker_control = control
    with pytest.raises(KeyboardInterrupt):
        try:
            if backend == "docker":
                runtime.docker([runtime.image, "osmium", "merge"])
            else:
                runtime.run(["osmium", "merge"])
        finally:
            events.append("caller file cleanup")
    expected = ["client stopped", "container removed", "caller file cleanup"] if backend == "docker" else [
        "client stopped", "caller file cleanup",
    ]
    assert events == expected
    assert runtime.processes == runtime.containers == []


def test_successful_tool_with_failed_removal_requests_working_file_preservation():
    runtime = run.Runtime(run.parse_args([]))
    runtime.run = Mock(return_value="")
    runtime.docker_control = Mock(return_value=None)
    with pytest.raises(run.CleanupIncompleteError) as error:
        runtime.docker([runtime.image, "osmium", "merge"])
    assert error.value.preserve_working_files


def test_unstoppable_native_tool_preserves_files_and_remains_pending(monkeypatch):
    runtime = run.Runtime(run.parse_args(["--backend", "native"]))
    process = Mock(returncode=None, pid=123456)
    process.communicate.side_effect = KeyboardInterrupt
    process.poll.return_value = None
    process.wait.side_effect = run.subprocess.TimeoutExpired("osmium", 1)
    runtime.start = Mock(return_value=process)
    runtime.processes.append(process)
    monkeypatch.setattr(run.os, "killpg", Mock(), raising=False)
    with pytest.raises(run.CleanupIncompleteError, match="Could not stop") as error:
        runtime.run(["osmium", "merge"])
    assert error.value.preserve_working_files
    assert runtime.processes == [process]


def test_recovery_refuses_to_run_without_project_lock():
    runtime = run.Runtime(run.parse_args([]))
    runtime.docker_control = Mock()
    with pytest.raises(RuntimeError, match="requires the project lock"):
        runtime.recover_containers()
    runtime.docker_control.assert_not_called()


def test_recovery_scopes_labels_and_legacy_mounts_to_this_checkout(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "LOCAL", tmp_path / "local")
    runtime = run.Runtime(run.parse_args(["--data-dir", str(tmp_path)]))
    prefix = f"pm3-{run.PROJECT_ID}-12345"
    labels = {run.PROJECT_LABEL: run.PROJECT_ID, run.ROOT_LABEL: str(run.ROOT), run.SESSION_LABEL: "12345"}
    mount = {"Type": "bind", "Source": str(tmp_path), "Destination": "/data"}
    candidates = [
        {"Name": f"/{prefix}-0", "Config": {"Labels": labels}},
        {"Name": f"/{prefix}-1", "Mounts": [mount]},
        {"Name": f"/{prefix}-2", "Mounts": [{"Type": "volume", "Name": f"pm3-{run.PROJECT_ID}-mongo", "Destination": "/data/db"}]},
        {"Name": f"/{prefix}-3", "Config": {"Labels": {**labels, run.ROOT_LABEL: "/another/checkout"}}, "Mounts": [mount]},
        {"Name": f"/{prefix}-4", "Mounts": [{**mount, "Source": "/another/data"}]},
        {"Name": f"/{prefix}-5-extra", "Mounts": [mount]},
        {"Name": "/another-project-12345-0", "Mounts": [mount]},
        {"Name": f"/{prefix}-6", "Config": {"Labels": {**labels, run.SESSION_LABEL: "different"}}},
        {"Name": f"/{prefix}-7", "Mounts": [{"Type": "bind", "Source": str(run.ROOT / "profiles"), "Destination": "/profiles"}]},
    ]
    removed = []

    def control(arguments, **_kwargs):
        if arguments[0] == "ps":
            assert arguments == ["ps", "-a", "--filter", f"name=^/pm3-{run.PROJECT_ID}-", "--format", "{{.ID}}"]
            return SimpleNamespace(returncode=0, stdout=" ".join(map(str, range(len(candidates)))))
        if arguments[0] == "inspect":
            return SimpleNamespace(returncode=0, stdout=json.dumps([candidates[int(arguments[1])]]))
        if arguments[0] == "rm":
            removed.append(arguments[-1])
        return SimpleNamespace(returncode=0, stdout="")

    runtime.docker_control = control
    with run.project_lock():
        runtime.recover_containers()
    assert removed == [f"{prefix}-{number}" for number in (0, 1, 2, 7)]
    assert runtime.containers == []
    assert run._project_lock_held is False


def test_recovery_failure_blocks_preparation_and_keeps_pending_ownership(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "LOCAL", tmp_path / "local")
    runtime = run.Runtime(run.parse_args([]))
    name = f"{runtime.prefix}-0"
    container = {"Name": "/" + name, "Config": {"Labels": {
        run.PROJECT_LABEL: run.PROJECT_ID, run.ROOT_LABEL: str(run.ROOT), run.SESSION_LABEL: runtime.session,
    }}}
    runtime.docker_control = Mock(side_effect=[
        SimpleNamespace(returncode=0, stdout="container-id"),
        SimpleNamespace(returncode=0, stdout=json.dumps([container])),
    ])
    runtime.remove_container = Mock(return_value=False)
    with run.project_lock(), pytest.raises(run.CleanupIncompleteError, match="Previous project containers"):
        runtime.recover_containers()
    assert runtime.containers == [name]


def test_external_mongo_is_not_started_or_owned(monkeypatch):
    from src import database
    monkeypatch.setenv("MONGODB_URI", "mongodb://external.example:27017")
    collection = Mock()
    monkeypatch.setattr(database, "get_collection", lambda: collection)
    runtime = run.Runtime(run.parse_args([]))
    runtime.docker = Mock()
    assert runtime.start_mongo() is collection
    runtime.docker.assert_not_called()
    assert runtime.containers == []
    collection.database.client.admin.command.assert_called_once_with("ping")


@pytest.mark.parametrize("failure, expected", [(KeyboardInterrupt, 0), (RuntimeError, 1)])
def test_setup_failure_always_cleans_up(tmp_path, monkeypatch, failure, expected):
    from src import download_osm
    monkeypatch.setattr(run, "LOCAL", tmp_path / "local")
    monkeypatch.setattr(run, "bootstrap", lambda *_: None)
    runtime = Mock()
    monkeypatch.setattr(run, "Runtime", lambda _: runtime)
    monkeypatch.setattr(download_osm, "prepare_data", Mock(side_effect=failure("interrupted")))
    assert run.main(["--prepare-only", "--data-dir", str(tmp_path / "data")]) == expected
    runtime.close.assert_called_once()


def test_preflight_precedes_ports_and_data_verification_flag_is_passed(tmp_path, monkeypatch):
    from src import download_osm
    monkeypatch.setattr(run, "LOCAL", tmp_path / "local")
    monkeypatch.setattr(run, "bootstrap", lambda *_: None)
    monkeypatch.delenv("MONGODB_URI", raising=False)
    events = []
    runtime = Mock()
    runtime.preflight.side_effect = lambda: events.append("preflight")
    monkeypatch.setattr(run, "Runtime", lambda _: runtime)
    monkeypatch.setattr(run, "require_free_port", lambda port: events.append(port))

    def prepare(*_args, **kwargs):
        assert kwargs["verify_data"] is True
        assert run._project_lock_held
        events.append("prepare")
        raise RuntimeError("test stops before service startup")

    monkeypatch.setattr(download_osm, "prepare_data", prepare)
    assert run.main(["--verify-data", "--data-dir", str(tmp_path / "data")]) == 1
    assert events == ["preflight", 5001, 5002, 27018, "prepare"]


def test_incomplete_shutdown_is_not_reported_as_finished(tmp_path, monkeypatch, capsys):
    from src import download_osm
    monkeypatch.setattr(run, "LOCAL", tmp_path / "local")
    monkeypatch.setattr(run, "bootstrap", lambda *_: None)
    runtime = Mock()
    runtime.close.return_value = False
    monkeypatch.setattr(run, "Runtime", lambda _: runtime)
    monkeypatch.setattr(download_osm, "prepare_data", Mock(side_effect=KeyboardInterrupt))
    assert run.main(["--prepare-only", "--data-dir", str(tmp_path / "data")]) == 1
    output = capsys.readouterr()
    assert "Stopping this session's services finished" not in output.out
    assert "Cleanup is incomplete" in output.err
    assert "Stopped. Downloaded data" not in output.out


def test_exited_dependency_is_reported():
    runtime = run.Runtime(run.parse_args([]))
    runtime.services = [("OSRM", SimpleNamespace(poll=lambda: 137, returncode=137))]
    with pytest.raises(RuntimeError, match="OSRM exited unexpectedly"):
        runtime.check()
