"""Linux-only local smoke test for nginx.conf.example. No system changes."""

import argparse
import http.client
import http.server
import socket
import ssl
import subprocess
import tempfile
import threading
import time
from pathlib import Path


class Upstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if (
            self.path == "/api/v1/ws"
            and self.headers.get("Upgrade") == "websocket"
            and self.headers.get("Connection") == "upgrade"
        ):
            self.send_response(101)
            self.send_header("Connection", "upgrade")
            self.send_header("Upgrade", "websocket")
        elif (
            self.path == "/api/v1/system/health"
            and self.headers.get("Authorization") == "Bearer test"
        ):
            self.send_response(200)
        else:
            self.send_response(401)
        self.end_headers()


def smoke(nginx, folder, upstream):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    for name in ("server", "client"):
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-keyout",
                name + ".key",
                "-out",
                name + ".crt",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=IP:127.0.0.1",
            ],
            cwd=folder,
            check=True,
            capture_output=True,
        )
    template = Path(__file__).with_name("nginx.conf.example").read_text()
    site = (
        template.replace("listen 443 ssl;", f"listen 127.0.0.1:{port} ssl;")
        .replace("/etc/colab-pilot/", str(folder) + "/")
        .replace("client-ca.crt", "client.crt")
        .replace("127.0.0.1:18765", f"127.0.0.1:{upstream}")
    )
    (folder / "nginx.conf").write_text(
        """daemon off;
pid nginx.pid;
error_log stderr;
events {}
http {
    access_log off;
    client_body_temp_path body;
    proxy_temp_path proxy;
    fastcgi_temp_path fastcgi;
    scgi_temp_path scgi;
    uwsgi_temp_path uwsgi;
"""
        + site
        + "\n}"
    )
    cmd = [nginx, "-p", str(folder), "-c", str(folder / "nginx.conf"), "-e", "stderr"]
    subprocess.run(cmd + ["-t"], check=True)
    proc = subprocess.Popen(cmd)
    try:
        for _ in range(60):
            if proc.poll() is not None:
                raise RuntimeError("nginx exited")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    break
            except OSError:
                time.sleep(0.05)

        def status(client, headers, path="/api/v1/system/health"):
            ctx = ssl.create_default_context(cafile=str(folder / "server.crt"))
            if client:
                ctx.load_cert_chain(folder / "client.crt", folder / "client.key")
            conn = http.client.HTTPSConnection(
                "127.0.0.1", port, context=ctx, timeout=3
            )
            try:
                conn.request("GET", path, headers=headers)
                return conn.getresponse().status
            finally:
                conn.close()

        results = [
            status(False, {"Authorization": "Bearer test"}),
            status(True, {}),
            status(True, {"Authorization": "Bearer test"}),
            status(
                True, {"Upgrade": "websocket", "Connection": "Upgrade"}, "/api/v1/ws"
            ),
        ]
        if results != [400, 401, 200, 101]:
            raise RuntimeError(f"Unexpected statuses {results}")
        print("mTLS, bearer forwarding and WebSocket upgrade passed", results)
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--nginx", default="nginx")
    args = parser.parse_args()
    with (
        tempfile.TemporaryDirectory() as tmp,
        http.server.ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as server,
    ):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            smoke(args.nginx, Path(tmp), server.server_port)
        finally:
            server.shutdown()
