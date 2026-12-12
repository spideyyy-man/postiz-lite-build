"""Headless Postiz smoke test using an immutable image, fresh schema and isolated network."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import uuid

POSTGRES = "docker.io/library/postgres:17-alpine@sha256:cc4e2396139bef278ab10859a6c70354cdf388d845381a01ca0aadce12f104c0"
TEMPORAL = "docker.io/temporalio/auto-setup:1.28.1@sha256:607d68caa111338d754771efb876c92dfcdae06d056e4530bb31cd0f37406e6a"
REDIS = "docker.io/library/redis:7.2@sha256:8ee762cfc4d740ebe5f1371b108487a129cf5fd68b40156d183fc17f0ae512dc"
APP = "ghcr.io/spideyyy-man/postiz-lite-build@sha256:6284d27788b500b11fd406ee70a14dff2b1cf4828487c54f6313542c9402b396"
TOKEN = uuid.uuid4().hex[:12]
NET = "lite-v4-headless-" + TOKEN
PG = NET + "-pg"
TS = NET + "-server"
RD = NET + "-redis"
AP = NET + "-app"
SC = NET + "-schema"
APP_LIMIT = 2048
PROFILE = os.environ.get("LITE_BENCH_PROFILE", "baseline")
if PROFILE not in ("baseline", "node-memory", "node-memory-disk-pg", "node-memory-384-disk-pg"):
    raise ValueError("Unknown benchmark profile")
LABEL = "com.contentos.lite.v4-headless=" + TOKEN
PG_VOLUME = NET + "-pgdata"
DISK_PG = PROFILE in ("node-memory-disk-pg", "node-memory-384-disk-pg")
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
    p = docker("pull", "--platform", "linux/amd64", ref, timeout=300, check=False)
    if p.returncode:
        raise RuntimeError("Pinned image pull failed for "+ref+": "+redact(p.stderr.strip())[-1500:])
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
            if p.returncode == 0:
                try:
                    if predicate(p.stdout):
                        return round(time.monotonic() - start, 2)
                except (ValueError, TypeError, AttributeError):
                    pass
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
    for name in (PG, TS, RD, AP, SC):
        p = docker("inspect", "--format", "{{json .State}}", name, check=False)
        if p.returncode == 0:
            state = json.loads(p.stdout)
            yield {"container": name, "status": state.get("Status"), "exit": state.get("ExitCode"),
                   "oom_killed": state.get("OOMKilled")}

def main():
    result = {"environment": "GitHub-hosted Linux, synthetic fixtures", "status": "failed",
              "app_image": APP, "app_limit_mib": APP_LIMIT, "profile": PROFILE, "schema_verified": False, "all_pollers_observed": False,
              "postgres_limit_mib": PG_LIMIT, "temporal_limit_mib": TS_LIMIT,
              "samples": [], "cleanup_verified": False, "workflow_recovery": False}
    env = os.environ.copy()
    env["POSTGRES_PASSWORD"] = secrets.token_hex(24)
    env["POSTGRES_PWD"] = secrets.token_hex(24)
    env["PGPASSWORD"] = env["POSTGRES_PASSWORD"]
    env["APP_PASSWORD"] = secrets.token_hex(24)
    env["JWT_SECRET"] = secrets.token_hex(32)
    SYNTHETIC_SECRETS.extend([env["POSTGRES_PASSWORD"], env["POSTGRES_PWD"], env["APP_PASSWORD"], env["JWT_SECRET"]])
    made_network = False
    made_pg_volume = False
    result["postgres_storage"] = "named-volume" if DISK_PG else "tmpfs"
    result["postgres_shared_buffers_mib"] = 32 if DISK_PG else 64
    stage = "pull"
    try:
        pull(POSTGRES)
        pull(TEMPORAL)
        pull(REDIS)
        pull(APP)
        stage = "network"
        docker("network", "create", "--internal", "--label", LABEL, NET)
        made_network = True
        stage = "postgres"
        if DISK_PG:
            docker("volume", "create", "--label", LABEL, PG_VOLUME)
            made_pg_volume = True
            pg_storage = ["--mount", "type=volume,source="+PG_VOLUME+",target=/var/lib/postgresql/data"]
        else:
            pg_storage = ["--tmpfs", "/var/lib/postgresql/data:rw,size=512m"]
        docker("run", "-d", "--name", PG, "--label", LABEL, "--network", NET,
               "--network-alias", "postgres", "--pull=never", "--restart=no",
               "--memory", "512m", "--memory-swap", "512m", "--cpus", "0.75",
               "--shm-size", "64m", "--pids-limit", "128",
               *pg_storage,
               "-e", "POSTGRES_USER=lite_admin", "-e", "POSTGRES_PASSWORD", "-e", "PGPASSWORD",
               POSTGRES, "postgres", "-c", "shared_buffers="+str(result["postgres_shared_buffers_mib"])+"MB", "-c", "max_connections=100", env=env)
        result["postgres_ready_seconds"] = wait_ready(
            ["exec", PG, "psql", "-h", "127.0.0.1", "-U", "lite_admin", "-d", "postgres", "-Atqc", "SELECT 1"],
            lambda out: out.strip() == "1")
        stage = "fresh_schema"
        sql = ("CREATE ROLE lite_temporal LOGIN PASSWORD '" + env["POSTGRES_PWD"] + "';\n"
               "CREATE DATABASE lite_temporal OWNER lite_temporal;\n"
               "CREATE DATABASE lite_visibility OWNER lite_temporal;\n"
               "REVOKE CONNECT ON DATABASE lite_temporal FROM PUBLIC;\n"
               "REVOKE CONNECT ON DATABASE lite_visibility FROM PUBLIC;\n"
               "CREATE ROLE lite_app LOGIN PASSWORD '" + env["APP_PASSWORD"] + "';\n"
               "CREATE DATABASE lite_postiz OWNER lite_app;\n"
               "REVOKE CONNECT ON DATABASE lite_postiz FROM PUBLIC;\n")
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
               "-e", "SKIP_ADD_CUSTOM_SEARCH_ATTRIBUTES=true",
               "-e", "TEMPORAL_ADDRESS=" + ADDRESS, "-e", "TEMPORAL_CLI_ADDRESS=" + ADDRESS,
               TEMPORAL, env=env)
        result["temporal_ready_seconds"] = wait_ready(
            ["exec", TS, "temporal", "operator", "cluster", "health", "--address", ADDRESS],
            lambda out: "SERVING" in out and "NOT_SERVING" not in out, seconds=180)
        stage = "namespace"
        wait_ready(["exec", TS, "temporal", "operator", "namespace", "describe",
                    "--namespace", "default", "--address", ADDRESS], lambda out: True)
        stage = "search_attribute_preflight"
        # SQL visibility has three Text slots. Auto-setup's demonstration fields
        # consume two of them. Skip those on this fresh disposable namespace.
        listing = ["exec", TS, "temporal", "operator", "search-attribute", "list",
                   "--namespace", "default", "--address", ADDRESS]
        wait_ready(listing, lambda out: True, seconds=120)
        initial = docker(*listing).stdout
        if "CustomStringField" in initial or "CustomTextField" in initial:
            raise RuntimeError("Unexpected demonstration search attributes in fresh namespace")
        # Preserve the exact attribute names and Text type used by Postiz.
        cli("operator", "search-attribute", "create", "--namespace", "default",
            "--name", "organizationId", "--type", "Text",
            "--name", "postId", "--type", "Text")
        def required_attributes(out):
            return all(any(name in line and "text" in line.lower() for line in out.splitlines())
                       for name in ("organizationId", "postId"))
        wait_ready(listing, required_attributes, seconds=120)
        result["search_attributes_verified"] = True
        result["search_attribute_names"] = ["organizationId", "postId"]
        result["search_attribute_type"] = "Text"
        stage = "redis"
        docker("run", "-d", "--name", RD, "--label", LABEL, "--network", NET,
               "--network-alias", "redis", "--pull=never", "--restart=no",
               "--memory", "256m", "--memory-swap", "256m", "--cpus", "0.5",
               REDIS, "redis-server", "--maxmemory", "64mb", "--maxmemory-policy", "noeviction",
               "--appendonly", "no", "--save", "")
        wait_ready(["exec", RD, "redis-cli", "ping"], lambda out: out.strip() == "PONG")
        stage = "schema_preflight"
        env["DATABASE_URL"] = "postgresql://lite_app:" + env["APP_PASSWORD"] + "@postgres:5432/lite_postiz"
        role_env = env.copy()
        role_env["PGPASSWORD"] = env["APP_PASSWORD"]
        def app_sql(query):
            return docker("exec", "-e", "PGPASSWORD", PG, "psql", "-h", "postgres",
                          "-U", "lite_app", "-d", "lite_postiz", "-Atqc", query, env=role_env).stdout.strip()
        if app_sql("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'") != "0":
            raise RuntimeError("Expected fresh empty application database")
        stage = "schema_push"
        # Use only the Prisma 6.5.0 CLI cached by the image build. No package downloads.
        schema_js = r"""
const fs=require('fs'),path=require('path'),cp=require('child_process');
const roots=['/root/.cache/pnpm/dlx','/root/.local/share/pnpm/store','/app/node_modules/.pnpm','/root/.local/share/pnpm','/app/node_modules'];
let paths=[];
for(const root of roots){if(!fs.existsSync(root))continue;
  const r=cp.spawnSync('find',[root,'-path','*/prisma/build/index.js','-type','f'],{encoding:'utf8',timeout:30000});
  paths.push(...(r.stdout||'').split('\n').filter(Boolean));}
const bin=paths.find(p=>{try{return JSON.parse(fs.readFileSync(path.resolve(path.dirname(p),'../package.json'))).version==='6.5.0'}catch{return false}});
if(!bin){console.error('Prisma 6.5.0 CLI not available in image cache');process.exit(2)}
const r=cp.spawnSync(process.execPath,[bin,'db','push','--skip-generate','--schema','/app/libraries/nestjs-libraries/src/database/prisma/schema.prisma'],{stdio:'inherit',timeout:120000});
process.exit(r.status??1);
"""
        p = docker("run", "--name", SC, "--label", LABEL, "--network", NET,
                   "--pull=never", "--restart=no", "--memory", "1024m", "--memory-swap", "1024m",
                   "--cpus", "1.0", "-e", "DATABASE_URL", "--entrypoint", "node",
                   APP, "-e", schema_js, env=env, timeout=180, check=False)
        if p.returncode:
            raise RuntimeError("Schema initialization: " + redact((p.stdout + "\n" + p.stderr).strip())[-4000:])
        tables = app_sql("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'")
        expected = app_sql("SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_name IN ('Organization','Integration','Post','User')")
        if int(tables) < 4 or expected != "4":
            raise RuntimeError("Application schema missing required tables")
        result["schema_verified"] = True
        result["schema_tables"] = int(tables)
        stage = "headless_launch"
        app_settings = {
            "MAIN_URL": "http://postiz:5000", "FRONTEND_URL": "http://postiz:5000",
            "NEXT_PUBLIC_BACKEND_URL": "http://postiz:5000/api",
            "BACKEND_INTERNAL_URL": "http://localhost:3000",
            "REDIS_URL": "redis://redis:6379", "TEMPORAL_ADDRESS": ADDRESS, "TEMPORAL_NAMESPACE": "default",
            "IS_GENERAL": "true", "DISABLE_REGISTRATION": "true", "STORAGE_PROVIDER": "local",
            "UPLOAD_DIRECTORY": "/uploads", "NEXT_PUBLIC_UPLOAD_DIRECTORY": "/uploads",
            "CONTENT_OS_LITE": "true", "CONTENT_OS_LITE_RUNTIME": "true",
            "CONTENT_OS_LITE_MODE": "headless", "CONTENT_OS_LITE_SCHEMA_READY": "true",
            "CONTENT_OS_LITE_QUEUES": "all", "CONTENT_OS_LITE_ACTIVITY_CAP": "4",
            "CONTENT_OS_LITE_MCP": "off", "CONTENT_OS_LITE_QUEUE_HEALTH": "true",
            "WORKER_CONCURRENCY_DIVIDER": "1",
        }
        if PROFILE != "baseline":
            # Experiment only: old-space ceiling per Node process; not a total memory cap.
            heap_mib = 384 if PROFILE == "node-memory-384-disk-pg" else 512
            app_settings.update(NODE_OPTIONS=f"--max-old-space-size={heap_mib}", MALLOC_ARENA_MAX="2")
            result["node_old_space_limit_mib"] = heap_mib
        result["tuning"] = {k:app_settings[k] for k in ("NODE_OPTIONS", "MALLOC_ARENA_MAX") if k in app_settings}
        args = ["run", "-d", "--name", AP, "--label", LABEL, "--network", NET,
                "--network-alias", "postiz", "--pull=never", "--restart=no", "--init",
                "--memory", str(APP_LIMIT)+"m", "--memory-swap", str(APP_LIMIT)+"m", "--cpus", "2",
                "--tmpfs", "/uploads:rw,size=64m", "-e", "DATABASE_URL", "-e", "JWT_SECRET"]
        for key, val in app_settings.items():
            args += ["-e", key+"="+val]
        docker(*args, APP, env=env)
        def http_command(port, path, status):
            code = ("fetch('http://127.0.0.1:"+str(port)+path+"').then(async r=>{"
                    "const t=await r.text();console.log(t);if(r.status!=="+str(status)+")process.exitCode=1"
                    "}).catch(e=>{console.error(e.message);process.exitCode=1})")
            return ["exec", AP, "node", "-e", code]
        stage = "backend_direct_readiness"
        result["backend_direct_ready_seconds"] = wait_ready(http_command(3000, "/docs-json", 200),
            lambda out: isinstance(json.loads(out).get("paths"), dict) and bool(json.loads(out)["paths"]), seconds=180)
        stage = "backend_proxy_readiness"
        result["backend_ready_seconds"] = wait_ready(http_command(5000, "/api/docs-json", 200),
            lambda out: isinstance(json.loads(out).get("paths"), dict) and bool(json.loads(out)["paths"]), seconds=180)
        result["headless_root_verified"] = wait_ready(http_command(5000, "/", 503),
            lambda out: "Headless lab" in out, seconds=30) >= 0
        stage = "orchestrator_readiness"
        result["orchestrator_ready_seconds"] = wait_ready(http_command(3002, "/health/status", 200),
            lambda out: json.loads(out).get("status") == "ok", seconds=120)
        stage = "poller_observation"
        def pollers_ready(out):
            data = json.loads(out)
            rows = data.get("observations", [])
            # Expected revision: 32 platform activity queues + 2 email + main activity + main workflow.
            unique = {(r.get("id"), r.get("kind")) for r in rows}
            return (data.get("status") == "observed" and len(rows) == len(unique) == 36
                    and ("main","activity") in unique and ("main","workflow") in unique
                    and data.get("applyEnabled") is False and data.get("complete") is False
                    and all(isinstance(r.get("pollers"), int) and r["pollers"] > 0 for r in rows))
        result["poller_ready_seconds"] = wait_ready(http_command(3002, "/health/queues", 200),
                                                   pollers_ready, seconds=180)
        result["all_pollers_observed"] = True
        result["poller_count"] = 36
        stage = "sample"
        # Compare identical workloads and limits for the baseline and tuned profile.
        started = time.monotonic()
        for _ in range(12):
            row = {"elapsed_seconds": round(time.monotonic()-started, 2),
                   "postgres": stats(PG), "temporal": stats(TS),
                   "redis": stats(RD), "headless_app": stats(AP)}
            result["samples"].append(row)
            time.sleep(5)
        result["sampling_seconds"] = round(time.monotonic()-started, 2)
        def mib(value):
            amount = value.split(" / ")[0].strip().removesuffix("iB")
            # Docker renders units as KiB, MiB or GiB.
            scale = {"K": 1/1024, "M": 1, "G": 1024}
            return float(amount[:-1]) * scale[amount[-1]]
        totals = [sum(mib(row[k]["memory"]) for k in ("postgres","temporal","redis","headless_app"))
                  for row in result["samples"]]
        result["memory_summary_mib"] = {"mean": round(sum(totals)/len(totals), 2),
                                         "maximum_sample": round(max(totals), 2),
                                         "last": round(totals[-1], 2),
                                         "last_six_mean": round(sum(totals[-6:])/6, 2)}
        top = docker("top", AP, "-eo", "pid,comm,rss", check=False)
        if top.returncode == 0:
            result["process_rss_snapshot_kib"] = top.stdout.strip()
        peak = docker("exec", AP, "cat", "/sys/fs/cgroup/memory.peak", check=False)
        if peak.returncode == 0 and peak.stdout.strip().isdigit():
            result["app_cgroup_peak_mib"] = round(int(peak.stdout.strip())/1048576, 2)
        stage = "post_sample_health"
        wait_ready(http_command(5000, "/api/docs-json", 200),
                   lambda out: bool(json.loads(out).get("paths")), seconds=30)
        wait_ready(http_command(3002, "/health/status", 200),
                   lambda out: json.loads(out).get("status") == "ok", seconds=30)
        wait_ready(http_command(3002, "/health/queues", 200), pollers_ready, seconds=90)
        result["post_sample_health_verified"] = True
        stage = "real_worker_fixture"
        # Actual Postiz workflow and DB-backed activity; never create a publishing
        # account or post. The maintenance sweep is safe on a verified empty DB.
        if any(app_sql('SELECT count(*) FROM "'+table+'"') != "0" for table in ("Post","Integration","Organization","User")):
            raise RuntimeError("Worker fixture requires an empty application database")
        fixture_js = r"""
const {Connection, Client}=require('@temporalio/client');
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
async function main(){
  const connection=await Connection.connect({address:process.env.TEMPORAL_ADDRESS});
  const client=new Client({connection,namespace:process.env.TEMPORAL_NAMESPACE||'default'});
  let handle,verified=false;
  const mode=process.argv[2]||"complete";
  try{
    handle=await client.workflow.start('missingPostWorkflow',{
      taskQueue:'main', workflowId:'lite-v4-worker-fixture-'+process.argv[1],
      workflowExecutionTimeout:'10 minutes', args:[]
    });
    const deadline=Date.now()+60000;
    let activity=false,timer=false;
    while(Date.now()<deadline){
      const events=(await handle.fetchHistory()).events||[];
      const scheduled=events.find(e=>e.activityTaskScheduledEventAttributes?.activityType?.name==='searchForMissingThreeHoursPosts');
      activity=!!scheduled&&events.some(e=>e.activityTaskCompletedEventAttributes&&
        String(e.activityTaskCompletedEventAttributes.scheduledEventId)===String(scheduled.eventId));
      timer=events.some(e=>!!e.timerStartedEventAttributes);
      if(activity&&timer)break;
      await sleep(1500);
    }
    if(!activity||!timer)throw new Error('Postiz maintenance activity or durable timer not observed');
    verified=true;
    console.log(JSON.stringify({activity_completed:true,durable_timer_started:true}));
  }finally{
    try{if(handle&&(!verified||mode!=='retain'))await handle.terminate('Disposable worker acceptance fixture complete')}
    finally{await connection.close()}
  }
}
main().catch(e=>{console.error(e.message);process.exitCode=1});
"""
        p = docker("exec", "-w", "/app", AP, "node", "-e", fixture_js, TOKEN, timeout=100, check=False)
        if p.returncode:
            raise RuntimeError("Actual Postiz worker fixture: " + redact((p.stderr+"\\n"+p.stdout).strip())[-2500:])
        fixture = json.loads(p.stdout.strip().splitlines()[-1])
        if fixture != {"activity_completed": True, "durable_timer_started": True}:
            raise RuntimeError("Unexpected worker fixture result")
        if any(app_sql('SELECT count(*) FROM "'+table+'"') != "0" for table in ("Post","Integration","Organization","User")):
            raise RuntimeError("Worker fixture unexpectedly modified publishing records")
        result["real_worker_fixture"] = fixture
        result["no_publishing_records_verified"] = True
        stage = "post_fixture_health"
        wait_ready(http_command(5000, "/api/docs-json", 200), lambda out: bool(json.loads(out).get("paths")), seconds=30)
        wait_ready(http_command(3002, "/health/queues", 200), pollers_ready, seconds=90)
        result["post_fixture_health_verified"] = True
        result["post_fixture_resources"] = {k:stats(n) for k,n in (("headless_app",AP),("postgres",PG),("temporal",TS),("redis",RD))}
        stage = "application_restart_recovery"
        # Preserve a real maintenance workflow across a restart, then verify
        # history and prove a new workflow can execute on the restarted worker.
        # This tests pending timer persistence, not firing its one-hour timer.
        recovery_token = TOKEN + "-restart"
        p = docker("exec", "-w", "/app", AP, "node", "-e", fixture_js, recovery_token, "retain", timeout=100, check=False)
        if p.returncode:
            raise RuntimeError("Recovery fixture setup: " + redact((p.stderr+"\\n"+p.stdout).strip())[-2500:])
        recovery_js = r"""
const {Connection, Client}=require('@temporalio/client');
async function main(){
  const connection=await Connection.connect({address:process.env.TEMPORAL_ADDRESS});
  const client=new Client({connection,namespace:process.env.TEMPORAL_NAMESPACE||'default'});
  const handle=client.workflow.getHandle('lite-v4-worker-fixture-'+process.argv[1]);
  const mode=process.argv[2];
  try{
    const d=await handle.describe();
    if(d.status.name!=='RUNNING')throw Error('Recovery fixture no longer running');
    const events=(await handle.fetchHistory()).events||[];
    const scheduled=events.find(e=>e.activityTaskScheduledEventAttributes?.activityType?.name==='searchForMissingThreeHoursPosts');
    const completed=scheduled&&events.find(e=>e.activityTaskCompletedEventAttributes&&
      String(e.activityTaskCompletedEventAttributes.scheduledEventId)===String(scheduled.eventId));
    const timer=events.find(e=>e.timerStartedEventAttributes);
    if(!completed||!timer)throw Error('Recovery history incomplete');
    console.log(JSON.stringify({run_id:d.runId,activity_event:String(completed.eventId),timer_event:String(timer.eventId)}));
  }finally{
    try{if(mode==='finish')await handle.terminate('Disposable recovery fixture complete')}
    finally{await connection.close()}
  }
}
main().catch(e=>{console.error(e.message);process.exitCode=1});
"""
        def recovery_snapshot(mode):
            p = docker("exec", "-w", "/app", AP, "node", "-e", recovery_js, recovery_token, mode, timeout=30, check=False)
            if p.returncode:
                raise RuntimeError("Recovery snapshot: " + redact((p.stderr+"\\n"+p.stdout).strip())[-2500:])
            value = json.loads(p.stdout.strip().splitlines()[-1])
            if not all(value.get(k) for k in ("run_id","activity_event","timer_event")):
                raise RuntimeError("Missing recovery identity")
            return value
        before = recovery_snapshot("inspect")
        restart_started = time.monotonic()
        docker("restart", "--time", "20", AP, timeout=60)
        wait_ready(http_command(5000, "/api/docs-json", 200), lambda out: bool(json.loads(out).get("paths")), seconds=180)
        wait_ready(http_command(3002, "/health/status", 200), lambda out: json.loads(out).get("status") == "ok", seconds=120)
        wait_ready(http_command(3002, "/health/queues", 200), pollers_ready, seconds=180)
        after = recovery_snapshot("finish")
        if before != after:
            raise RuntimeError("Workflow identity or completed activity/timer changed after restart")
        result["pending_workflow_history_preserved"] = True
        result["application_restart_ready_seconds"] = round(time.monotonic()-restart_started, 2)
        p = docker("exec", "-w", "/app", AP, "node", "-e", fixture_js, TOKEN+"-after-restart", timeout=100, check=False)
        if p.returncode or json.loads(p.stdout.strip().splitlines()[-1]) != {"activity_completed": True, "durable_timer_started": True}:
            raise RuntimeError("Fresh post-restart worker activity failed: " + redact((p.stderr+"\\n"+p.stdout).strip())[-2500:])
        if any(app_sql('SELECT count(*) FROM "'+table+'"') != "0" for table in ("Post","Integration","Organization","User")):
            raise RuntimeError("Restart fixture unexpectedly modified publishing records")
        result["new_worker_execution_after_restart"] = True
        result["workflow_recovery"] = True
        result["recovery_scope"] = "Application restart with preserved pending timer and fresh worker execution; timer expiration and production publish not tested"
        stage = "public_api_contract"
        # The actual public integration route, using one disposable organization
        # and a random lab-only API key. No external account, user or post.
        fixture_org = "lite-fixture-" + TOKEN
        fixture_key = secrets.token_hex(32)
        SYNTHETIC_SECRETS.append(fixture_key)
        app_sql("""INSERT INTO "Organization" ("id","name","apiKey","updatedAt")
                   VALUES ('"""+fixture_org+"','Synthetic API fixture','"+fixture_key+"',CURRENT_TIMESTAMP)")
        api_env = env.copy()
        api_env["LITE_FIXTURE_API_KEY"] = fixture_key
        api_js = r"""
const assert=require('node:assert/strict');
async function main(){
  const url='http://127.0.0.1:5000/api/public/v1/integrations';
  const get=async key=>fetch(url,{headers:key?{authorization:key}:{},redirect:'error',signal:AbortSignal.timeout(8000)});
  assert.equal((await get()).status,401);
  assert.equal((await get('invalid-fixture-key')).status,401);
  const ok=await get(process.env.LITE_FIXTURE_API_KEY);
  assert.equal(ok.status,200);
  assert.deepEqual(await ok.json(),[]);
  console.log(JSON.stringify({missing_key_rejected:true,invalid_key_rejected:true,valid_key_channel_list:true}));
}
main().catch(e=>{console.error(e.message);process.exitCode=1});
"""
        try:
            p = docker("exec", "-e", "LITE_FIXTURE_API_KEY", AP, "node", "-e", api_js, env=api_env, timeout=40, check=False)
            if p.returncode:
                raise RuntimeError("Public API contract: " + redact((p.stderr+"\n"+p.stdout).strip())[-2500:])
            result["public_api_contract"] = json.loads(p.stdout.strip().splitlines()[-1])
            connector_path = os.environ.get("LITE_BENCH_CONNECTOR_PATH")
            if connector_path:
                stage = "actual_content_os_connector"
                source = Path(connector_path).resolve(strict=True)
                if not source.is_file() or source.name != "local-publishers.mjs":
                    raise RuntimeError("Expected the checked-out Content OS connector module")
                import hashlib
                result["connector_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
                docker("cp", str(source), AP+":/tmp/content-os-local-publishers.mjs")
                # Disabled channel records only; no valid provider token or posts.
                other_org = fixture_org+"-other"
                app_sql("""INSERT INTO "Organization" ("id","name","updatedAt")
                           VALUES ('"""+other_org+"','Other synthetic organization',CURRENT_TIMESTAMP)")
                for org, suffix in ((fixture_org,"visible"),(other_org,"hidden")):
                    app_sql("""INSERT INTO "Integration"
                        ("id","internalId","organizationId","name","providerIdentifier","type","token","disabled","updatedAt")
                        VALUES ('"""+fixture_org+"-"+suffix+"','"+suffix+"','"+org+
                        "','Synthetic "+suffix+"','linkedin','social','not-a-provider-token',true,CURRENT_TIMESTAMP)")
                connector_js = r"""
import assert from 'node:assert/strict';
import {localPublishers} from '/tmp/content-os-local-publishers.mjs';
const base='http://127.0.0.1:5000/api';
const env={POSTIZ_BASE_URL:base,POSTIZ_API_KEY:process.env.LITE_FIXTURE_API_KEY};
const client=localPublishers({env});
const actual=await client.postizStatus();
assert.equal(actual.state,'connected');
assert.equal(actual.configured,true);
assert.equal(actual.endpoint,base);
assert.equal(actual.deployment,'custom-local');
assert.equal(actual.publishing,false);
assert.equal(actual.channels.length,1);
assert.deepEqual(actual.channels[0],{id:process.env.LITE_FIXTURE_ORG+'-visible',name:'Synthetic visible',platform:'linkedin',disabled:true});
assert.equal((await localPublishers({env:{...env,POSTIZ_API_KEY:'wrong'}}).postizStatus()).state,'unverified');
assert.equal((await localPublishers({env:{POSTIZ_BASE_URL:base}}).postizStatus()).configured,false);
assert.equal((await client.waStatus()).configured,false);
console.log(JSON.stringify({actual_connector:true,disabled_channel_mapped:true,other_organization_hidden:true,invalid_key_rejected:true,publishing_disabled:true}));
"""
                api_env["LITE_FIXTURE_ORG"] = fixture_org
                p = docker("exec", "-e", "LITE_FIXTURE_API_KEY", "-e", "LITE_FIXTURE_ORG", AP,
                           "node", "--input-type=module", "-e", connector_js, env=api_env, timeout=40, check=False)
                if p.returncode:
                    raise RuntimeError("Actual connector: " + redact((p.stderr+"\n"+p.stdout).strip())[-2500:])
                result["actual_connector_contract"] = json.loads(p.stdout.strip().splitlines()[-1])
        finally:
            if os.environ.get("LITE_BENCH_CONNECTOR_PATH"):
                app_sql("""DELETE FROM "Integration" WHERE "organizationId" IN ('"""+fixture_org+"','"+fixture_org+"-other')")
                app_sql("""DELETE FROM "Organization" WHERE "id"='"""+fixture_org+"-other'")
            app_sql("""DELETE FROM "Organization" WHERE "id"='"""+fixture_org+"'")
        if any(app_sql('SELECT count(*) FROM "'+table+'"') != "0" for table in ("Post","Integration","Organization","User")):
            raise RuntimeError("Public API fixture did not restore empty database")
        result["api_fixture_cleanup_verified"] = True
        result["status"] = "passed"
    except Exception as exc:
        result["failed_stage"] = stage
        result["error"] = type(exc).__name__ + ": " + redact(str(exc))
        result["container_states"] = list(report_logs())
        result["diagnostics"] = {}
        # Preserve startup output: repeated proxy errors previously displaced the root cause.
        app_log = docker("logs", AP, check=False, timeout=15)
        if app_log.returncode == 0:
            log = redact(app_log.stdout + "\n" + app_log.stderr)
            filtered = [line for line in log.splitlines() if not ("connecting to upstream" in line or "GET /api/docs-json" in line)]
            result["app_startup_log"] = "\n".join(filtered[:100])[:18000]
            result["app_latest_log"] = "\n".join(filtered[-100:])[-18000:]
        result["diagnostic_probes"] = {}
        for port, route, key in [(3000,"/docs-json","backend"), (3002,"/health/status","orchestrator"), (5000,"/","nginx")]:
            js = ("fetch(\'http://127.0.0.1:"+str(port)+route+"\',{signal:AbortSignal.timeout(3000)}).then(r=>console.log(r.status)).catch(e=>{console.log(e.cause?.code||e.message);process.exitCode=1})")
            p = docker("exec", AP, "node", "-e", js, check=False, timeout=8)
            result["diagnostic_probes"][key] = redact((p.stdout + "\n" + p.stderr).strip())[-500:]
        try:
            result["failure_resource_sample"] = {k:stats(n) for k,n in (("app",AP),("postgres",PG),("temporal",TS),("redis",RD))}
        except Exception:
            pass
        for name in (PG, TS, RD, AP, SC):
            p = docker("logs", "--tail", "40", name, check=False)
            if p.returncode == 0:
                result["diagnostics"][name] = redact((p.stdout + "\n" + p.stderr))[-6000:]
        p = docker("exec", TS, "temporal", "--version", check=False)
        result["temporal_cli"] = redact((p.stdout + "\n" + p.stderr).strip())[-500:]
    finally:
        clean = True
        for name in (AP, SC, RD, TS, PG):
            p = docker("inspect", "--format", '{{index .Config.Labels "com.contentos.lite.v4-headless"}}',
                       name, check=False)
            if p.returncode == 0 and p.stdout.strip() == TOKEN:
                docker("rm", "-fv", name, check=False)
            p = docker("container", "inspect", name, check=False)
            clean &= p.returncode != 0 and "No such" in p.stderr
        if made_pg_volume:
            owner = docker("volume", "inspect", "--format", '{{index .Labels "com.contentos.lite.v4-headless"}}', PG_VOLUME, check=False)
            if owner.returncode == 0 and owner.stdout.strip() == TOKEN:
                docker("volume", "rm", PG_VOLUME, check=False)
            probe = docker("volume", "inspect", PG_VOLUME, check=False)
            result["postgres_volume_cleanup_verified"] = probe.returncode != 0 and "no such volume" in probe.stderr.lower()
            clean &= result["postgres_volume_cleanup_verified"]
        if made_network:
            docker("network", "rm", NET, check=False)
            p = docker("network", "inspect", NET, check=False)
            clean &= p.returncode != 0 and "not found" in p.stderr.lower()
        result["cleanup_verified"] = bool(clean)
        if not clean:
            result["status"] = "failed"
        Path("lite-v4-headless-results.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2), flush=True)
    return 0 if result["status"] == "passed" else 1

if __name__ == "__main__":
    raise SystemExit(main())
