"""Isolated infrastructure benchmark for the Postiz Lite public build repo.
Synthetic fixtures only. Never uses production volumes, ports or credentials.
"""
import json, os, secrets, subprocess, time, uuid
from pathlib import Path

SPECS = {
    "redis": {
        "image": "docker.io/library/redis:7.2@sha256:8ee762cfc4d740ebe5f1371b108487a129cf5fd68b40156d183fc17f0ae512dc",
        "memory": 256, "cpu": "0.5", "tmpfs": "/data:rw,size=96m",
        "args": ["redis-server", "--maxmemory", "64mb", "--maxmemory-policy", "noeviction",
                 "--appendonly", "no", "--save", ""],
        "probe": ["redis-cli", "ping"], "expected": "PONG",
        "write": ["redis-cli", "set", "lite-bench", "fixture"],
        "read": ["redis-cli", "get", "lite-bench"], "read_expected": "fixture",
    },
    "postgres": {
        "image": "docker.io/library/postgres:17-alpine@sha256:cc4e2396139bef278ab10859a6c70354cdf388d845381a01ca0aadce12f104c0",
        "memory": 512, "cpu": "0.75", "tmpfs": "/var/lib/postgresql/data:rw,size=128m",
        "args": ["postgres", "-c", "shared_buffers=32MB", "-c", "max_connections=10", "-c", "work_mem=2MB"],
        "probe": ["psql", "-h", "127.0.0.1", "-U", "lite_bench", "-d", "postgres", "-Atqc", "SELECT 1"],
        "expected": "1",
        "write": ["psql", "-h", "127.0.0.1", "-U", "lite_bench", "-d", "postgres", "-v", "ON_ERROR_STOP=1",
                  "-c", "CREATE TABLE fixture(id integer PRIMARY KEY); INSERT INTO fixture VALUES (42);"],
        "read": ["psql", "-h", "127.0.0.1", "-U", "lite_bench", "-d", "postgres", "-Atqc", "SELECT id FROM fixture"],
        "read_expected": "42",
    },
}
def canonical_digest(ref):
    repo, sep, digest = ref.rpartition("@")
    if not sep or not digest.startswith("sha256:") or len(digest) != 71:
        raise ValueError("Invalid digest reference")
    last = repo.rsplit("/", 1)[-1]
    if ":" in last:
        repo = repo[:repo.rfind(":")]
    first = repo.split("/", 1)[0]
    if "/" not in repo or ("." not in first and ":" not in first and first != "localhost"):
        repo = "docker.io/" + repo
    if repo.startswith("index.docker.io/"):
        repo = "docker.io/" + repo[len("index.docker.io/"):]
    if repo.startswith("docker.io/") and repo.count("/") == 1:
        repo = "docker.io/library/" + repo[len("docker.io/"):]
    return repo, digest

def verified_image(ref, image):
    expected = canonical_digest(ref)
    return (image.get("Os") == "linux" and image.get("Architecture") == "amd64"
            and any(canonical_digest(r) == expected for r in image.get("RepoDigests", [])))

def docker(*args, env=None, timeout=30, check=True):
    p = subprocess.run(["docker", *args], capture_output=True, text=True, env=env, timeout=timeout)
    if check and p.returncode:
        raise RuntimeError(f"Docker {args[0]} exited {p.returncode}")
    return p
def check_service(service, spec):
    name = "lite-v4-ci-" + service + "-" + uuid.uuid4().hex[:10]
    report = {"service": service, "image": spec["image"], "memory_limit_mib": spec["memory"],
              "cpu_limit": spec["cpu"], "samples": [], "status": "failed", "cleanup_verified": False}
    env = os.environ.copy()
    password = secrets.token_hex(24)
    env.update(POSTGRES_PASSWORD=password, PGPASSWORD=password)
    attempted = False
    try:
        docker("pull", "--platform", "linux/amd64", spec["image"], timeout=300)
        image = json.loads(docker("image", "inspect", spec["image"]).stdout)[0]
        if not verified_image(spec["image"], image):
            raise RuntimeError("Pinned image identity mismatch: " + str(image.get("RepoDigests", [])))
        args = ["run", "--detach", "--rm", "--pull=never", "--name", name,
                "--label", "com.contentos.lite.v4-ci=true", "--network", "none", "--restart=no",
                "--memory", f"{spec['memory']}m", "--memory-swap", f"{spec['memory']}m",
                "--cpus", spec["cpu"], "--pids-limit", "128", "--tmpfs", spec["tmpfs"]]
        if service == "postgres":
            args += ["--shm-size", "64m", "--env", "POSTGRES_USER=lite_bench",
                     "--env", "POSTGRES_PASSWORD", "--env", "PGPASSWORD"]
        attempted = True
        start = time.monotonic()
        docker(*args, spec["image"], *spec["args"], env=env, timeout=60)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            p = docker("exec", name, *spec["probe"], timeout=8, check=False)
            if p.returncode == 0 and p.stdout.strip() == spec["expected"]:
                break
            time.sleep(2)
        else:
            raise RuntimeError("Readiness timeout")
        report["ready_seconds"] = round(time.monotonic() - start, 2)
        docker("exec", name, *spec["write"])
        assert docker("exec", name, *spec["read"]).stdout.strip() == spec["read_expected"], "Fixture mismatch"
        for _ in range(5):
            row = json.loads(docker("stats", "--no-stream", "--format", "{{json .}}", name).stdout)
            report["samples"].append({"memory": row["MemUsage"], "cpu": row["CPUPerc"]})
            time.sleep(2)
        report["status"] = "passed"
    except Exception as exc:
        report["error"] = type(exc).__name__ + ": " + str(exc)
    finally:
        if attempted:
            docker("rm", "-f", name, check=False, timeout=30)
            p = docker("container", "inspect", name, check=False)
            report["cleanup_verified"] = p.returncode != 0 and "No such" in p.stderr
            if not report["cleanup_verified"]:
                report["status"] = "failed"
        else:
            report["cleanup_verified"] = True
    return report
if __name__ == "__main__":
    results = [check_service(name, spec) for name, spec in SPECS.items()]
    report = {"environment": "GitHub-hosted Linux runner; not local Windows performance", "results": results}
    Path("lite-v4-infra-results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    raise SystemExit(0 if all(r["status"] == "passed" for r in results) else 1)
