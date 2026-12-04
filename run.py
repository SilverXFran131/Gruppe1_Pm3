"""Entrypoint for initializing and starting the application"""

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import venv
from uuid import uuid4


ROOT = Path(__file__).resolve().parent
LOCAL = ROOT / ".local"
PROJECT_ID = hashlib.sha256(str(ROOT).encode()).hexdigest()[:10]
PROJECT_LABEL = "pm3.project"
ROOT_LABEL = "pm3.root"
SESSION_LABEL = "pm3.session"
OSMIUM_LIMITS = {
    "OSMIUM_POOL_THREADS": "2",
    "OSMIUM_MAX_INPUT_QUEUE_SIZE": "2",
    "OSMIUM_MAX_OSMDATA_QUEUE_SIZE": "2",
    "OSMIUM_MAX_OUTPUT_QUEUE_SIZE": "2",
    "OSMIUM_MAX_WORK_QUEUE_SIZE": "2",
}
_project_lock_held = False


class CleanupIncompleteError(RuntimeError):
    """Tell data preparation to keep files that an unconfirmed writer may use."""

    preserve_working_files = True


@contextmanager
def defer_interrupts():
    """A second Ctrl+C must not abandon a container while it writes files."""
    handlers = {}
    if threading.current_thread() is threading.main_thread():
        signals = [signal.SIGINT, signal.SIGTERM]
        if hasattr(signal, "SIGHUP"):
            signals.append(signal.SIGHUP)
        for signum in signals:
            handlers[signum] = signal.signal(signum, signal.SIG_IGN)
    try:
        yield
    finally:
        for signum, handler in handlers.items():
            signal.signal(signum, handler)


def log(message):
    """Keep application progress readable beside the tools' own output."""
    print(f"[app] {message}", flush=True)


@contextmanager
def stage(label):
    started = time.monotonic()
    log(f"{label}...")
    try:
        yield
    except BaseException:
        log(f"{label} stopped after {time.monotonic() - started:.1f}s.")
        raise
    else:
        log(f"{label} finished in {time.monotonic() - started:.1f}s.")


def bootstrap(arguments=None):
    """Keep the single entry point usable without a manually activated venv."""
    environment = ROOT / ".venv"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    with project_lock():
        if not python.exists():
            # Match `python -m venv`: POSIX environments use symlinks. Copying
            # over an existing versioned symlink can overwrite the base Python
            # or raise SameFileError when only the unversioned aliases are gone.
            with stage("Creating or repairing the Python environment"):
                venv.EnvBuilder(with_pip=True, symlinks=os.name != "nt").create(environment)
        if Path(sys.prefix).resolve() == environment.resolve():
            requirements = ROOT / "requirements.txt"
            digest = hashlib.sha256(requirements.read_bytes()).hexdigest()
            stamp = environment / ".requirements.sha256"
            if not stamp.exists() or stamp.read_text().strip() != digest:
                with stage("Installing Python packages"):
                    subprocess.run([str(python), "-m", "pip", "install", "-r", str(requirements)], check=True)
                    stamp.write_text(digest)
            else:
                log("Python packages are up to date; using the existing environment.")
    if Path(sys.prefix).resolve() != environment.resolve():
        os.execv(str(python), [str(python), str(ROOT / "run.py"), *(sys.argv[1:] if arguments is None else arguments)])


@contextmanager
def project_lock():
    """An OS lock releases automatically after a crash; no stale PID files."""
    global _project_lock_held
    LOCAL.mkdir(exist_ok=True)
    with (LOCAL / "app.lock").open("a+b") as handle:
        handle.seek(0)
        handle.write(b"0")
        handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RuntimeError("This checkout already has a running launcher.") from error
        _project_lock_held = True
        try:
            yield
        finally:
            _project_lock_held = False
            if os.name == "nt":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def require_free_port(port):
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError as error:
            raise RuntimeError(f"Port {port} is occupied. Stop its service or choose another port.") from error


class Runtime:
    """Own only the processes/containers created by this invocation."""

    def __init__(self, args):
        self.args = args
        self.processes = []
        self.containers = []
        self.services = []
        self.session = uuid4().hex[:10]
        self.prefix = f"pm3-{PROJECT_ID}-{self.session}"
        self.container_number = 0
        self.image = "pm3-routing:26.10.0-" + hashlib.sha256(
            (ROOT / "Dockerfile.routing").read_bytes()
        ).hexdigest()[:8]
        self.environment = os.environ.copy()
        # Bound PBF compression/decompression and queued buffers, even when
        # many source files are merged. Osmium requires queue sizes >= 2.
        self.environment.update(OSMIUM_LIMITS)
        self.binaries = {}

    def start(self, command, capture=False):
        options = {"start_new_session": True} if os.name != "nt" else {
            "creationflags": subprocess.CREATE_NEW_PROCESS_GROUP
        }
        process = subprocess.Popen(
            list(map(str, command)), cwd=ROOT, env=self.environment,
            stdout=subprocess.PIPE if capture else None,
            text=True, **options,
        )
        self.processes.append(process)
        return process

    def failure_hint(self, returncode, oom_killed=False):
        if not oom_killed and returncode not in (137, -9):
            return ""
        reason = ("Docker reports that the process ran out of memory (RAM, not disk space)." if oom_killed else
                  "The process was killed. Memory pressure is a common cause, but this exit code alone does not confirm it.")
        memory = ("Increase Docker's RAM and, if available, swap allocation. In Docker Desktop, use "
                  "Settings > Resources > Advanced (Windows WSL 2 uses its own resource settings). "
                  "The disk image limit controls storage and does not add RAM."
                  if self.args.backend == "docker" else "Make more memory available (RAM/swap).")
        return (f" {reason} Cached downloads are kept. {memory} A smaller --bbox reduces the graph size. "
                "--osrm-threads 1 reduces some worker overhead, but the graph itself still needs memory.")

    def container_oom_killed(self, name):
        try:
            result = subprocess.run(
                ["docker", "inspect", "--format", "{{.State.OOMKilled}}", name],
                capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return result.returncode == 0 and result.stdout.strip() == "true"

    def run(self, command, capture=False, container=None):
        process = self.start(command, capture=capture)
        try:
            output, _ = process.communicate()
        except BaseException as error:
            # Stop the client before removing its container, so it cannot issue
            # a late create request after cleanup has checked for absence.
            # Native writers also stop before downloader file finalizers run.
            with defer_interrupts():
                if not self.stop_process(process):
                    raise CleanupIncompleteError(
                        f"Could not stop the interrupted process; working files were kept. {error}"
                    ) from error
            raise
        if process in self.processes:
            self.processes.remove(process)
        if process.returncode:
            oom_killed = self.container_oom_killed(container) if container else False
            raise RuntimeError(
                f"Command failed ({process.returncode}): {' '.join(map(str, command))}."
                + self.failure_hint(process.returncode, oom_killed)
            )
        return output or ""

    def check(self):
        for label, process in self.services:
            if process.poll() is not None:
                raise RuntimeError(f"{label} exited unexpectedly ({process.returncode}); see its output above."
                                   + self.failure_hint(process.returncode))

    def docker(self, arguments, *, service=None, capture=False):
        name = f"{self.prefix}-{self.container_number}"
        self.container_number += 1
        self.containers.append(name)
        # Keep one-shot containers until their exit status has been inspected.
        # --rm would discard OOMKilled before the launcher can explain a failure.
        command = [
            "docker", "run", *(["--rm"] if service else []), "--name", name,
            "--label", f"{PROJECT_LABEL}={PROJECT_ID}",
            "--label", f"{ROOT_LABEL}={ROOT}",
            "--label", f"{SESSION_LABEL}={self.session}", *arguments,
        ]
        if service:
            process = self.start(command)
            self.services.append((service, process))
            return process
        try:
            return self.run(command, capture=capture, container=name)
        finally:
            error = sys.exception()
            with defer_interrupts():
                if not self.remove_container(name):
                    detail = f" Original error: {error}" if error else ""
                    raise CleanupIncompleteError(
                        f"Could not confirm container {name} stopped; working files were kept."
                        " Cleanup will be retried before exit and on the next launch." + detail
                    ) from error

    def docker_control(self, arguments, timeout=10):
        """Bound control requests; a disconnected daemon is not proof of removal."""
        try:
            return subprocess.run(["docker", *arguments], capture_output=True, text=True,
                                  timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def remove_container(self, name, graceful=False):
        if graceful:
            self.docker_control(["stop", "--time", "5", name])
        result = self.docker_control(["rm", "-f", name])
        removed = result is not None and result.returncode == 0
        if not removed:
            # An --rm service may already be gone. Only a successful inventory
            # can establish that; inspect also fails when Docker is unreachable.
            result = self.docker_control(["ps", "-a", "--filter", f"name=^/{name}$", "--format", "{{.Names}}"])
            removed = result is not None and result.returncode == 0 and not result.stdout.strip()
        if removed:
            if name in self.containers:
                self.containers.remove(name)
            return True
        log(f"Warning: could not confirm removal of {name}; it remains queued for cleanup.")
        return False

    def owns_container(self, container):
        """Require project labels, or exact legacy names plus project mounts."""
        name = container.get("Name", "").lstrip("/")
        match = re.fullmatch(rf"pm3-{PROJECT_ID}-([0-9a-f]{{10}}|[0-9]+)-[0-9]+", name)
        if not match:
            return False
        labels = container.get("Config", {}).get("Labels") or {}
        if any(key in labels for key in (PROJECT_LABEL, ROOT_LABEL, SESSION_LABEL)):
            return (labels.get(PROJECT_LABEL) == PROJECT_ID
                    and labels.get(ROOT_LABEL) == str(ROOT)
                    and labels.get(SESSION_LABEL) == match[1])
        for mount in container.get("Mounts", []):
            if (mount.get("Type") == "volume" and mount.get("Name") == f"pm3-{PROJECT_ID}-mongo"
                    and mount.get("Destination") == "/data/db"):
                return True
            if mount.get("Type") == "bind":
                source = Path(mount.get("Source", "")).resolve()
                if ((mount.get("Destination") == "/profiles" and source == ROOT / "profiles")
                        or (mount.get("Destination") == "/data" and source == self.args.data_dir)):
                    return True
        return False

    def recover_containers(self):
        if not _project_lock_held:
            raise RuntimeError("Container recovery requires the project lock.")
        result = self.docker_control(["ps", "-a", "--filter", f"name=^/pm3-{PROJECT_ID}-", "--format", "{{.ID}}"])
        if result is None or result.returncode:
            raise RuntimeError("Could not check for this project's previous containers. Check Docker and retry.")
        for container_id in result.stdout.split():
            inspected = self.docker_control(["inspect", container_id])
            if inspected is None or inspected.returncode:
                raise RuntimeError("Could not verify a previous container's ownership. Check Docker and retry.")
            try:
                container, = json.loads(inspected.stdout)
            except (ValueError, TypeError) as error:
                raise RuntimeError("Docker returned invalid container details.") from error
            if self.owns_container(container):
                self.containers.append(container["Name"].lstrip("/"))
        if self.containers:
            log(f"Recovering {len(self.containers)} container(s) from this project's previous run...")
            with defer_interrupts():
                recovered = [self.remove_container(name, graceful=True) for name in self.containers.copy()]
            if not all(recovered):
                raise CleanupIncompleteError("Previous project containers could not be stopped. Check Docker before retrying.")

    def preflight(self):
        if self.args.backend == "docker":
            if not shutil.which("docker"):
                raise RuntimeError("Install Docker Desktop (or Docker Engine on Linux), then start it.")
            with stage("Checking Docker"):
                info = self.run(["docker", "info", "--format", "{{.ServerVersion}}|{{.MemTotal}}"], capture=True)
            try:
                version, memory = info.strip().split("|")
                log(f"Docker {version}: {int(memory) / 1024 ** 3:.1f} GiB RAM allocated (not disk space; excludes swap); OSRM will use {self.args.osrm_threads} threads.")
            except (ValueError, TypeError):
                log(f"Docker is available; OSRM will use {self.args.osrm_threads} threads.")
            self.recover_containers()
            with stage("Preparing the routing tools image (reusing cached layers)"):
                self.run(["docker", "build", "-t", self.image, "-f", "Dockerfile.routing", "."])
            if not self.args.prepare_only and not os.environ.get("MONGODB_URI"):
                if not self.run(["docker", "image", "ls", "--quiet", "mongo:8.0"], capture=True).strip():
                    with stage("Downloading the MongoDB image"):
                        self.run(["docker", "pull", "mongo:8.0"])
            return
        log("Checking native routing tools...")
        required = ["osmium", "osrm-extract", "osrm-partition", "osrm-customize", "osrm-routed"]
        if not self.args.prepare_only and not os.environ.get("MONGODB_URI"):
            required.append("mongod")
        for binary in required:
            found = shutil.which(binary)
            if not found and binary == "mongod":
                candidate = ROOT / ".tools" / "mongodb" / "bin" / ("mongod.exe" if os.name == "nt" else "mongod")
                found = str(candidate) if candidate.is_file() else None
            if not found:
                raise RuntimeError(f"Native backend requires {binary} on PATH. See README.md.")
            self.binaries[binary] = found
        version = self.run([self.binaries["osrm-extract"], "--version"], capture=True)
        if "26.10.0" not in version:
            raise RuntimeError("Native OSRM must be version 26.10.0, matching the routing profile/cache.")
        profile_dir = self.args.osrm_profile_dir or os.environ.get("OSRM_PROFILE_DIR")
        if not profile_dir or not (Path(profile_dir) / "car.lua").is_file():
            raise RuntimeError("Use --osrm-profile-dir pointing to OSRM 26.10.0's profiles directory (car.lua and lib/).")
        self.environment["OSRM_PROFILE_DIR"] = str(Path(profile_dir).resolve())
        log(f"Native routing tools are ready; OSRM will use {self.args.osrm_threads} threads.")

    def container_path(self, value):
        if not isinstance(value, Path):
            return str(value)
        value = value.resolve()
        for host, container in [(self.args.data_dir, "/data"), (ROOT / "profiles", "/profiles")]:
            if value.is_relative_to(host):
                return container + "/" + value.relative_to(host).as_posix()
        raise ValueError(f"Tool path is outside the mounted directories: {value}")

    def tool(self, name, *arguments, capture=False):
        if name == "osrm-extract":
            log("OSRM memory use can rise after parsing, while it builds the graph and turn connections.")
            if self.args.backend == "docker":
                log("Routing tool timestamps below use UTC; the first graph build can take tens of minutes.")
        if name in {"osrm-extract", "osrm-partition", "osrm-customize"}:
            arguments = ("-t", self.args.osrm_threads, *arguments)
        if self.args.backend == "native":
            return self.run([self.binaries[name], *arguments], capture=capture)
        limits = ["--cpus", "2" if name == "osmium" else str(self.args.osrm_threads)]
        if name == "osmium":
            for key, value in OSMIUM_LIMITS.items():
                limits.extend(["-e", f"{key}={value}"])
        return self.docker([
            *limits,
            "-v", f"{self.args.data_dir}:/data", "-v", f"{ROOT / 'profiles'}:/profiles:ro",
            self.image, name, *map(self.container_path, arguments),
        ], capture=capture)

    def start_mongo(self):
        if os.environ.get("MONGODB_URI"):
            log("Using MongoDB from MONGODB_URI; the launcher will leave it running.")
        else:
            require_free_port(self.args.mongo_port)
            os.environ["MONGODB_URI"] = f"mongodb://127.0.0.1:{self.args.mongo_port}"
            if self.args.backend == "docker":
                self.docker([
                    "-p", f"127.0.0.1:{self.args.mongo_port}:27017",
                    "-v", f"pm3-{PROJECT_ID}-mongo:/data/db", "mongo:8.0", "--quiet",
                ], service="MongoDB")
            else:
                database = LOCAL / "mongodb-app"
                database.mkdir(exist_ok=True)
                process = self.start([
                    self.binaries["mongod"], "--dbpath", database, "--bind_ip", "127.0.0.1",
                    "--port", self.args.mongo_port, "--logpath", LOCAL / "mongodb-app.log",
                ])
                self.services.append(("MongoDB", process))
        from src.database import get_collection
        from pymongo.errors import PyMongoError
        deadline = time.monotonic() + 60
        while True:
            self.check()
            try:
                get_collection().database.client.admin.command("ping")
                return get_collection()
            except PyMongoError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("MongoDB did not become ready within 60 seconds.") from None
                time.sleep(0.5)

    def start_osrm(self, graph):
        require_free_port(self.args.osrm_port)
        if self.args.backend == "docker":
            self.docker([
                "-p", f"127.0.0.1:{self.args.osrm_port}:5000", "-v", f"{self.args.data_dir}:/data:ro",
                self.image, "osrm-routed", "--algorithm", "mld", "-t", str(self.args.osrm_threads), self.container_path(graph),
            ], service="OSRM")
        else:
            process = self.start([
                self.binaries["osrm-routed"], "--algorithm", "mld", "--ip", "127.0.0.1",
                "--port", self.args.osrm_port, "-t", self.args.osrm_threads, graph,
            ])
            self.services.append(("OSRM", process))
        deadline = time.monotonic() + 60
        while True:
            self.check()
            try:
                with socket.create_connection(("127.0.0.1", self.args.osrm_port), timeout=0.5):
                    return
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("OSRM did not become ready within 60 seconds.") from None
                time.sleep(0.25)

    def stop_process(self, process):
        if process.poll() is None:
            try:
                if os.name == "nt":
                    process.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=10)
            except (ProcessLookupError, subprocess.TimeoutExpired, OSError):
                if process.poll() is None:
                    try:
                        if os.name == "nt":
                            process.kill()
                        else:
                            os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=5)
                    except (ProcessLookupError, subprocess.TimeoutExpired, OSError):
                        pass
        if process.poll() is None:
            log(f"Warning: process {process.pid} has not stopped; cleanup is incomplete.")
            return False
        if process in self.processes:
            self.processes.remove(process)
        return True

    def close(self):
        with defer_interrupts():
            # Stop clients first: an in-flight `docker run` must not create a
            # container after its name has been checked and declared absent.
            processes = [self.stop_process(process) for process in reversed(self.processes.copy())]
            # Stop only outstanding containers; completed one-shot tools are
            # removed immediately and never accumulate in this registry.
            containers = [self.remove_container(name, graceful=True) for name in reversed(self.containers.copy())]
        return all(containers) and all(processes)


def serve(args, runtime):
    log("Starting the web app...")
    from src.app import create_app
    from werkzeug.serving import make_server
    application = create_app({
        "ROUTING_BBOX": args.bbox, "ROUTING_PADDING": args.padding,
        "ROUTING_MANIFEST": args.data_dir / "routing" / "manifest.json",
        "OSRM_URL": f"http://127.0.0.1:{args.osrm_port}",
    })
    server = make_server("127.0.0.1", args.port, application, threaded=True)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    print(f"\nApp ready: http://127.0.0.1:{args.port} — Ctrl+C stops this session.\n", flush=True)
    try:
        while worker.is_alive():
            runtime.check()
            time.sleep(0.5)
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=["docker", "native"], default="docker")
    parser.add_argument("--bbox", nargs=4, type=float, default=[45.3, 5.5, 48.3, 11.0],
                        metavar=("SOUTH", "WEST", "NORTH", "EAST"))
    parser.add_argument("--padding", type=float, default=0.1, help="Outer padding on each side as a fraction of inner size")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--course-file", type=Path, help="Optional supplied OSM JSON to import before generated amenities")
    parser.add_argument("--source-pbf", type=Path, help="Use an existing complete regional PBF instead of Geofabrik downloads")
    parser.add_argument("--snapshot-date", help="Geofabrik snapshot date, YYYY-MM-DD; default: a recent common date")
    parser.add_argument("--refresh", action="store_true", help="Check for a fresh OSM snapshot and rebuild")
    parser.add_argument("--verify-data", action="store_true", help="Recheck cached source data instead of trusting saved file metadata")
    parser.add_argument("--reimport", action="store_true", help="Force importing JSON even when unchanged")
    parser.add_argument("--prepare-only", action="store_true", help="Prepare data without starting MongoDB or the app")
    parser.add_argument("--osrm-profile-dir", type=Path, help="Native OSRM's matching profiles folder")
    parser.add_argument("--osrm-threads", type=int, default=2,
                        help="OSRM worker threads for preparation and serving (default: 2; use 1 to reduce memory pressure)")
    parser.add_argument("--port", type=int, default=5001)
    parser.add_argument("--osrm-port", type=int, default=5002)
    parser.add_argument("--mongo-port", type=int, default=27018)
    args = parser.parse_args(argv)
    args.data_dir = args.data_dir.expanduser().resolve()
    if args.osrm_threads < 1:
        parser.error("--osrm-threads must be a positive integer.")
    for port in [args.port, args.osrm_port, args.mongo_port]:
        if not 1 <= port <= 65535:
            parser.error("Ports must be between 1 and 65535.")
    if len({args.port, args.osrm_port, args.mongo_port}) != 3:
        parser.error("Flask, OSRM and MongoDB must use different ports.")
    return args


def main(argv=None):
    args = parse_args(argv)
    if sys.version_info < (3, 12):
        print("Python 3.12 or later is required.", file=sys.stderr)
        return 1
    runtime = None
    try:
        bootstrap(argv)
        from src.download_osm import prepare_data, outer_bbox
        from src.import_osm import import_snapshot
        from pymongo.errors import PyMongoError
        outer_bbox(args.bbox, args.padding)  # Fail before starting services.
        args.data_dir.mkdir(parents=True, exist_ok=True)
        with project_lock():
            runtime = Runtime(args)
            try:
                runtime.preflight()  # Recover owned containers before checking their ports.
                if not args.prepare_only:
                    require_free_port(args.port)
                    require_free_port(args.osrm_port)
                    if not os.environ.get("MONGODB_URI"):
                        require_free_port(args.mongo_port)
                with stage("Preparing road and amenity data"):
                    manifest, graph, amenities = prepare_data(
                        args.data_dir, runtime.tool, bbox=args.bbox, padding=args.padding,
                        refresh=args.refresh, snapshot_date=args.snapshot_date, source_pbf=args.source_pbf,
                        verify_data=args.verify_data,
                    )
                from src.street_graph import prepare_heatmap
                with stage("Preparing the street analysis index"):
                    prepare_heatmap(graph.parent, amenities)
                if args.prepare_only:
                    print(f"Prepared data: {graph.parent}", flush=True)
                    return 0
                try:
                    with stage("Connecting to MongoDB"):
                        collection = runtime.start_mongo()
                    course = args.course_file or args.data_dir / "osm-output.json"
                    changed = False
                    if args.course_file or course.exists():
                        with stage("Checking the course snapshot"):
                            count, changed = import_snapshot(course, collection, force=args.reimport)
                        log(f"Course snapshot: {count:,} nodes ({'imported' if changed else 'cached'}).")
                    with stage("Checking regional amenities in MongoDB"):
                        count, imported = import_snapshot(amenities, collection, force=args.reimport or changed)
                    log(f"Regional amenities: {count:,} nodes ({'imported' if imported else 'cached'}).")
                    collection.database["datasets"].replace_one(
                        {"_id": "routing"}, {"_id": "routing", **manifest["dataset"]}, upsert=True,
                    )
                except PyMongoError as error:
                    raise RuntimeError(f"MongoDB import failed: {error}") from error
                with stage("Starting the routing service"):
                    runtime.start_osrm(graph)
                serve(args, runtime)
            finally:
                with stage("Stopping this session's services"):
                    if not runtime.close():
                        raise CleanupIncompleteError(
                            "Cleanup is incomplete; some project services may still be running."
                            " Working files were kept. Check Docker, then launch again to retry cleanup."
                        )
        return 0
    except KeyboardInterrupt:
        print("Stopped. Downloaded data and MongoDB storage are preserved.", flush=True)
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Startup failed: {error}", file=sys.stderr)
        return 1


def interrupted(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupted)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, interrupted)
    sys.exit(main())
