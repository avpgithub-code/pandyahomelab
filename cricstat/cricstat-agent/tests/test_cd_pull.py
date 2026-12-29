"""The deployment script, with stand-ins for Docker and curl: what it keeps, when it goes back."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "deployment" / "cricstat-agent" / "cd-pull.sh"
REMOTE = "ghcr.io/avpgithub-code/cricstat-agent:main"

# Images are tags in a file. An image named "bad-test" fails selftest; "bad-live" never gets
# healthy. The container runs whatever :latest was when compose last started it.
DOCKER = '''#!%s
import json, sys
from pathlib import Path
state = Path(__file__).with_name("state.json")
s = json.loads(state.read_text())
a = sys.argv[1:]
if a[:2] == ["image", "inspect"]:
    if a[-1] not in s["tags"]:
        sys.exit(1)
    print(s["tags"][a[-1]])
elif a[0] == "pull":
    s["tags"][a[-1]] = s["published"]
elif a[0] == "tag":
    s["tags"][a[2]] = s["tags"][a[1]]
elif a[0] == "run":
    s["run"] = a
    image = s["tags"][a[-2]]
    if image == "bad-test":
        print("error: run_sql failed")
        sys.exit(1)
elif a[0] == "compose":
    if "up" in a and s["tags"]["cricstat-agent:latest"] == "bad-compose":
        print("Error response from daemon: Address already in use")
        sys.exit(1)
    s["running"] = None if "stop" in a else s["tags"]["cricstat-agent:latest"]
state.write_text(json.dumps(s))
''' % sys.executable

CURL = '''#!%s
import json, sys
from pathlib import Path
running = json.loads(Path(__file__).with_name("state.json").read_text())["running"]
if running is None or running == "bad-live":
    sys.exit(22)
print('{"status":"ok"}')
''' % sys.executable


@pytest.fixture
def nas(tmp_path):
    import json
    for name, text in [("docker", DOCKER), ("curl", CURL)]:
        (tmp_path / name).write_text(text)
        (tmp_path / name).chmod(0o755)
    (tmp_path / "agent.env").write_text("ANTHROPIC_API_KEY=none\n")

    def run(published, *args, running="v1", latest="v1", **env):
        state = tmp_path / "state.json"
        if not state.exists():
            tags = {"cricstat-agent:latest": latest} if latest else {}
            state.write_text(json.dumps({"tags": tags, "running": running}))
        s = json.loads(state.read_text())
        state.write_text(json.dumps({**s, "published": published}))
        done = subprocess.run(
            ["sh", str(SCRIPT), *args], capture_output=True, text=True, timeout=60,
            env={"PATH": "%s:%s" % (tmp_path, os.environ["PATH"]),
                 "DOCKER": str(tmp_path / "docker"), "AGENT_HEALTH_TRIES": "1",
                 "AGENT_ENV_FILE": str(tmp_path / "agent.env"),
                 "AGENT_LOG_DIR": str(tmp_path / "logs"), **env})
        return done, json.loads(state.read_text())
    return run


def test_a_good_image_is_deployed_and_the_old_one_kept(nas):
    done, s = nas("v2")
    assert done.returncode == 0, done.stdout
    assert s["running"] == "v2" and s["tags"]["cricstat-agent:previous"] == "v1"


def test_selftest_gets_a_data_folder_its_user_owns(nas):
    _, s = nas("v2")                 # the NAS's Docker otherwise gives the tmpfs to root, mode 700
    args = s["run"]
    uid, gid = args[args.index("-u") + 1].split(":")
    data = next(a for a in args if a.startswith("/data:"))
    assert "uid=%s,gid=%s" % (uid, gid) in data


def test_an_image_that_fails_selftest_never_goes_live(nas):
    done, s = nas("bad-test")
    assert done.returncode == 1 and "kept v1" in done.stdout
    assert s["running"] == "v1" and s["tags"]["cricstat-agent:latest"] == "v1"
    assert "selftest: error: run_sql failed" in done.stdout


def test_an_unhealthy_start_is_rolled_back(nas):
    done, s = nas("bad-live")
    assert done.returncode == 1 and "rolled back: restored v1" in done.stdout
    assert s["running"] == "v1" and s["tags"]["cricstat-agent:latest"] == "v1"


def test_a_container_that_cannot_be_made_is_not_taken_for_deployed(nas):
    done, s = nas("bad-compose")                         # the old one goes on answering
    assert done.returncode == 1 and "rolled back: restored v1" in done.stdout
    assert "Address already in use" in done.stdout and s["tags"]["cricstat-agent:latest"] == "v1"


def test_a_first_deploy_that_fails_is_stopped(nas):
    done, s = nas("bad-live", latest=None, running=None)
    assert done.returncode == 1 and "no previous image; stopped" in done.stdout
    assert s["running"] is None


def test_rollback_and_a_service_that_was_down(nas):
    nas("v2")
    done, s = nas("v2", "rollback")
    assert done.returncode == 0 and s["running"] == "v1"
    done, s = nas("v1")                                  # :latest is v1 again, and so is this
    assert "up to date" in done.stdout and s["running"] == "v1"


def test_without_the_key_file_nothing_happens(nas, tmp_path):
    done, s = nas("v2", AGENT_ENV_FILE=str(tmp_path / "missing"))
    assert done.returncode == 1 and s["running"] == "v1" and "published" in s
    assert REMOTE not in s["tags"]
