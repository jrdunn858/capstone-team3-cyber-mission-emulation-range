import json
import subprocess
import threading
from pathlib import Path
from types import MappingProxyType

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from ocmer.config import settings
from ocmer.db.setup import prepare_database, with_timeout
from ocmer.services import range_lifecycle, step_execution, target_types
from ocmer.services.range_lifecycle import DockerComposeRangeLifecycle
from ocmer.services.step_execution import StepRun

MAINTENANCE_URL = make_conninfo(with_timeout(settings.database_url), dbname='postgres')
EXAMPLE_PATH = Path(__file__).resolve().parents[2] / 'data' / 'scenario.example.json'
# Tests only ever create and drop databases whose names start with this, so they
# can't touch the real "ocmer" database.
TEST_DATABASE_PREFIX = 'ocmer_test'


def drop_database(name):
    if not name.startswith(TEST_DATABASE_PREFIX):
        raise ValueError(f'Tests may only drop {TEST_DATABASE_PREFIX}* databases, not {name!r}')
    with psycopg.connect(MAINTENANCE_URL, autocommit=True) as conn:
        conn.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))


@pytest.fixture(scope='session')
def postgres_available():
    """Skip the database tests when PostgreSQL isn't running, instead of failing them."""
    try:
        psycopg.connect(MAINTENANCE_URL).close()
    except psycopg.Error as exc:
        pytest.skip(f'PostgreSQL is not reachable: {exc}')


@pytest.fixture(autouse=True)
def no_database_on_app_startup(monkeypatch):
    """Starting the app in a test doesn't create or migrate the real database.

    Tests that check the startup step turn it back on themselves.
    """
    monkeypatch.setattr(settings, 'migrate_on_startup', False)


@pytest.fixture(autouse=True)
def no_trial_cleanup_on_app_startup(monkeypatch):
    """Starting the app in a test doesn't look for trial ranges left behind (3.7), which asks the real Docker.

    Tests that check that step call it themselves, with Docker faked.
    """
    from ocmer.api import app as app_module

    monkeypatch.setattr(app_module, '_start_removing_trials_left_behind', lambda: None)


@pytest.fixture
def empty_database_url(postgres_available, request):
    """The URL of a database that doesn't exist yet. It's dropped again after the test."""
    name = f'{TEST_DATABASE_PREFIX}_{request.node.name[:30].lower()}'
    drop_database(name)
    yield make_conninfo(settings.database_url, dbname=name)
    drop_database(name)


@pytest.fixture(scope='session')
def database_url(postgres_available):
    """A fresh ocmer_test database built by the migrations, shared by the whole test run."""
    drop_database(TEST_DATABASE_PREFIX)
    url = make_conninfo(settings.database_url, dbname=TEST_DATABASE_PREFIX)
    prepare_database(url)
    yield url
    drop_database(TEST_DATABASE_PREFIX)


@pytest.fixture
def conn(database_url):
    """A connection where everything is rolled back after the test, so tests don't affect each other."""
    # The first query opens a transaction. After that, any conn.transaction() in the
    # code becomes a savepoint inside it, so this rollback undoes everything the test wrote.
    with psycopg.connect(database_url) as connection:
        connection.execute('SELECT 1')
        yield connection
        connection.rollback()


def rejects(conn, sql, params=(), error=psycopg.errors.IntegrityError):
    """Assert the statement fails, then undo just that statement so the test can keep going."""
    with pytest.raises(error):
        with conn.transaction():
            conn.execute(sql, params)


@pytest.fixture
def example_data():
    return json.loads(EXAMPLE_PATH.read_text(encoding='utf-8'))


@pytest.fixture
def api_client(conn):
    """A test client for the API that uses this test's own database connection.

    The connection's transaction is rolled back after the test, so the request sees the runs a test
    creates and none of them are saved. The client isn't entered as a context manager, so the
    app's startup step doesn't run.
    """
    from fastapi.testclient import TestClient

    from ocmer.api.app import app
    from ocmer.api.deps import get_conn

    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.pop(get_conn, None)


DAEMON_DOWN = "Cannot connect to the Docker daemon"

# What docker stats reports for a target that only runs sleep, as measured on real Docker.
IDLE_USAGE = ("0.00%", "412KiB / 15.18GiB")

# Lines of the target image's /etc/os-release (Ubuntu 24.04), which the environment collector reads.
OS_RELEASE = 'PRETTY_NAME="Ubuntu 24.04.5 LTS"\nNAME="Ubuntu"\nVERSION_ID="24.04"\nID=ubuntu\n'


class FakeDocker:
    """Stands in for subprocess.run, answering the lifecycle's Docker commands from a small state.

    With it the real DockerComposeRangeLifecycle runs in a test without Docker, through the docker
    and lifecycle fixtures below. Sean's resource monitor asks it too (docker stats), and so does his
    environment collector (docker exec, 4.7.2).

    Commands are named like "ps", "network ls" or "compose up". Those in hang time out and those in
    fail exit with an error. A function in after[command] runs as that command is called, to change
    what the following commands do. usage[container] is what docker stats reports for a running
    container, as (CPU, memory) in Docker's wording; IDLE_USAGE by default. exec answers a running
    container, with OS_RELEASE for a read of /etc/os-release, and fails as Docker does otherwise.

    compose up creates one target, whatever the replicas, and the tool container too when the
    compose environment turns its profile on (2.6.2). tools[container] is the image a tool container
    was created from. missing_images are the images docker image inspect can't find, besides the
    target image while image is False. docker pull takes an image off it, and so does docker build
    (1.8.1), which also lists the image it built in built. Each call's command line and compose
    environment are in commands.

    It runs scenario steps too (run_step, 2.6.3), as step_execution.run_step would with docker exec:
    steps[command] is how a step's command ends, a StepRun or a function of (container, step) that
    returns one; exit code 0 with no output by default. A step in a container that isn't running
    can't run, as with Docker. steps_run lists (container, command) for every step, in order, and
    step_targets the key of the target type each was run for (1.8.1), None for the tool container.

    It can be called from several threads at once, as by the pipeline and its monitor.
    """

    def __init__(self):
        self.containers = {}
        self.steps = {}
        self.steps_run = []
        self.step_targets = []
        self.tools = {}
        self.networks = set()
        self.image = True
        self.missing_images = set()
        self.built = []
        self.hang = set()
        self.fail = set()
        self.after = {}
        self.usage = {}
        self.calls = []
        self.commands = []
        self._env = {}
        self._lock = threading.Lock()

    def __call__(self, cmd, **kwargs):
        command = self._name(cmd)
        with self._lock:
            self.calls.append((command, kwargs.get("timeout")))
            self.commands.append((list(cmd), kwargs.get("env")))
        # Outside the lock, so a function here can wait for another thread that calls Docker.
        if command in self.after:
            self.after[command]()
        with self._lock:
            if command in self.hang:
                raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))
            if command in self.fail:
                result = subprocess.CompletedProcess(cmd, 1, "", DAEMON_DOWN)
            else:
                # Under the lock, so _answer reads this call's environment (compose up needs it).
                self._env = kwargs.get("env") or {}
                result = subprocess.CompletedProcess(cmd, *self._answer(command, cmd))
        if kwargs.get("check"):  # as subprocess.run does; the monitor asks for this, the lifecycle doesn't
            result.check_returncode()
        return result

    @staticmethod
    def _name(cmd):
        if cmd[1] == "compose":
            return f"compose {next(arg for arg in cmd[2:] if arg in ('build', 'up'))}"
        return " ".join(cmd[1:3]) if cmd[1] in ("network", "image") else cmd[1]

    @staticmethod
    def _service(name):
        return "tool" if "-tool-" in name else "linux-target"

    def _answer(self, command, cmd):
        """The return code, stdout and stderr."""
        if command == "exec":
            container = cmd[2]
            if self.containers.get(container) != "running":
                return 1, "", f"Error response from daemon: container {container} is not running"
            return 0, OS_RELEASE if "/etc/os-release" in cmd else "", ""
        if command == "ps":
            output = cmd[cmd.index("--format") + 1]
            if "com.docker.compose.service" in output:
                return 0, "".join(f"{name}\t{self._service(name)}\n" for name in self.containers), ""
            if "Label" in output:
                projects = (name.rsplit(f"-{self._service(name)}-", 1)[0] for name in self.containers)
                return 0, "".join(f"{project}\n" for project in projects), ""
            if "State" in output:
                return 0, "".join(f"{name}\t{state}\n" for name, state in self.containers.items()), ""
            if output == "{{.Image}}":  # the tool container's, asked for with a service filter
                return 0, "".join(f"{image}\n" for name, image in self.tools.items() if name in self.containers), ""
            return 0, "".join(f"{name}\n" for name in self.containers), ""
        if command == "network ls":
            wanted = cmd[cmd.index("--filter") + 1].removeprefix("name=")
            return 0, "".join(f"{name}\n" for name in self.networks if wanted in name), ""
        if command == "stats":
            names = cmd[cmd.index("--format") + 2:]
            missing = [name for name in names if self.containers.get(name) != "running"]
            if missing:
                return 1, "", f"Error response from daemon: No such container: {missing[0]}"
            rows = (
                {"Name": name, "CPUPerc": cpu, "MemUsage": memory}
                for name in names
                for cpu, memory in [self.usage.get(name, IDLE_USAGE)]
            )
            return 0, "".join(f"{json.dumps(row)}\n" for row in rows), ""
        if command == "network rm":
            self.networks.discard(cmd[3])
        elif command == "rm":
            for name in cmd[3:]:
                self.containers.pop(name, None)
        elif command in ("start", "stop"):
            for name in cmd[2:]:
                self.containers[name] = "running" if command == "start" else "exited"
        elif command == "compose up":
            project = cmd[cmd.index("-p") + 1]
            self.containers[f"{project}-linux-target-1"] = "created"
            if "tool" in self._env.get("COMPOSE_PROFILES", "").split(","):
                self.containers[f"{project}-tool-1"] = "created"
                self.tools[f"{project}-tool-1"] = self._env["TOOL_IMAGE"]
            self.networks.add(f"{project}-network")
        elif command == "build":
            image = cmd[cmd.index("-t") + 1]
            self.built.append(image)
            if image == settings.target_image:
                self.image = True
            self.missing_images.discard(image)
        elif command == "pull":
            self.missing_images.discard(cmd[2])
        elif command == "image inspect":
            image = cmd[3]
            if (image == settings.target_image and not self.image) or image in self.missing_images:
                return 1, "", "No such image"
        return 0, "", ""

    def limits(self, command):
        """The time limits the command was called with."""
        return {timeout for name, timeout in self.calls if name == command}

    def run_step(self, container, step, target=None):
        """Stands in for step_execution.run_step: runs a step's command in a container of this Docker.

        Like the real one, a target type that can't run a command gives the step a problem (1.8.1).
        """
        with self._lock:
            self.steps_run.append((container, step.command))
            self.step_targets.append(None if target is None else target.key)
            running = self.containers.get(container) == "running"
        try:
            target_types.command_argv(target, step.command, step.time_limit_seconds)
        except target_types.TargetTypeError as error:
            return StepRun(problem=str(error))
        if not running:
            return StepRun(problem=f"Error response from daemon: container {container} is not running")
        answer = self.steps.get(step.command, StepRun(exit_code=0, seconds=0.1))
        return answer(container, step) if callable(answer) else answer


@pytest.fixture(autouse=True)
def no_real_steps(monkeypatch):
    """A test never runs a scenario step with the real Docker: the docker fixture's fake runs them."""

    def refuse(container, step, target=None):
        raise AssertionError(f"a test ran the step {step.command!r} with the real Docker; use the docker fixture")

    monkeypatch.setattr(step_execution, "run_step", refuse)


@pytest.fixture
def target_type_catalog(monkeypatch):
    """Lets a test add or replace target types (1.8.1): call it with a TargetType, which is in the
    catalog until the test ends. Returns the catalog as it is then."""
    types = dict(target_types.TARGET_TYPES)

    def put(target):
        types[target.key] = target
        monkeypatch.setattr(target_types, "TARGET_TYPES", MappingProxyType(dict(types)))
        return target_types.TARGET_TYPES

    return put


@pytest.fixture
def docker(tmp_path, monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(range_lifecycle.subprocess, "run", fake)
    monkeypatch.setattr(range_lifecycle, "_ROLLBACK_RETRY_SECONDS", 0)
    monkeypatch.setattr(step_execution, "run_step", fake.run_step)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return fake


@pytest.fixture
def lifecycle(docker):
    return DockerComposeRangeLifecycle()
