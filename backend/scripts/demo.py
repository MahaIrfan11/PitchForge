#!/usr/bin/env python3
"""Offline demo: serve the test fixture sites locally and qualify all of them.

    python scripts/demo.py

No API key, no network, no cost. Runs Task 1 (qualify) and Task 2 (find a hook)
across a PITCH-with-hook case, a PITCH-with-no-hooks case, a SKIP, and a LOW_DATA
(JS-only site) case.
"""

from __future__ import annotations

import asyncio
import http.server
import pathlib
import socketserver
import threading

from pitchforge.__main__ import render
from pitchforge.pipeline import run_pipeline
from pitchforge.providers.fake import FakeCoverageProvider
from pitchforge.stages.heuristic import HeuristicClient

FIXTURES = pathlib.Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "sites"

# path -> fixture file. Mirrors what each demo "site" exposes.
SITES: dict[str, dict[str, str]] = {
    "northwind": {"/": "northwind_home.html", "/news": "northwind_news.html"},
    "halewood": {"/": "quietplumbing_home.html"},
    "cadence": {"/": "borderline_home.html"},
    "jsonly": {"/": "jsonly_home.html"},
}

# Simulated press. `exact=True` providers answer only the sector search used by
# the hook stage; loose ones answer the coverage search used by the verdict.
COVERAGE = {
    # Quiet on coverage, but there is fresh, relevant industry news to hook onto.
    "northwind": FakeCoverageProvider(
        {
            "logistics": [
                ("Logistics firms accelerate warehouse automation spending", "thegrocer.co.uk", 3),
                ("Retail warehouses face a picking labour shortage", "retailweek.com", 6),
            ]
        },
        exact=True,
    ),
    # Quiet on coverage, and nothing relevant in the news either.
    "cadence": FakeCoverageProvider(
        {"legal services": [("Football club announces stadium sponsor", "bbc.co.uk", 2)]},
        exact=True,
    ),
    "halewood": FakeCoverageProvider({}),
    "jsonly": FakeCoverageProvider({}),
    "northwind-covered": FakeCoverageProvider(
        {
            "northwind": [
                ("Northwind raises Series A", "ft.com", 4),
                ("Warehouse robots scale up", "techcrunch.com", 6),
                ("Northwind doubles revenue", "reuters.com", 9),
                ("Inside Northwind", "thetimes.co.uk", 12),
                ("Northwind Fleet OS 3", "sifted.eu", 15),
                ("Northwind opens Dublin", "bbc.co.uk", 20),
            ]
        }
    ),
}


def make_handler(pages: dict[str, str]) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            filename = pages.get(self.path.split("?")[0])
            if filename is None:
                self.send_error(404)
                return
            body = (FIXTURES / filename).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    return Handler


async def main() -> None:
    # Each fixture site gets its own origin so that its root-relative links
    # (href="/news") resolve the way they would on the real web.
    servers: dict[str, socketserver.TCPServer] = {}
    for site, pages in SITES.items():
        server = socketserver.TCPServer(("127.0.0.1", 0), make_handler(pages))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers[site] = server

    cases = [
        ("northwind", "northwind", "story + no press + relevant news = pitch with a hook"),
        ("northwind", "northwind-covered", "same story, already everywhere"),
        ("cadence", "cadence", "qualifies, but no relevant news to hook onto"),
        ("halewood", "halewood", "no story at all"),
        ("jsonly", "jsonly", "JavaScript-only site"),
    ]

    try:
        for site, coverage_key, label in cases:
            print(f"--- {label} " + "-" * max(4, 58 - len(label)))
            port = servers[site].server_address[1]
            run = await run_pipeline(
                f"http://127.0.0.1:{port}/",
                llm=HeuristicClient(),
                providers=[COVERAGE[coverage_key]],
            )
            print(render(run, colour=True))
            print()
    finally:
        for server in servers.values():
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    asyncio.run(main())
