"""Prepare the Windows environment and run RPG LLM in the foreground."""

import argparse
import os
import subprocess
import sys
import venv
import webbrowser
from pathlib import Path
from threading import Thread

from rpg_update import SKIP_UPDATE, offer_update


ROOT = Path(__file__).resolve().parent
# Longer than browsers keep an idle connection: a request sent on one the server just closed never arrives.
KEEP_ALIVE_SECONDS = 330
ENVIRONMENT = ROOT / ".local" / "venv-windows"


def prepare_environment() -> Path:
    executable = ENVIRONMENT / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    requirements = ROOT / "requirements.txt"
    installed = ENVIRONMENT / ".requirements"
    if not executable.is_file():
        print("Creating the RPG LLM Python environment...", flush=True)
        venv.create(ENVIRONMENT, with_pip=True)
        installed.unlink(missing_ok=True)
    contents = requirements.read_bytes()
    if not installed.is_file() or installed.read_bytes() != contents:
        print("Installing RPG LLM dependencies...", flush=True)
        subprocess.run([executable, "-m", "pip", "install", "-r", requirements], check=True)
        installed.write_bytes(contents)

    settings = ROOT / "config" / "settings.json"
    if not settings.exists():
        example = settings.with_name("settings.example.json").read_bytes()
        try:
            with settings.open("xb") as output:
                output.write(example)
        except FileExistsError:
            pass
    (ROOT / "worlds").mkdir(exist_ok=True)
    return executable


def run_server(host: str, port: int) -> int:
    from uvicorn import Config, Server

    url = f"http://127.0.0.1:{port}"

    class BrowserServer(Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.started:
                print(f"RPG LLM {(ROOT / 'VERSION').read_text(encoding='utf-8').strip()}. Open {url} to play. Press Ctrl+C to stop.", flush=True)
                Thread(target=webbrowser.open, args=(url,), daemon=True).start()

    sys.path.insert(0, str(ROOT / "backend"))
    server = BrowserServer(Config("app.main:app", host=host, port=port, timeout_keep_alive=KEEP_ALIVE_SECONDS))
    server.run()
    return 0 if server.started else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lan", action="store_true", help="listen on all IPv4 interfaces")
    parser.add_argument("--port", type=int, default=8000, help="listening port (default: 8000)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if os.name == "nt" and not hasattr(os, "fchmod"):
        parser.exit(1, "Install Python 3.14 or later to run RPG LLM on Windows.\n")

    os.chdir(ROOT)
    if Path(sys.prefix).resolve() == ENVIRONMENT.resolve():
        return run_server("0.0.0.0" if args.lan else "127.0.0.1", args.port)

    if offer_update():
        environment = dict(os.environ, **{SKIP_UPDATE: "1"})
        return subprocess.run([sys.executable, __file__, *sys.argv[1:]], env=environment, check=False).returncode

    executable = prepare_environment()
    return subprocess.run([executable, __file__, *sys.argv[1:]], check=False).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
    except (OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"RPG LLM could not start: {error}")
