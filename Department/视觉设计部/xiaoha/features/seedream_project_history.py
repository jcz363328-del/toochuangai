"""Account-scoped history of complete, editable layer projects."""
from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import io
import json
from pathlib import Path

from . import seedream_layer_canvas as canvas


def load_project(root, project_id):
    root = Path(root).resolve()
    folder = (root / str(project_id)).resolve()
    if folder.parent != root:
        raise ValueError("项目不属于当前账号。")
    snapshot = folder / "result.json"
    result = json.loads(snapshot.read_text(encoding="utf-8"))
    if (not isinstance(result, dict) or result.get("seedream_mode") != "seedream_layers"
            or not isinstance(result.get("layers"), list) or not result["layers"]
            or any(not isinstance(layer, dict) for layer in result["layers"])):
        raise ValueError("该记录不是可编辑的图层项目。")
    # Rebind legacy absolute paths to this account's project directory.
    for layer in result["layers"]:
        name = str(layer.get("file_name") or Path(layer["source"]).name)
        source = (folder / name).resolve()
        if source.parent != folder or not source.is_file():
            raise ValueError("项目图层文件缺失或路径无效。")
        layer["source"] = str(source)
    created = str(result.get("created_at") or datetime.fromtimestamp(snapshot.stat().st_mtime).isoformat(timespec="seconds"))
    layout = folder / "canvas-layout.json"
    updated = max(snapshot.stat().st_mtime, layout.stat().st_mtime if layout.exists() else 0)
    result.update(project_id=folder.name, seedream_artifact_dir=str(folder), created_at=created,
                  project_name=result.get("project_name") or "图层项目 · " + created[:19].replace("T", " "),
                  updated_at=datetime.fromtimestamp(updated).strftime("%Y-%m-%d %H:%M:%S"),
                  images=[layer["source"] for layer in result["layers"]])
    result["composite_source"] = str(folder / "composite.png") if (folder / "composite.png").is_file() else ""
    return result


def list_projects(root, limit=20):
    projects = []
    for snapshot in Path(root).glob("*/result.json"):
        try:
            projects.append(load_project(root, snapshot.parent.name))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    projects.sort(key=lambda item: (item["updated_at"], item["created_at"], item["project_id"]), reverse=True)
    return projects[:limit]


def history_record(result, account_name, feature):
    """One task yields one project record, regardless of the layer count."""
    folder = Path(result["seedream_artifact_dir"])
    project = load_project(folder.parent, folder.name)
    cover = project.get("composite_source") or project["images"][0]
    return {"account_name": account_name, "feature_key": feature["key"], "feature_name": feature.get("name", "图层分离"),
            "model": project.get("model", ""), "created_at": project["created_at"], "record_type": "layer_project",
            "project_id": project["project_id"], "project_name": project["project_name"],
            "seedream_artifact_dir": str(folder), "layer_count": len(project["layers"]),
            "images": [cover], "original_images": [cover], "image_index": 1}


@lru_cache(maxsize=64)
def _preview(folder, snapshot_version, layout_version):
    folder = Path(folder)
    project = load_project(folder.parent, folder.name)
    initial = canvas.initial_document(project["layers"])
    document = canvas.load_document(folder, initial)
    output = io.BytesIO()
    canvas.compose_document(project["layers"], document, max_edge=480).save(output, "PNG")
    return output.getvalue()


def project_preview(project):
    folder = Path(project["seedream_artifact_dir"])
    layout = folder / "canvas-layout.json"
    return _preview(str(folder), (folder / "result.json").stat().st_mtime_ns,
                    layout.stat().st_mtime_ns if layout.exists() else 0)


def selected_result(api, current):
    from .seedream_tools import result_directory
    state = api.st.session_state
    current_id = Path(current["seedream_artifact_dir"]).name if current.get("seedream_artifact_dir") else ""
    if current_id and current_id != state.get("seedream_layers_latest_result_id"):
        state["seedream_layers_latest_result_id"] = current_id
        state.pop("seedream_layers_active_project", None)
    root = result_directory(api, state.get("auth_username") or "admin")
    selected = state.get("seedream_layers_active_project")
    if selected:
        return load_project(root, selected)
    if current:
        return current
    projects = list_projects(root, limit=1)
    return projects[0] if projects else {}


def open_project(api, project_id):
    from .seedream_tools import result_directory
    state = api.st.session_state
    root = result_directory(api, state.get("auth_username") or "admin")
    project = load_project(root, project_id)
    current = (state.get("feature_results") or {}).get("seedream_layers") or {}
    if current.get("seedream_artifact_dir"):
        state["seedream_layers_latest_result_id"] = Path(current["seedream_artifact_dir"]).name
    state["seedream_layers_active_project"] = project["project_id"]


def render_project_history(api):
    from .seedream_tools import result_directory
    st = api.st
    account = st.session_state.get("auth_username") or "admin"
    root = result_directory(api, account)
    limit_key = "seedream_project_history_limit_" + root.name
    limit = st.session_state.get(limit_key, 20)
    projects = list_projects(root, limit=limit + 1)
    st.markdown("**图层项目**")
    st.caption("每次拆分保存为一个项目，包含全部图层及最新编辑。打开后可继续移动、缩放、调整层级并导出。")
    if not projects:
        st.info("暂无图层项目，完成一次拆分后会自动保存到这里。")
        return
    for row in range(0, min(len(projects), limit), 3):
        columns = st.columns(3)
        for column, project in zip(columns, projects[row:min(row + 3, limit)]):
            with column, st.container(border=True):
                try:
                    st.image(project_preview(project), width="stretch")
                except (OSError, ValueError, KeyError, TypeError):
                    st.caption("预览暂不可用，可打开项目查看图层。")
                st.markdown(project["project_name"])
                folder = Path(project["seedream_artifact_dir"])
                layers = project["layers"]
                api.render_mobile_adaptation(
                    [lambda layers=layers, folder=folder: canvas.png_bytes(layers, canvas.load_document(folder, canvas.initial_document(layers)))],
                    "history_"+project["project_id"], feature_key="seedream_layers",
                )
                st.caption(f"{len(project['layers'])} 个图层（含底图） · 更新于 {project['updated_at']}")
                if st.button("打开项目", key="open_seedream_project_" + project["project_id"], use_container_width=True):
                    open_project(api, project["project_id"])
                    st.rerun(scope="app")
    if len(projects) > limit:
        def show_more():
            st.session_state[limit_key] = limit + 20
        st.button("继续加载 20 个项目", key="more_seedream_projects", on_click=show_more)
