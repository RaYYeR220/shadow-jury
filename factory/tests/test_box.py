import json
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from factory.tools import box


class FakeDocker:
    """Records docker calls; answers from a table of (first arg -> CompletedProcess)."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def __call__(self, args, timeout=120):
        self.calls.append(list(args))
        answer = self.answers.get(args[0], (0, "", ""))
        rc, out, err = answer(args) if callable(answer) else answer
        return subprocess.CompletedProcess(["docker", *args], rc, out, err)

    def verbs(self):
        return [c[0] for c in self.calls]


class Ok(BaseHTTPRequestHandler):
    def do_GET(self):
        code = 200 if self.path == "/health" else 404
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture
def health_port():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_run_args_pin_limits_and_bind_loopback():
    args = box.build_run_args("img:1", "svc", 18080, cpus="2", memory="3g", volume="data:/var/data",
                              env=["MODE=fast"])
    assert args[:4] == ["run", "-d", "--name", "svc"]
    assert "--rm" not in args
    assert args[args.index("-p") + 1] == "127.0.0.1:18080:8080"
    assert ["-e", "PORT=8080"] == args[args.index("-e"):args.index("-e") + 2]
    assert "MODE=fast" in args
    assert args[args.index("--cpus") + 1] == "2"
    assert args[args.index("--memory") + 1] == "3g" and args[args.index("--memory-swap") + 1] == "3g"
    assert args[args.index("-v") + 1] == "data:/var/data"
    assert f"{box.LABEL_URL}=http://127.0.0.1:18080" in args and f"{box.LABEL_HEALTH}=/health" in args
    assert args[-1] == "img:1"


def test_custom_container_port_and_env_name():
    args = box.build_run_args("img", "svc", 9000, container_port=3000, port_env="LISTEN_PORT")
    assert "LISTEN_PORT=3000" in args and "127.0.0.1:9000:3000" in args and "-v" not in args


def test_up_waits_for_health_and_reports(monkeypatch, health_port, capsys):
    fake = FakeDocker({"inspect": (1, "", "No such object"), "run": (0, "abcdef1234567890\n", "")})
    monkeypatch.setattr(box, "docker", fake)
    rc = box.main(["up", "--image", "img", "--name", "svc", "--port", str(health_port), "--health-timeout", "10"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert out["url"] == f"http://127.0.0.1:{health_port}" and out["container_id"] == "abcdef123456"
    assert fake.verbs() == ["inspect", "run"]


def test_up_refuses_existing_name_unless_replace(monkeypatch, health_port, capsys):
    fake = FakeDocker({"inspect": (0, "id\n", ""), "run": (0, "id\n", "")})
    monkeypatch.setattr(box, "docker", fake)
    assert box.main(["up", "--image", "img", "--name", "svc", "--port", str(health_port)]) == 1
    assert "exists" in capsys.readouterr().out and fake.verbs() == ["inspect"]
    assert box.main(["up", "--image", "img", "--name", "svc", "--port", str(health_port), "--replace"]) == 0
    assert fake.verbs() == ["inspect", "inspect", "rm", "run"]


def test_unhealthy_box_is_removed_with_logs(monkeypatch, capsys):
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
    fake = FakeDocker({"inspect": lambda a: (0, "false\n", "") if "{{.State.Running}}" in a else (1, "", "none"),
                       "logs": (0, "boom: bad config\n", "")})
    monkeypatch.setattr(box, "docker", fake)
    rc = box.main(["up", "--image", "img", "--name", "svc", "--port", str(dead_port), "--health-timeout", "5"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and "stopped while starting" in out["error"] and "boom" in out["logs"]
    assert fake.calls[-1] == ["rm", "-f", "svc"]


def test_hard_restart_kills_then_starts(monkeypatch, health_port, capsys):
    labels = json.dumps({box.LABEL_URL: f"http://127.0.0.1:{health_port}", box.LABEL_HEALTH: "/health"})
    fake = FakeDocker({"inspect": (0, labels + "\n", "")})
    monkeypatch.setattr(box, "docker", fake)
    assert box.main(["restart", "--name", "svc", "--hard"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "hard" and "restarted_s" in out
    assert fake.calls[1:] == [["kill", "svc"], ["start", "svc"]]
    fake.calls.clear()
    assert box.main(["restart", "--name", "svc"]) == 0
    assert fake.calls[1:] == [["restart", "svc"]]


def test_restart_needs_a_box_label(monkeypatch, capsys):
    monkeypatch.setattr(box, "docker", FakeDocker({"inspect": (0, "{}\n", "")}))
    assert box.main(["restart", "--name", "other"]) == 1
    assert "not started by box.py" in capsys.readouterr().out


def test_down_is_idempotent(monkeypatch, capsys):
    monkeypatch.setattr(box, "docker", FakeDocker({"rm": (1, "", "No such container")}))
    assert box.main(["down", "--name", "svc"]) == 0
    assert json.loads(capsys.readouterr().out) == {"name": "svc", "removed": False}


@pytest.mark.parametrize("extra", [["--volume-name", "/host/path:/x"], ["--env", "NOEQUALS"],
                                   ["--health", "C:/Program Files/Git/health"], ["--container-port-env", "A-B"]])
def test_bad_inputs_are_usage_errors(monkeypatch, extra, capsys):
    fake = FakeDocker()
    monkeypatch.setattr(box, "docker", fake)
    assert box.main(["up", "--image", "img", "--name", "svc", "--port", "1", *extra]) == 2
    assert fake.calls == []


def test_missing_docker_is_a_usage_error(monkeypatch, capsys):
    def nodocker(*a, **k):
        raise FileNotFoundError
    monkeypatch.setattr(box.subprocess, "run", nodocker)
    assert box.main(["down", "--name", "svc"]) == 2
    assert "docker not found" in capsys.readouterr().out


def test_health_path_without_slash_is_accepted():
    assert box.normalize_health("health") == "/health"
    assert box.normalize_health("/ready") == "/ready"
