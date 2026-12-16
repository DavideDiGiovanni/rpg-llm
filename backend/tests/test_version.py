from app.main import create_app
from app.paths import REPO_ROOT, VERSION
from tests.conftest import all_routes


def test_the_library_carries_the_version_of_the_version_file(project):
    routes = {route.path: route.endpoint for route in all_routes(create_app(project.root)) if hasattr(route, "methods")}

    assert routes["/api/library"]().version == VERSION == (REPO_ROOT / "VERSION").read_text(encoding="utf-8").strip()
