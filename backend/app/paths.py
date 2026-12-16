from pathlib import Path


# The repository: config/, worlds/, .local/ and frontend/ live here.
REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
# The release number, in one file that the page, `rpg status` and the launchers read.
VERSION = (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
