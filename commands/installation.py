import shutil
import tempfile
from getpass import getpass
from pathlib import Path
from shlex import quote

import yaml
from invoke.collection import Collection
from invoke.context import Context
from invoke.exceptions import Exit
from invoke.tasks import task


HOSTS_FILE = Path("/etc/hosts")
HOSTS_IP = "127.0.0.1"
HOSTS_MARKER = "# Datagrowth docker compose services"
COMPOSE_FILE = Path("docker-compose.yml")
COMPOSE_SOURCE = Path("tests", "services", "docker-compose.yml")


def _docker_compose_service_names(compose_path: Path) -> list[str]:
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8")) or {}
    return list(compose.get("services", {}).keys())


def _hosts_hostnames(hosts_path: Path) -> set[str]:
    hostnames: set[str] = set()
    for line in hosts_path.read_text(encoding="utf-8").splitlines():
        entry = line.split("#", 1)[0].split()
        hostnames.update(entry[1:])
    return hostnames


def _copy_docker_compose() -> None:
    if COMPOSE_FILE.exists():
        print(f"[compose] Keeping existing {COMPOSE_FILE}")
        return
    shutil.copyfile(COMPOSE_SOURCE, COMPOSE_FILE)
    print(f"[compose] Copied {COMPOSE_SOURCE} to {COMPOSE_FILE}")


@task
def services(ctx: Context) -> None:
    """
    Set up docker compose services for development outside the sandbox.

    Copies tests/services/docker-compose.yml to the repository root, unless a docker-compose.yml exists already.
    Then appends any missing service names from docker-compose.yml to /etc/hosts,
    so host-side processes can reach published container ports on localhost.
    """
    _copy_docker_compose()
    hostnames = _docker_compose_service_names(COMPOSE_FILE)

    if not HOSTS_FILE.exists():
        raise Exit(f"Missing hosts file: {HOSTS_FILE}")

    existing = _hosts_hostnames(HOSTS_FILE)
    missing_hostnames = [name for name in hostnames if name not in existing]
    if not missing_hostnames:
        print("[hosts] All docker compose services already present in /etc/hosts")
        return

    for name in missing_hostnames:
        print(f"[hosts] Adding {HOSTS_IP} {name}")

    lines: list[str] = []
    hosts_text = HOSTS_FILE.read_text(encoding="utf-8")
    if HOSTS_MARKER not in hosts_text:
        lines.append("")
        lines.append(HOSTS_MARKER)

    lines.extend(f"{HOSTS_IP}\t{hostname}" for hostname in missing_hostnames)
    block = "\n".join(lines) + "\n"

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as tmp:
        tmp.write(block)
        tmp_path = Path(tmp.name)

    try:
        append_cmd = f"cat {quote(str(tmp_path))} >> {quote(str(HOSTS_FILE))}"
        ctx.sudo(
            f"sh -c {quote(append_cmd)}",
            password=getpass("[sudo] Password: "),
            hide=True,
        )
    finally:
        tmp_path.unlink(missing_ok=True)

    print(f"[install] Updated {HOSTS_FILE}")


installation_collection = Collection("install", services)
