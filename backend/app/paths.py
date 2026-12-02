from pathlib import Path


# The repository: config/, worlds/, .local/ and frontend/ live here.
REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
