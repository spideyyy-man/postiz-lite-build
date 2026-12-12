"""Temporal + PostgreSQL disposable integration benchmark. No external ports or accounts."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import uuid

POSTGRES = "docker.io/library/postgres:17-alpine@sha256:cc4e2396139bef278ab10859a6c70354cdf388d845381a01ca0aadce12f104c0"
TEMPORAL = "docker.io/temporalio/auto-setup:1.28.1@sha256:607d68caa111338d754771efb876c92dfcdae06d056e4530bb31cd0f37406e6a"
TOKEN = uuid.uuid4().hex[:12]
NET = "lite-v4-temporal-" + TOKEN
PG = NET + "-pg"
TS = NET + "-server"
LABEL = "com.contentos.lite.v4-temporal=" + TOKEN
PG_LIMIT = 512
TS_LIMIT = 1024
ADDRESS = "temporal:7233"
SYNTHETIC_SECRETS = []

def redact(text):
    for secret in SYNTHETIC_SECRETS:
        text = text.replace(secret, "[REDACTED]")
    return text

def docker(*args, env=None, input=None, timeout=30, check=True):
    p = subprocess.run(["docker", *args], capture_output=True, text=True,
                       env=env, input=input, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError(f"Docker {args[0]} failed: exit {p.returncode}")
    return p

def canonical(ref):
    repo, digest = ref.rsplit("@", 1)
    if ":" in repo.rsplit("/", 1)[-1]:
        repo = repo[:repo.rfind(":")]
    first = repo.split("/", 1)[0]
    if "/" not in repo or ("." not in first and ":" not in first and first != "localhost"):
        repo = "docker.io/" + repo
    if repo.startswith("index.docker.io/"):
        repo = "docker.io/" + repo[len("index.docker.io/"):]
    if repo.startswith("docker.io/") and repo.count("/") == 1:
        repo = "docker.io/library/" + repo[len("docker.io/"):]
    return repo, digest

def pull(ref):
    docker("pull", "--platform", "linux/amd64", ref, timeout=300)
    image = json.loads(docker("image", "inspect", ref).stdout)[0]
    if not (image["Os"] == "linux" and image["Architecture"] == "amd64"
            and any(canonical(r) == canonical(ref) for r in image.get("RepoDigests", []))):
        raise RuntimeError("Pinned image identity mismatch")

def wait_ready(command, predicate, seconds=120):
    start = time.monotonic()
    last = "No probe result"
    while time.monotonic() - start < seconds:
        try:
            p = docker(*command, check=False, timeout=10)
            if p.returncode == 0 and predicate(p.stdout):
                return round(time.monotonic() - start, 2)
            last = f"exit={p.returncode}: " + redact((p.stderr + "\n" + p.stdout).strip())[-1200:]
        except subprocess.TimeoutExpired:
            last = "Probe exceeded 10 seconds"
        time.sleep(2)
    raise RuntimeError("Readiness timeout: " + command[2] + "; last probe: " + last)

def stats(name):
    row = json.loads(docker("stats", "--no-stream", "--format", "{{json .}}", name).stdout)
    return {"memory": row["MemUsage"], "cpu": row["CPUPerc"]}

def cli(*args, check=True, timeout=15):
    p = docker("exec", TS, "temporal", *args, "--address", ADDRESS,
               check=False, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError("Temporal CLI " + " ".join(args[:2]) + ": " + redact((p.stderr + "\n" + p.stdout).strip())[-1600:])
    return p

def report_logs():
    # Diagnostics only: no raw container logs or environment in artifacts.
    for name in (PG, TS):
        p = docker("inspect", "--format", "{{json .State}}", name, check=False)
        if p.returncode == 0:
            state = json.loads(p.stdout)
            yield {"container": name, "status": state.get("Status"), "exit": state.get("ExitCode"),
                   "oom_killed": state.get("OOMKilled")}

def main():
    result = {"environment": "GitHub-hosted Linux, synthetic fixtures", "status": "failed",
              "postgres_limit_mib": PG_LIMIT, "temporal_limit_mib": TS_LIMIT,
              "samples": [], "cleanup_verified": False, "workflow_recovery": False}
    env = os.environ.copy()
    env["POSTGRES_PASSWORD"] = secrets.token_hex(24)
    env["POSTGRES_PWD"] = secrets.token_hex(24)
    env["PGPASSWORD"] = env["POSTGRES_PASSWORD"]
    SYNTHETIC_SECRETS.extend([env["POSTGRES_PASSWORD"], env["POSTGRES_PWD"]])
    made_network = False
    stage = "pull"
    try:
        pull(POSTGRES)
        pull(TEMPORAL)
        stage = "network"
        docker("network", "create", "--internal", "--label", LABEL, NET)
        made_network = True
        stage = "postgres"
        docker("run", "-d", "--name", PG, "--label", LABEL, "--network", NET,
               "--network-alias", "postgres", "--pull=never", "--restart=no",
               "--memory", "512m", "--memory-swap", "512m", "--cpus", "0.75",
               "--shm-size", "64m", "--pids-limit", "128",
               "--tmpfs", "/var/lib/postgresql/data:rw,size=256m",
               "-e", "POSTGRES_USER=lite_admin", "-e", "POSTGRES_PASSWORD", "-e", "PGPASSWORD",
               POSTGRES, "postgres", "-c", "shared_buffers=64MB", "-c", "max_connections=100", env=env)
        result["postgres_ready_seconds"] = wait_ready(
            ["exec", PG, "psql", "-h", "127.0.0.1", "-U", "lite_admin", "-d", "postgres", "-Atqc", "SELECT 1"],
            lambda out: out.strip() == "1")
        stage = "fresh_schema"
        sql = ("CREATE ROLE lite_temporal LOGIN PASSWORD '" + env["POSTGRES_PWD"] + "';\n"
               "CREATE DATABASE lite_temporal OWNER lite_temporal;\n"
               "CREATE DATABASE lite_visibility OWNER lite_temporal;\n"
               "REVOKE CONNECT ON DATABASE lite_temporal FROM PUBLIC;\n"
               "REVOKE CONNECT ON DATABASE lite_visibility FROM PUBLIC;\n")
        docker("exec", "-i", PG, "psql", "-U", "lite_admin", "-d", "postgres",
               "-v", "ON_ERROR_STOP=1", input=sql)
        stage = "database_role_connectivity"
        role_env = env.copy()
        role_env["PGPASSWORD"] = env["POSTGRES_PWD"]
        for database in ("lite_temporal", "lite_visibility"):
            probe = docker("exec", "-e", "PGPASSWORD", PG, "psql", "-h", "postgres",
                           "-U", "lite_temporal", "-d", database, "-Atqc", "SELECT current_user",
                           env=role_env)
            if probe.stdout.strip() != "lite_temporal":
                raise RuntimeError("Unexpected database role")
        result["database_role_connectivity"] = True
        stage = "temporal"
        docker("run", "-d", "--name", TS, "--label", LABEL, "--network", NET,
               "--network-alias", "temporal", "--pull=never", "--restart=no",
               "--memory", "1024m", "--memory-swap", "1024m", "--cpus", "1.0",
               "--pids-limit", "256", "-e", "DB=postgres12", "-e", "DB_PORT=5432",
               "-e", "POSTGRES_SEEDS=postgres", "-e", "POSTGRES_USER=lite_temporal",
               "-e", "POSTGRES_PWD", "-e", "DBNAME=lite_temporal", "-e", "VISIBILITY_DBNAME=lite_visibility",
               "-e", "SKIP_DB_CREATE=true", "-e", "ENABLE_ES=false", "-e", "DEFAULT_NAMESPACE=default",
               "-e", "TEMPORAL_ADDRESS=" + ADDRESS, "-e", "TEMPORAL_CLI_ADDRESS=" + ADDRESS,
               TEMPORAL, env=env)
        result["temporal_ready_seconds"] = wait_ready(
            ["exec", TS, "temporal", "operator", "cluster", "health", "--address", ADDRESS],
            lambda out: "SERVING" in out and "NOT_SERVING" not in out, seconds=180)
        stage = "namespace"
        wait_ready(["exec", TS, "temporal", "operator", "namespace", "describe",
                    "--namespace", "default", "--address", ADDRESS], lambda out: True)
        stage = "durable_fixture"
        wid = "lite-v4-fixture-" + TOKEN
        # Namespace registration can precede frontend cache propagation.
        # A fixed workflow ID avoids creating multiple fixtures during retry.
        start_args = ("workflow", "start", "--namespace", "default", "--workflow-id", wid,
                      "--type", "LiteV4Fixture", "--task-queue", "lite-v4-fixture",
                      "--execution-timeout", "10m")
        deadline = time.monotonic() + 90
        while True:
            p = cli(*start_args, check=False)
            if p.returncode == 0:
                break
            detail = redact((p.stderr + "\n" + p.stdout).strip())
            lower = detail.lower()
            if "already" in lower and "start" in lower:
                cli("workflow", "describe", "--namespace", "default", "--workflow-id", wid)
                break
            transient = ("namespace" in lower and ("not found" in lower or "not ready" in lower))
            if not transient or time.monotonic() >= deadline:
                raise RuntimeError("Workflow start failed: " + detail[-1600:])
            time.sleep(3)
        cli("workflow", "describe", "--namespace", "default", "--workflow-id", wid)
        result["fixture_created"] = True
        stage = "sample"
        for _ in range(5):
            result["samples"].append({"postgres": stats(PG), "temporal": stats(TS)})
            time.sleep(2)
        stage = "restart_recovery"
        docker("restart", "--time", "15", TS, timeout=60)
        wait_ready(["exec", TS, "temporal", "operator", "cluster", "health", "--address", ADDRESS],
                   lambda out: "SERVING" in out and "NOT_SERVING" not in out, seconds=180)
        cli("workflow", "describe", "--namespace", "default", "--workflow-id", wid)
        result["workflow_recovery"] = True
        cli("workflow", "terminate", "--namespace", "default", "--workflow-id", wid,
            "--reason", "Disposable benchmark complete")
        result["status"] = "passed"
    except Exception as exc:
        result["failed_stage"] = stage
        result["error"] = type(exc).__name__ + ": " + redact(str(exc))
        result["container_states"] = list(report_logs())
        result["diagnostics"] = {}
        for name in (PG, TS):
            p = docker("logs", "--tail", "40", name, check=False)
            if p.returncode == 0:
                result["diagnostics"][name] = redact((p.stdout + "\n" + p.stderr))[-6000:]
        p = docker("exec", TS, "temporal", "--version", check=False)
        result["temporal_cli"] = redact((p.stdout + "\n" + p.stderr).strip())[-500:]
    finally:
        clean = True
        for name in (TS, PG):
            p = docker("inspect", "--format", '{{index .Config.Labels "com.contentos.lite.v4-temporal"}}',
                       name, check=False)
            if p.returncode == 0 and p.stdout.strip() == TOKEN:
                docker("rm", "-f", name, check=False)
            p = docker("container", "inspect", name, check=False)
            clean &= p.returncode != 0 and "No such" in p.stderr
        if made_network:
            docker("network", "rm", NET, check=False)
            p = docker("network", "inspect", NET, check=False)
            clean &= p.returncode != 0 and "not found" in p.stderr.lower()
        result["cleanup_verified"] = bool(clean)
        if not clean:
            result["status"] = "failed"
        Path("lite-v4-temporal-results.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2), flush=True)
    return 0 if result["status"] == "passed" else 1

if __name__ == "__main__":
    raise SystemExit(main())
