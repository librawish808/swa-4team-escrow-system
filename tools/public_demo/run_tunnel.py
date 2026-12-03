"""Keep the public origin synchronized when a Quick Tunnel receives a new hostname."""

import argparse
import os
import re
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, type=Path)
    base = parser.parse_args().base.resolve()
    process = subprocess.Popen(
        [
            str(base / "runtime/cloudflared"),
            "tunnel",
            "--no-autoupdate",
            "--protocol",
            "http2",
            "--edge-ip-version",
            "4",
            "--url",
            "http://127.0.0.1:18100",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    assert process.stdout is not None
    origin = None
    for line in process.stdout:
        print(line, end="", flush=True)
        match = re.search(r"\|\s*(https://[a-z0-9-]+\.trycloudflare\.com)\s*\|", line)
        if match and match[1] != origin:
            origin = match[1]
            config = base / "backend.env"
            lines = [
                s
                for s in config.read_text().splitlines()
                if not s.startswith("CUSTOMER_ALLOWED_ORIGINS=")
            ]
            lines.append("CUSTOMER_ALLOWED_ORIGINS=" + origin)
            temporary = config.with_suffix(".tmp")
            temporary.write_text("\n".join(lines) + "\n")
            temporary.chmod(0o600)
            os.replace(temporary, config)
            subprocess.run(
                [
                    "systemctl",
                    "--user",
                    "restart",
                    "escrow-public-demo-backend.service",
                ],
                check=True,
            )
            (base / "public-url.txt").write_text(origin + "\n")
            print("PUBLIC_DEMO_ORIGIN_READY=" + origin, flush=True)
    raise SystemExit(process.wait())


if __name__ == "__main__":
    main()
