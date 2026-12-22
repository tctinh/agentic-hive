#!/usr/bin/env python3
"""Who may use the dashboard: real requests to a real server on a temporary root.

Reading needs a host name the dashboard serves. Terminals and every POST also
need the secret from a 0600 file. No live Hive, tmux server or shell is touched.
"""
import base64
import http.client
import importlib.machinery
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
os.environ["HIVE_SHARE"] = str(Path(__file__).resolve().parents[1] / "share")
os.environ.pop("HIVE_WEB_TOKEN_FILE", None)
source = Path(__file__).resolve().parents[1] / "bin/hive-web"
loader = importlib.machinery.SourceFileLoader("hive_web_access_test", str(source))
spec = importlib.util.spec_from_loader(loader.name, loader)
web = importlib.util.module_from_spec(spec)
loader.exec_module(web)

WS_KEY = "dGhlIHNhbXBsZSBub25jZQ=="
POSTS = ("/api/steer", "/api/member", "/api/room", "/api/room-done", "/api/identity", "/api/member-profile",
         "/api/quota/refresh", "/api/workspace", "/api/workspace-member", "/api/shells", "/api/auth", "/api/not-a-route", "/")


class Access(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "members" / "alice").mkdir(parents=True)
        for name, value in (("HIVE_ROOT", self.root), ("TOKEN_FILE", None),
                            ("ALLOWED_HOSTS", set(web.LOOPBACK_HOSTS))):
            change = patch.object(web, name, value)
            change.start()
            self.addCleanup(change.stop)
        # Nothing here may reach a member, a shell or the hive CLI.
        self.run_hive = patch.object(web, "run_hive", side_effect=AssertionError("a refused request ran a command"))
        self.run_hive.start()
        self.addCleanup(patch.stopall)
        self.bridge_class = patch.object(web, "TerminalBridge").start()
        self.bridge_class.return_value.running = False
        patch.object(web.sys, "stderr", io.StringIO()).start()
        self.token = web.read_token(create=True)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()

        def stop():
            self.server.shutdown()
            self.server.server_close()
            worker.join(timeout=2)
        self.addCleanup(stop)
        self.port = self.server.server_port

    def call(self, method, path, host=None, token=None, headers=None, body=b"{}"):
        """One request as a browser or script would send it; Host is exactly `host`."""
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            if host is not False:
                connection.putheader("Host", f"127.0.0.1:{self.port}" if host is None else host)
            if token:
                connection.putheader("Authorization", f"Bearer {token}")
            for name, value in (headers or {}).items():
                connection.putheader(name, value)
            if method == "POST":
                connection.putheader("Content-Type", "application/json")
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body if method == "POST" else None)
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            connection.close()

    def upgrade(self, path="/ws/shell", host=None, headers=None):
        """A WebSocket handshake; returns (status, response headers)."""
        host = f"127.0.0.1:{self.port}" if host is None else host
        lines = [f"GET {path} HTTP/1.1", *([] if host is False else [f"Host: {host}"]), "Connection: Upgrade",
                 "Upgrade: websocket", "Sec-WebSocket-Version: 13", f"Sec-WebSocket-Key: {WS_KEY}"]
        lines += [f"{name}: {value}" for name, value in (headers or {}).items()]
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as connection:
            connection.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            response = b""
            while b"\r\n\r\n" not in response:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                response += chunk
        head = response.split(b"\r\n\r\n", 1)[0].decode().split("\r\n")
        return int(head[0].split()[1]), dict(line.split(": ", 1) for line in head[1:])

    def bridges(self, expected):
        """Terminals started so far; one starts just after its 101 is sent."""
        deadline = time.monotonic() + 5
        while self.bridge_class.call_count < expected and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.bridge_class.call_count

    def subprotocol(self, token):
        return "hive-terminal, hive-token." + base64.urlsafe_b64encode(token.encode()).decode().rstrip("=")

    # ------------------------------------------------------------ host names
    def test_loopback_names_are_served_whatever_the_port(self):
        for host in (f"127.0.0.1:{self.port}", "127.0.0.1", "localhost:8080", "LOCALHOST:1", "localhost.", "[::1]:8080", "[::1]"):
            self.assertEqual(self.call("GET", "/healthz", host)[0], 200, host)
            self.assertEqual(self.call("GET", "/api/state", host)[0], 200, host)

    def test_other_host_names_are_refused_before_anything_is_read_or_run(self):
        # A page that re-points its own domain at this port (DNS rebinding)
        # still sends its own name; so does a browser using an unlisted name.
        for host in ("evil.example", "evil.example:8080", "127.0.0.1.evil.example", "localhost.evil.example",
                     "hive.local", "100.64.0.7:8080", "0.0.0.0:8080", "[::2]:8080", "127.0.0.1:x", "127.0.0.1@evil.example",
                     "localhost:8080:1", "", " ", False):
            for path in ("/", "/healthz", "/api/state", "/api/file?path=ROOM.md", "/static/xterm.js"):
                status, _, body = self.call("GET", path, host)
                self.assertEqual(status, 403, (host, path))
                self.assertNotIn(self.token.encode(), body)
            self.assertEqual(self.call("HEAD", "/api/state", host)[0], 403, host)
            self.assertEqual(self.call("POST", "/api/member", host, self.token, body=b'{"member":"alice","action":"kill"}')[0], 403, host)
            self.assertEqual(self.upgrade(host=host, headers={"Authorization": f"Bearer {self.token}"})[0], 403, host)
        self.bridge_class.assert_not_called()
        self.assertIn(b"--allow-host", self.call("GET", "/", "hive.local")[2])

    def test_configured_names_and_the_bind_address_are_served(self):
        self.assertEqual(self.call("GET", "/healthz", "hive.tailnet.ts.net")[0], 403)
        with patch.object(web, "ALLOWED_HOSTS", {*web.LOOPBACK_HOSTS, web.configured_host("Hive.Tailnet.ts.net."),
                                                 web.configured_host("100.64.0.7"), web.configured_host("fd7a::7")}):
            for host in ("hive.tailnet.ts.net", "HIVE.tailnet.ts.net:443", "100.64.0.7:8080", "[fd7a::7]:8080"):
                self.assertEqual(self.call("GET", "/healthz", host)[0], 200, host)
            self.assertEqual(self.call("GET", "/healthz", "other.tailnet.ts.net")[0], 403)
        for bad in ("", "two words", "http://name", "name/path", "name:port"):
            with self.assertRaises(ValueError):
                web.configured_host(bad)

    def test_named_https_tunnel_in_front_works_once_its_name_is_allowed(self):
        # A tunnel or reverse proxy (cloudflared, tailscale serve) connects from
        # loopback but forwards the browser's own Host: the public name, no
        # port, and the page's Origin is https.
        name, origin = "hive.example.org", {"Origin": "https://hive.example.org"}
        terminal = {**origin, "Sec-WebSocket-Protocol": self.subprotocol(self.token)}
        self.assertEqual(self.call("GET", "/healthz", name)[0], 403)
        self.assertEqual(self.call("POST", "/api/auth", name, self.token, headers=origin)[0], 403)
        self.assertEqual(self.upgrade(host=name, headers=terminal)[0], 403)
        with patch.object(web, "ALLOWED_HOSTS", {*web.LOOPBACK_HOSTS, web.configured_host(name)}):
            self.assertEqual(self.call("GET", "/healthz", name)[0], 200)
            self.assertEqual(self.call("GET", "/api/state", name)[0], 200)
            self.assertEqual(self.call("POST", "/api/auth", name, headers=origin)[0], 401)
            self.assertEqual(self.call("POST", "/api/auth", name, self.token, headers=origin)[0], 200)
            status, headers = self.upgrade(host=name, headers=terminal)
            self.assertEqual((status, headers["Sec-WebSocket-Protocol"]), (101, "hive-terminal"))
            self.assertEqual(self.bridges(1), 1)
            # Another site's page is refused even with the token and the allowed name.
            foreign = {"Origin": "https://elsewhere.example.org"}
            self.assertEqual(self.call("POST", "/api/auth", name, self.token, headers=foreign)[0], 403)
            self.assertEqual(self.upgrade(host=name, headers={**foreign, "Authorization": f"Bearer {self.token}"})[0], 403)
        self.assertEqual(self.bridges(1), 1)

    # ----------------------------------------------------------------- token
    def test_no_token_mode_keeps_host_and_origin_checks(self):
        with patch.object(web, "TOKEN_DISABLED", True):
            status = self.call("POST", "/api/not-a-route", host="127.0.0.1")[0]
            self.assertNotIn(status, (401, 403, 503))
            self.assertEqual(self.call("POST", "/api/not-a-route", host="evil.example")[0], 403)
            crossed = self.call("POST", "/api/not-a-route", host="127.0.0.1",
                                headers={"Origin": "https://evil.example"})[0]
            self.assertEqual(crossed, 403)

    def test_every_post_needs_the_token(self):
        for path in POSTS:
            for token in (None, "wrong-token-wrong-token", self.token[:-1], self.token + "x", self.token.upper() + "!"):
                status, headers, body = self.call("POST", path, token=token)
                self.assertEqual(status, 401, (path, token))
                self.assertTrue(json.loads(body)["token_required"])
                self.assertIn("Bearer", headers["WWW-Authenticate"])
            # Not a cookie, not a query parameter: only the header counts.
            self.assertEqual(self.call("POST", path + "?token=" + self.token, headers={"Cookie": f"hive-web-token={self.token}"})[0], 401, path)
        self.assertEqual(self.call("POST", "/api/auth", headers={"Authorization": f"Basic {self.token}"})[0], 401)
        status, _, body = self.call("POST", "/api/auth", token=self.token)
        self.assertEqual((status, json.loads(body)), (200, {"ok": True}))
        self.assertEqual(self.call("POST", "/api/auth", headers={"Authorization": f"bearer  {self.token} "})[0], 200)
        self.assertEqual(self.call("POST", "/api/not-a-route", token=self.token)[0], 404)

    def test_token_lets_a_change_through_and_a_foreign_page_is_still_refused(self):
        self.run_hive.stop()
        with patch.object(web, "run_hive", return_value="ok") as run:
            body = b'{"member":"alice","action":"wake"}'
            self.assertEqual(self.call("POST", "/api/member", body=body)[0], 401)
            run.assert_not_called()
            origin = {"Origin": "http://evil.example"}
            self.assertEqual(self.call("POST", "/api/member", token=self.token, headers=origin, body=body)[0], 403)
            run.assert_not_called()
            same = {"Origin": f"http://127.0.0.1:{self.port}"}
            self.assertEqual(self.call("POST", "/api/member", token=self.token, headers=same, body=body)[0], 200)
            run.assert_called_once_with("hive-member", "wake", "alice", "--no-attach")

    def test_terminals_need_the_token(self):
        for path in ("/ws/shell", "/ws/shell?n=2", "/ws/assistant", "/ws/terminal?member=alice&mode=steer",
                     "/ws/terminal?member=alice&mode=watch"):
            for headers in ({}, {"Authorization": "Bearer wrong-token-wrong-token"},
                            {"Sec-WebSocket-Protocol": self.subprotocol(self.token[:-1])},
                            {"Sec-WebSocket-Protocol": "hive-terminal, hive-token.%%%"},
                            {"Sec-WebSocket-Protocol": "hive-terminal"},
                            {"Cookie": f"hive-web-token={self.token}"}):
                self.assertEqual(self.upgrade(path, headers=headers)[0], 401, (path, headers))
            self.assertEqual(self.upgrade(path + ("&" if "?" in path else "?") + "token=" + self.token)[0], 401)
        self.bridge_class.assert_not_called()
        # A foreign page that somehow held the token is still not this dashboard.
        status, _ = self.upgrade(headers={"Authorization": f"Bearer {self.token}", "Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.bridge_class.assert_not_called()

    def test_browser_and_script_terminals_open_with_the_token(self):
        # A browser: the token is a subprotocol entry, and "hive-terminal" is
        # chosen in the answer (Chrome drops the socket otherwise). The token
        # itself is never echoed.
        status, headers = self.upgrade(headers={"Sec-WebSocket-Protocol": self.subprotocol(self.token),
                                                 "Origin": f"http://127.0.0.1:{self.port}"})
        self.assertEqual(status, 101)
        self.assertEqual(headers["Sec-WebSocket-Protocol"], "hive-terminal")
        self.assertEqual(headers["Sec-WebSocket-Accept"], "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")
        self.assertEqual(self.bridges(1), 1)
        # A script: the same header a POST uses, and no subprotocol in the answer.
        status, headers = self.upgrade(headers={"Authorization": f"Bearer {self.token}"})
        self.assertEqual(status, 101)
        self.assertNotIn("Sec-WebSocket-Protocol", headers)
        self.assertEqual(self.bridges(2), 2)

    def test_reading_stays_open_and_never_shows_the_token(self):
        (self.root / "ROOM.md").write_text("room\n")
        for path in ("/", "/api/state", "/healthz", "/api/file?path=ROOM.md", "/api/files", "/api/channels"):
            status, _, body = self.call("GET", path)
            self.assertEqual(status, 200, path)
            self.assertNotIn(self.token.encode(), body)
        # The token lives outside everything the file browser will serve.
        for path in ("state/web-token", "state", "../state/web-token", "members/alice/../../state/web-token"):
            self.assertEqual(self.call("GET", "/api/file?path=" + path)[0], 400, path)
            self.assertEqual(self.call("GET", "/api/files?path=" + path)[0], 400, path)

    # ------------------------------------------------------------ token file
    def test_token_file_is_created_private_and_kept(self):
        path = self.root / "state" / "web-token"
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.read_text().strip(), self.token)
        self.assertGreaterEqual(len(self.token), 40)
        self.assertEqual(web.read_token(create=True), self.token)  # a restart keeps it
        self.assertEqual([p.name for p in path.parent.iterdir()], ["web-token"])  # no temporary left behind
        path.unlink()
        old = os.umask(0)  # even a wide-open umask must not widen it
        try:
            fresh = web.read_token(create=True)
        finally:
            os.umask(old)
        self.assertNotEqual(fresh, self.token)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_untrusted_token_file_locks_controls_instead_of_guessing(self):
        path = self.root / "state" / "web-token"
        decoy = self.root / "decoy"
        decoy.write_text(self.token + "\n")
        decoy.chmod(0o600)
        cases = (
            ("open to other users", lambda: path.chmod(0o640)),
            ("open to other users", lambda: path.chmod(0o604)),
            ("needs at least", lambda: (path.chmod(0o600), path.write_text("short\n"))),
            ("needs at least", lambda: path.write_text("two words are not one token\n")),
            ("needs at least", lambda: path.write_text("")),
            ("cannot be read", lambda: (path.unlink(), path.symlink_to(decoy))),
            ("is not a regular file", lambda: (path.unlink(), path.mkdir())),
            ("is not a regular file", lambda: (path.rmdir(), os.mkfifo(path, 0o600))),  # must not wait for a writer
            ("is missing", lambda: path.unlink()),
        )
        for reason, arrange in cases:
            arrange()
            with self.assertRaisesRegex(ValueError, reason):
                web.read_token()
            status, _, body = self.call("POST", "/api/auth", token=self.token)
            self.assertEqual(status, 503, reason)
            self.assertIn("locked", json.loads(body)["error"])
            self.assertEqual(self.upgrade(headers={"Authorization": f"Bearer {self.token}"})[0], 503, reason)
            self.assertEqual(self.call("GET", "/api/state")[0], 200)  # reading still works
        self.bridge_class.assert_not_called()

    def test_token_belongs_to_the_account_that_serves_the_dashboard(self):
        path = self.root / "state" / "web-token"
        with patch.object(web.os, "geteuid", return_value=os.geteuid() + 1):
            with self.assertRaisesRegex(ValueError, "not to the user running hive-web"):
                web.read_token()
            self.assertEqual(self.call("POST", "/api/auth", token=self.token)[0], 503)
            # Someone else (a Beekeeper who forgot `sudo -u hive`) must not
            # create a token the service would then refuse.
            path.unlink()
            with self.assertRaisesRegex(ValueError, "may create it"):
                web.read_token(create=True)
            self.assertEqual(list(path.parent.iterdir()), [])

    def test_token_can_be_replaced_without_a_restart(self):
        path = self.root / "state" / "web-token"
        path.write_text("a-new-token-chosen-by-the-beekeeper\n")
        self.assertEqual(self.call("POST", "/api/auth", token=self.token)[0], 401)
        self.assertEqual(self.call("POST", "/api/auth", token="a-new-token-chosen-by-the-beekeeper")[0], 200)

    def test_token_file_location_can_be_configured(self):
        elsewhere = self.root / "elsewhere" / "token"
        with patch.object(web, "TOKEN_FILE", str(elsewhere)):
            token = web.read_token(create=True)
            self.assertEqual(elsewhere.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.call("POST", "/api/auth", token=token)[0], 200)
            self.assertEqual(self.call("POST", "/api/auth", token=self.token)[0], 401)
        with patch.dict(os.environ, {"HIVE_WEB_TOKEN_FILE": str(elsewhere)}):
            self.assertEqual(web.token_path(), elsewhere)

    # ------------------------------------------------------------- startup
    def main(self, *args, env=None):
        """Run main() up to the point it would serve; returns (bound address, stdout, stderr)."""
        bound = []

        class Stop(Exception):
            pass

        def serve(address, handler):
            bound.append(address)
            raise Stop

        out, err = io.StringIO(), io.StringIO()
        clean = {k: v for k, v in os.environ.items() if not k.startswith("HIVE_WEB_")}
        with patch.object(web, "ThreadingHTTPServer", serve), patch.object(sys, "argv", ["hive-web", *args]), \
                patch.dict(os.environ, {**clean, **(env or {})}, clear=True), redirect_stdout(out), redirect_stderr(err):
            try:
                web.main()
            except Stop:
                pass
        return (bound[0] if bound else None), out.getvalue(), err.getvalue()

    def test_default_address_is_loopback_and_names_are_added_at_startup(self):
        address, _, _ = self.main()
        self.assertEqual(address, ("127.0.0.1", 8080))
        self.assertEqual(web.ALLOWED_HOSTS, set(web.LOOPBACK_HOSTS))
        address, _, _ = self.main("--address", "0.0.0.0", "--allow-host", "Hive.Tailnet.ts.net", "--allow-host", "100.64.0.7",
                                  env={"HIVE_WEB_HOSTS": "one.example, two.example", "HIVE_WEB_PORT": "9000"})
        self.assertEqual(address, ("0.0.0.0", 9000))  # a wildcard bind adds no name of its own
        self.assertEqual(web.ALLOWED_HOSTS, {*web.LOOPBACK_HOSTS, "hive.tailnet.ts.net", "100.64.0.7", "one.example", "two.example"})
        web.ALLOWED_HOSTS.intersection_update(web.LOOPBACK_HOSTS)
        address, _, _ = self.main(env={"HIVE_WEB_ADDRESS": "100.64.0.7"})
        self.assertEqual(address, ("100.64.0.7", 8080))
        self.assertEqual(web.ALLOWED_HOSTS, {*web.LOOPBACK_HOSTS, "100.64.0.7"})  # a specific bind address is a name

    def test_startup_refuses_a_bad_name_or_an_untrusted_token_file(self):
        with self.assertRaises(SystemExit) as stop:
            self.main("--allow-host", "http://name/")
        self.assertEqual(stop.exception.code, 1)
        (self.root / "state" / "web-token").chmod(0o644)
        with self.assertRaises(SystemExit) as stop:
            self.main()
        self.assertEqual(stop.exception.code, 1)

    def test_print_token_prints_only_the_token_on_stdout(self):
        address, out, err = self.main("--print-token")
        self.assertIsNone(address)  # it does not serve
        self.assertEqual(out, self.token + "\n")
        self.assertIn(f"http://127.0.0.1:8080/#token={self.token}", err)
        other = self.root / "other-token"
        _, out, _ = self.main("--print-token", "--token-file", str(other))
        self.assertEqual(out.strip(), other.read_text().strip())
        self.assertEqual(other.stat().st_mode & 0o777, 0o600)

    def test_command_line_runs_from_a_clean_environment(self):
        # The shipped program itself, not the imported module.
        env = {"PATH": os.environ["PATH"], "HIVE_ROOT": str(self.root), "HIVE_SHARE": os.environ["HIVE_SHARE"]}
        done = subprocess.run([sys.executable, str(source), "--print-token"], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual((done.returncode, done.stdout), (0, self.token + "\n"))
        done = subprocess.run([sys.executable, str(source), "--help"], env=env, capture_output=True, text=True, timeout=30)
        for option in ("--allow-host", "--token-file", "--print-token", "default 127.0.0.1"):
            self.assertIn(option, done.stdout)


class AssistantDoor(Access):
    """hive-web --assistant: a terminal with everything the Beekeeper's account can do."""
    def setUp(self):
        super().setUp()
        change = patch.object(web, "OWN_ASSISTANT", True)
        change.start()
        self.addCleanup(change.stop)
        self.server.RequestHandlerClass = web.AssistantHandler

    # The dashboard's own cases are about routes this server does not have.
    for name in [name for name in dir(Access) if name.startswith("test_")]:
        locals()[name] = None
    del name

    def test_the_page_names_the_account_and_carries_nothing_of_the_hive(self):
        (self.root / "ROOM.md").write_text("<!-- hive:entry gen=1 member=alice -->\nwritten by an agent\n")
        status, headers, body = self.call("GET", "/")
        self.assertEqual(status, 200)
        initial = json.loads(body.decode().split("const initial = ", 1)[1].split(";\n", 1)[0])
        self.assertEqual(initial, {"assistant_only": True, "token_required": True,
                                   "account": web.account(os.getuid()), "hostname": os.uname().nodename})
        self.assertNotIn(b"written by an agent", body)
        self.assertNotIn(self.token.encode(), body)
        self.assertEqual(headers["X-Frame-Options"], "DENY")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(json.loads(self.call("GET", "/manifest.webmanifest")[2])["name"], "Hive assistant")
        self.assertEqual(self.call("GET", "/static/xterm.js")[0], 200)

    def test_no_other_route_of_the_dashboard_exists_here(self):
        for path in ("/api/state", "/api/files", "/api/file?path=x", "/api/messages", "/api/channels", "/api/inspect",
                     "/api/devlogs", "/api/devlog?id=x", "/ws/shell", "/ws/shell?n=2", "/ws/terminal?member=alice"):
            self.assertEqual(self.call("GET", path, token=self.token)[0], 404, path)
        for path in ("/ws/shell", "/ws/terminal?member=alice"):
            self.assertEqual(self.upgrade(path, headers={"Sec-WebSocket-Protocol": self.subprotocol(self.token)})[0], 404, path)
        for path in POSTS:
            self.assertEqual(self.call("POST", path)[0], 401, path)
            self.assertEqual(self.call("POST", path, token=self.token)[0], 200 if path == "/api/auth" else 404, path)
        self.assertEqual(self.bridges(0), 0)

    def test_its_terminal_needs_the_key_the_name_and_its_own_page(self):
        good = {"Sec-WebSocket-Protocol": self.subprotocol(self.token)}
        self.assertEqual(self.upgrade("/ws/assistant")[0], 401)
        self.assertEqual(self.upgrade("/ws/assistant", headers={"Sec-WebSocket-Protocol": self.subprotocol("x" * 43)})[0], 401)
        self.assertEqual(self.upgrade("/ws/assistant", host="hive.example.org", headers=good)[0], 403)
        self.assertEqual(self.upgrade("/ws/assistant", headers={**good, "Origin": "https://hive.example.org"})[0], 403)
        self.assertEqual(self.call("GET", "/", "hive.example.org")[0], 403)
        self.assertEqual(self.bridges(0), 0)
        # A dashboard name chosen in this browser gives the session no other Hive identity.
        (self.root / "beekeepers/beekeeper-kim/state").mkdir(parents=True)
        (self.root / "beekeepers/beekeeper-kim/state/beekeeper.json").write_text('{"name": "kim"}')
        with redirect_stdout(io.StringIO()) as log:
            self.assertEqual(self.upgrade("/ws/assistant", headers={**good, "Cookie": "hive_beekeeper=kim"})[0], 101)
            self.assertEqual(self.bridges(1), 1)
        self.assertIn("assistant terminal opened", log.getvalue())
        (command, mode, _, session, cwd), options = self.bridge_class.call_args
        self.assertEqual((mode, session, cwd, options["actor"]), ("steer", None, None, None))
        self.assertEqual(command[1:3], ["-l", "-c"])  # a login shell, so claude and omp are found
        self.assertIn("/hive-assistant", command[3])
        self.assertNotIn("--dashboard", command[3])
        self.assertNotIn("sudo", command[3])

    def start(self, *arguments, **environment):
        """Run main() up to the point where it would serve; what it printed and its exit code."""
        home = self.root.parent / (self.root.name + "-home")
        home.mkdir(exist_ok=True)
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(home)]))
        done = subprocess.run([sys.executable, str(source), *arguments], capture_output=True, text=True, timeout=30, env={
            "PATH": "/usr/bin:/bin", "HOME": str(home), "HIVE_ROOT": str(self.root), "HIVE_SHARE": os.environ["HIVE_SHARE"],
            "HIVE_USER": "the-agents-account", "PYTHONDONTWRITEBYTECODE": "1", **environment})
        return done, home

    def test_it_refuses_the_agents_account_and_a_missing_key(self):
        me = web.account(os.getuid())
        for arguments, environment, reason in (
                ((), {"HIVE_USER": me}, "not on"),
                (("--no-token",), {}, "always needs its token"),
                ((), {"HIVE_WEB_TOKEN": "off"}, "always needs its token"),
                ((), {"HIVE_ASSISTANT_HOME": str(self.root / "members/alice/box")}, "outside")):
            done, home = self.start("--assistant", "--print-token", *arguments, **environment)
            self.assertEqual(done.returncode, 1, (arguments, environment, done.stdout))
            self.assertIn(reason, done.stderr)
            self.assertEqual(done.stdout, "")
            self.assertFalse((home / ".local/share/hive-assistant/web-token").exists())

    def test_its_key_is_its_own_and_only_this_account_can_read_it(self):
        done, home = self.start("--assistant", "--print-token", HIVE_WEB_HOSTS="helper.example.org")
        self.assertEqual(done.returncode, 0, done.stderr)
        folder = home / ".local/share/hive-assistant"
        key = done.stdout.strip()
        self.assertEqual(key, (folder / "web-token").read_text().strip())
        self.assertNotEqual(key, self.token)  # the dashboard's token does not open it
        self.assertEqual(oct(folder.stat().st_mode & 0o777), "0o700")
        self.assertEqual(oct((folder / "web-token").stat().st_mode & 0o777), "0o600")
        self.assertIn(f"https://helper.example.org/#token={key}", done.stderr)

    def test_the_dashboard_is_told_where_it_is(self):
        with patch.object(web, "ASSISTANT_URL", "https://helper.example.org/"), patch.object(web, "OWN_ASSISTANT", False):
            self.assertEqual(web.state()["assistant_url"], "https://helper.example.org/")
        self.assertEqual(web.configured_url(""), "")
        self.assertEqual(web.configured_url(" http://127.0.0.1:8090/ "), "http://127.0.0.1:8090/")
        for bad in ("helper.example.org", "javascript:alert(1)", "https://", 'https://x/"onclick', "https://a b/"):
            with self.assertRaises(ValueError, msg=bad):
                web.configured_url(bad)


class Page(unittest.TestCase):
    """The shipped page sends what the server requires."""
    html = (Path(__file__).resolve().parents[1] / "share/dashboard.html").read_text()

    def test_page_sends_the_token_the_way_the_server_reads_it(self):
        self.assertIn(f'WS_PROTOCOL = "{web.WS_PROTOCOL}"', self.html)
        self.assertIn(f'WS_TOKEN_PREFIX = "{web.WS_TOKEN_PREFIX}"', self.html)
        self.assertIn("Authorization: `Bearer ${dashboardToken()}`", self.html)
        self.assertIn("new WebSocket(url, [WS_PROTOCOL, WS_TOKEN_PREFIX + socketToken()])", self.html)
        self.assertNotIn("new WebSocket(url)", self.html)
        self.assertIn('id="token-dialog"', self.html)
        self.assertNotIn("document.cookie", self.html)  # the token is never a cookie


if __name__ == "__main__":
    unittest.main()
