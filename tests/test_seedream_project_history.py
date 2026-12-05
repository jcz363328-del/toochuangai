import copy
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zipfile

from PIL import Image
from Department.视觉设计部.xiaoha import feature_dispatch
from Department.视觉设计部.xiaoha import openrouter_image_site as site
from Department.视觉设计部.xiaoha.features import seedream_layer_canvas as canvas
from Department.视觉设计部.xiaoha.features import seedream_project_history as history
from Department.视觉设计部.xiaoha.features.seedream_tools import result_directory


class SeedreamProjectHistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        self.state = {"auth_username": "alice", "feature_results": {}}
        self.api = SimpleNamespace(st=SimpleNamespace(session_state=self.state), ensure_feature_output_dir=lambda key: self.output)
        self.root = result_directory(self.api, "alice")

    def project(self, project_id, root=None, mode="seedream_layers"):
        folder = (root or self.root) / project_id
        folder.mkdir(parents=True)
        layers = []
        for index, (size, color) in enumerate([((100, 80), "white"), ((30, 20), "red"), ((20, 20), "blue")]):
            source = folder / f"{index}.png"
            Image.new("RGBA", size, color).save(source)
            layers.append({"source": str(source), "file_name": source.name, "z_index": index,
                           "bounding_box": {"absolute": [10, 20, 10 + size[0], 20 + size[1]]} if index else None})
        result = {"model": "seedream", "seedream_mode": mode, "images": [item["source"] for item in layers],
                  "layers": layers, "seedream_artifact_dir": str(folder)}
        (folder / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return result

    def test_legacy_tasks_are_grouped_once_and_accounts_are_isolated(self):
        self.project("older")
        self.project("newer")
        self.project("edit", mode="seedream_coordinate_edit")
        self.project("foreign", root=result_directory(self.api, "bob"))
        corrupt = self.root / "corrupt"
        corrupt.mkdir()
        (corrupt / "result.json").write_text("broken", encoding="utf-8")
        malformed = self.root / "malformed"
        malformed.mkdir()
        (malformed / "result.json").write_text(json.dumps({"seedream_mode": "seedream_layers", "layers": ["bad"]}), encoding="utf-8")
        projects = history.list_projects(self.root)
        self.assertEqual({item["project_id"] for item in projects}, {"older", "newer"})
        self.assertTrue(all(len(item["layers"]) == 3 for item in projects))
        self.assertTrue(all(item["project_name"].startswith("图层项目") for item in projects))
        self.assertEqual(len(history.list_projects(self.root, limit=1)), 1)

    def test_open_restores_edits_and_exports_the_same_project(self):
        old = self.project("old")
        latest = self.project("latest")
        self.state["feature_results"]["seedream_layers"] = latest
        initial = canvas.initial_document(old["layers"])
        edited = copy.deepcopy(initial)
        red = edited["layers"].pop(1)
        red.update(x=50, y=10, width=40, height=30, locked=True)
        edited["layers"].append(red)
        edited["layers"][1]["visible"] = False
        canvas.save_document(old["seedream_artifact_dir"], edited)
        history.open_project(self.api, "old")
        restored = history.selected_result(self.api, latest)
        self.assertEqual(restored["project_id"], "old")
        document = canvas.load_document(restored["seedream_artifact_dir"], canvas.initial_document(restored["layers"]))
        self.assertEqual(document, edited)
        with zipfile.ZipFile(io.BytesIO(canvas.export_archive(restored["layers"], document))) as archive:
            self.assertEqual(json.loads(archive.read("canvas-layout.json"))["layers"], edited["layers"])
            with Image.open(io.BytesIO(archive.read("edited.png"))) as image:
                self.assertEqual(image.getpixel((60, 20)), (255, 0, 0, 255))
        self.assertEqual(len(history.list_projects(self.root)), 2)

    def test_stable_selection_survives_history_reordering_and_new_job_takes_focus(self):
        old = self.project("old")
        latest = self.project("latest")
        self.state["feature_results"]["seedream_layers"] = latest
        history.open_project(self.api, "old")
        self.project("new-history-entry")
        self.assertEqual(history.selected_result(self.api, latest)["project_id"], "old")
        next_result = self.project("next-result")
        self.assertEqual(history.selected_result(self.api, next_result), next_result)
        self.assertNotIn("seedream_layers_active_project", self.state)

    def test_preview_uses_latest_saved_layout_and_export_stays_full_size(self):
        result = self.project("preview")
        project = history.load_project(self.root, "preview")
        before = history.project_preview(project)
        initial = canvas.initial_document(result["layers"])
        initial["layers"][2]["visible"] = False
        initial["layers"][1]["x"] = 50
        canvas.save_document(result["seedream_artifact_dir"], initial)
        after = history.project_preview(project)
        self.assertNotEqual(before, after)
        with Image.open(io.BytesIO(after)) as image:
            self.assertEqual(image.getpixel((60, 25)), (255, 0, 0, 255))
        small = canvas.compose_document(result["layers"], initial, max_edge=50)
        self.assertEqual(small.size, (50, 40))
        self.assertEqual(small.getpixel((30, 15)), (255, 0, 0, 255))
        self.assertEqual(canvas.compose_document(result["layers"], initial).size, (100, 80))

    def test_project_and_asset_paths_cannot_escape_the_account(self):
        self.project("safe")
        foreign = self.project("foreign", root=result_directory(self.api, "bob"))
        with self.assertRaises(ValueError):
            history.load_project(self.root, foreign["seedream_artifact_dir"])
        path = self.root / "safe" / "result.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["layers"][1]["file_name"] = foreign["layers"][1]["source"]
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            history.open_project(self.api, "safe")

    def test_finalization_creates_one_project_record_without_per_layer_image_history(self):
        result = self.project("finished")
        build = Mock()
        save = Mock()
        finalized = feature_dispatch.finalize_feature_job_result(
            {"account_name": "alice", "feature": {"key": "seedream_layers", "name": "图层分离"}}, result, "job",
            Path=Path, build_local_history_records=build, ensure_feature_output_dir=Mock(),
            save_generated_images_and_record_db=save, set_task_progress=Mock(), sys=SimpleNamespace())
        build.assert_not_called()
        save.assert_not_called()
        self.assertEqual(len(finalized["history_records"]), 1)
        self.assertEqual(finalized["history_records"][0]["record_type"], "layer_project")
        self.assertEqual(finalized["history_records"][0]["layer_count"], 3)
        self.assertEqual(len(finalized["images"]), 3)

    def test_header_history_routes_to_projects(self):
        with patch.object(history, "render_project_history") as render, patch.object(site, "ensure_history_records_loaded") as images:
            site.render_history_records({"key": "seedream_layers"}, show_toggle=False)
        render.assert_called_once()
        images.assert_not_called()


if __name__ == "__main__":
    unittest.main()
