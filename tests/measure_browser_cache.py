#!/usr/bin/env python3
"""Measure dsllm-browser OPFS model cache (DB-02) across two real browser binaries.

Uses Python Playwright with isolated persistent contexts on http://127.0.0.1:<port>
(secure context required for navigator.storage.getDirectory and crypto.subtle).
Only synthetic 4 KiB GGUF-header fixtures are stored; no remote model downloads occur.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import functools
import http.server
import json
from pathlib import Path
import platform
import subprocess
import tempfile
import threading
from typing import Any

from playwright.sync_api import sync_playwright

HARNESS_PATH = "/__harness__/db02.html"
HARNESS_HTML = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>dsllm-browser DB-02 OPFS probe</title></head>
<body>
<script type="module">
import {cacheModel, listModels, readModel, deleteModel} from '/src/model-cache.mjs';
import {buildBrowserCacheReport} from '/src/capability-contract.mjs';

const COMMIT = '0'.repeat(40);
const PAYLOAD_BYTES = 4096;
const MAX_ENTRIES = 12;

async function makeFixture(index) {
  const bytes = new Uint8Array(PAYLOAD_BYTES);
  // GGUF magic header (bytes 'G', 'G', 'U', 'F')
  bytes[0] = 71; bytes[1] = 71; bytes[2] = 85; bytes[3] = 70;
  bytes[4] = 3; // version placeholder byte
  bytes[8] = index & 0xff;
  bytes[9] = (index >> 8) & 0xff;
  for (let i = 16; i < bytes.length; i++) {
    bytes[i] = (i * 31 + index * 17) & 0xff;
  }
  const digestBuf = await crypto.subtle.digest('SHA-256', bytes);
  const sha256 = Array.from(new Uint8Array(digestBuf), b => b.toString(16).padStart(2, '0')).join('');
  return {
    bytes,
    manifest: {
      id: 'd1-omni-600m',
      size: bytes.length,
      url: `https://huggingface.co/oqlos/synthetic-db02-fixture/resolve/${COMMIT}/model-${index}.gguf`,
      sha256,
    },
  };
}

window.__db02 = {
  async runPhasePopulate() {
    const opfsRoot = await navigator.storage.getDirectory();
    const existing = await listModels(opfsRoot);
    for (const m of existing) {
      await deleteModel(m, opfsRoot);
    }

    const fixtures = [];
    for (let i = 0; i < MAX_ENTRIES + 1; i++) {
      fixtures.push(await makeFixture(i));
    }

    let misses = 0;
    let coldMissError = null;
    try {
      await readModel(fixtures[0].manifest, opfsRoot);
    } catch (err) {
      misses += 1;
      coldMissError = err?.name || String(err);
    }

    for (let i = 0; i < MAX_ENTRIES; i++) {
      await cacheModel(fixtures[i].manifest, fixtures[i].bytes, opfsRoot);
    }

    const listedAfterFill = await listModels(opfsRoot);
    const cachedBytesAfterFill = listedAfterFill.reduce((acc, m) => acc + m.size, 0);

    let limitRejected = false;
    let limitErrorMessage = null;
    try {
      await cacheModel(fixtures[MAX_ENTRIES].manifest, fixtures[MAX_ENTRIES].bytes, opfsRoot);
    } catch (err) {
      limitRejected = true;
      limitErrorMessage = String(err?.message || err);
    }

    const tamperedManifest = {
      ...fixtures[0].manifest,
      sha256: fixtures[0].manifest.sha256.startsWith('0')
        ? '1' + fixtures[0].manifest.sha256.slice(1)
        : '0' + fixtures[0].manifest.sha256.slice(1),
    };
    let tamperRejected = false;
    try {
      await readModel(tamperedManifest, opfsRoot);
    } catch {
      tamperRejected = true;
    }

    let storageEstimate = null;
    if (typeof navigator.storage?.estimate === 'function') {
      const est = await navigator.storage.estimate();
      storageEstimate = {
        usage: typeof est.usage === 'number' ? est.usage : null,
        quota: typeof est.quota === 'number' ? est.quota : null,
      };
    }

    return {
      coldMisses: misses,
      coldMissError,
      cachedCountAfterFill: listedAfterFill.length,
      cachedBytesAfterFill,
      limitRejected,
      limitErrorMessage,
      tamperRejected,
      storageEstimate,
    };
  },

  async runPhaseVerifyAndEvict() {
    const opfsRoot = await navigator.storage.getDirectory();
    const fixtures = [];
    for (let i = 0; i < MAX_ENTRIES + 1; i++) {
      fixtures.push(await makeFixture(i));
    }

    let hits = 0;
    let misses = 0;
    for (let i = 0; i < MAX_ENTRIES; i++) {
      const got = await readModel(fixtures[i].manifest, opfsRoot);
      if (got.length === PAYLOAD_BYTES) {
        hits += 1;
      }
    }

    await deleteModel(fixtures[0].manifest, opfsRoot);
    const evictedCount = 1;
    const listedAfterDelete = await listModels(opfsRoot);

    let postEvictionMissError = null;
    try {
      await readModel(fixtures[0].manifest, opfsRoot);
    } catch (err) {
      misses += 1;
      postEvictionMissError = err?.name || String(err);
    }

    await cacheModel(fixtures[MAX_ENTRIES].manifest, fixtures[MAX_ENTRIES].bytes, opfsRoot);
    const listedAfterRefill = await listModels(opfsRoot);
    const refillRead = await readModel(fixtures[MAX_ENTRIES].manifest, opfsRoot);
    const refillHit = refillRead.length === PAYLOAD_BYTES;
    if (refillHit) {
      hits += 1;
    }

    for (const m of listedAfterRefill) {
      await deleteModel(m, opfsRoot);
    }
    const listedAfterCleanup = await listModels(opfsRoot);

    return {
      userAgent: navigator.userAgent,
      hits,
      postEvictionMisses: misses,
      postEvictionMissError,
      evictedCount,
      countAfterDelete: listedAfterDelete.length,
      countAfterRefill: listedAfterRefill.length,
      countAfterCleanup: listedAfterCleanup.length,
      refillHit,
    };
  },

  buildReport(environments) {
    return buildBrowserCacheReport(environments);
  },
};
window.__db02Ready = true;
</script>
</body>
</html>
"""


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == HARNESS_PATH:
            body = HARNESS_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return


def browser_version_string(executable_path: str) -> str:
    proc = subprocess.run(
        [executable_path, "--version"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    return (proc.stdout or proc.stderr).strip()


def measure_environment(
    playwright: Any,
    base_url: str,
    label: str,
    executable_path: str,
    profile_root: Path | None = None,
) -> dict[str, Any]:
    binary_version = browser_version_string(executable_path)
    if profile_root is not None:
        profile_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=f"dsllm-db02-{label}-",
        dir=str(profile_root) if profile_root is not None else None,
    ) as profile_dir:
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=profile_dir,
            executable_path=executable_path,
            headless=True,
            args=["--no-first-run", "--no-default-browser-check"],
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(base_url + HARNESS_PATH, wait_until="load")
            page.wait_for_function("window.__db02Ready === true")
            phase1 = page.evaluate("() => window.__db02.runPhasePopulate()")
            # Reload to prove OPFS persistence across document lifecycle.
            page.reload(wait_until="load")
            page.wait_for_function("window.__db02Ready === true")
            phase2 = page.evaluate("() => window.__db02.runPhaseVerifyAndEvict()")
        finally:
            context.close()

    total_misses = int(phase1["coldMisses"]) + int(phase2["postEvictionMisses"])
    if not (
        phase1["cachedCountAfterFill"] == 12
        and phase1["limitRejected"] is True
        and phase1["tamperRejected"] is True
        and phase2["hits"] == 13
        and total_misses == 2
        and phase2["countAfterDelete"] == 11
        and phase2["countAfterRefill"] == 12
        and phase2["countAfterCleanup"] == 0
    ):
        raise RuntimeError(f"OPFS measurement invariant failed for {label}: {phase1} / {phase2}")

    return {
        "environment": label,
        "measured": True,
        "hits": phase2["hits"],
        "misses": total_misses,
        "memoryBytes": phase1["cachedBytesAfterFill"],
        "evictedCount": phase2["evictedCount"],
        "details": {
            "browserBinary": executable_path,
            "browserVersion": binary_version,
            "userAgent": phase2["userAgent"],
            "mode": "headless-persistent-context",
            "payloadBytesPerModel": 4096,
            "maxEntries": 12,
            "coldMissError": phase1["coldMissError"],
            "postEvictionMissError": phase2["postEvictionMissError"],
            "limitRejected": phase1["limitRejected"],
            "limitErrorMessage": phase1["limitErrorMessage"],
            "tamperRejected": phase1["tamperRejected"],
            "persistedAcrossReload": True,
            "countAfterDelete": phase2["countAfterDelete"],
            "countAfterRefill": phase2["countAfterRefill"],
            "countAfterCleanup": phase2["countAfterCleanup"],
            "storageEstimate": phase1["storageEstimate"],
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write the JSON measurement report",
    )
    parser.add_argument(
        "--chrome",
        default="/usr/bin/google-chrome",
        help="Path to Google Chrome binary",
    )
    parser.add_argument(
        "--chromium",
        default="/snap/bin/chromium",
        help="Path to Chromium binary",
    )
    parser.add_argument(
        "--profile-root",
        type=Path,
        default=None,
        help="Optional parent directory for temporary isolated browser profiles",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[1]
    handler = functools.partial(QuietHandler, directory=str(repo_root))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"

    try:
        with sync_playwright() as p:
            envs = [
                measure_environment(p, base_url, "google-chrome-desktop-linux", args.chrome, args.profile_root),
                measure_environment(p, base_url, "chromium-snap-desktop-linux", args.chromium, args.profile_root),
            ]
            # Build the canonical report via src/capability-contract.mjs itself.
            checker = p.chromium.launch(executable_path=args.chrome, headless=True)
            try:
                page = checker.new_page()
                page.goto(base_url + HARNESS_PATH, wait_until="load")
                page.wait_for_function("window.__db02Ready === true")
                base_report = page.evaluate("(envs) => window.__db02.buildReport(envs)", envs)
            finally:
                checker.close()
    finally:
        server.shutdown()
        server.server_close()

    by_env = {e["environment"]: e["details"] for e in envs}
    for row in base_report["environments"]:
        row["details"] = by_env[row["environment"]]

    report = {
        **base_report,
        "measuredAt": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "scopeNote": (
            "Measured on two distinct desktop Chromium-family browser binaries on Linux "
            "using isolated persistent OPFS contexts and synthetic 4 KiB GGUF-header fixtures. "
            "Mobile WebKit/Safari, Firefox, and real multi-hundred-MB wllama weights remain NOT_RUN."
        ),
        "unmeasuredEnvironments": [
            {"environment": "firefox-desktop-linux", "status": "NOT_RUN", "reason": "Playwright Firefox runtime not provisioned"},
            {"environment": "webkit-mobile", "status": "NOT_RUN", "reason": "No physical mobile WebKit device/runtime"},
        ],
    }

    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
