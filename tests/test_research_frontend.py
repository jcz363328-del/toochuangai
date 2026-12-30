import json
from pathlib import Path
import re
from unittest.mock import patch

from test_research_agent import web_client
from Department.流程与AI部 import research_agent as routes


def test_react_bootstrap_uses_hashed_local_assets_and_user_permissions(web_client):
    with patch.object(routes.permission_manager, "check_user_permission", side_effect=lambda uid, key: (key == "user_research", "test")):
        response = web_client.get("/ai/user-research")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "private, no-store"
    html = response.get_data(as_text=True)
    bootstrap = json.loads(re.search(r'<script type="application/json" id="research-config">(.*?)</script>', html).group(1))
    assert bootstrap["canManage"] is False
    with web_client.application.app_context():
        assert routes.csrf_signer().loads(bootstrap["csrf"]) == "research-user"
    assert 'type="module"' in html
    assert '/static/user-research/assets/main-' in html
    assert 'static/js/research_agent.js' not in html
    assert 'cdn.jsdelivr.net' not in html and 'unpkg.com' not in html


def test_build_manifest_includes_all_loadable_resources():
    assets = Path(__file__).resolve().parents[1] / "static/user-research"
    manifest = json.loads((assets / ".vite/manifest.json").read_text(encoding="utf-8"))
    # Shared lazy modules can be keyed by their hashed chunk instead of their source path.
    lazy = {manifest[key]["name"] for key in manifest["src/main.tsx"]["dynamicImports"]}
    assert {"KnowledgePanel", "Workbench"} <= lazy
    assert "src/constellation.ts" in manifest["src/Workbench.tsx"]["dynamicImports"]
    for entry in manifest.values():
        for filename in [entry["file"], *entry.get("css", []), *entry.get("assets", [])]:
            resolved = (assets / filename).resolve()
            assert resolved.is_relative_to(assets.resolve()) and resolved.is_file()
        for key in entry.get("imports", []) + entry.get("dynamicImports", []):
            assert key in manifest
