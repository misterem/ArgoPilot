"""A stand-in npm registry that answers `npm audit` with a fixture advisory report. Test use only.

    python3 fake_npm_registry.py fixtures/npm-advisories-critical.json   # prints the port it listens on

`npm audit` POSTs the lockfile's packages to /-/npm/v1/security/advisories/bulk and gets back
{package: [advisory, ...]}; this server returns the fixture file for that request and 404 for anything
else (npm then reports "no fix available"). It listens on 127.0.0.1 only, on a free port.
"""

import http.server
import sys

BULK = "/-/npm/v1/security/advisories/bulk"


def main() -> None:
    with open(sys.argv[1], "rb") as fh:
        report = fh.read()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if self.path.endswith(BULK):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(report)))
                self.end_headers()
                self.wfile.write(report)
            else:
                self.send_error(404)

        def do_GET(self) -> None:
            self.send_error(404)

        def log_message(self, *args) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    print(server.server_address[1], flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
