"""Exercise the real canvas endpoints against an isolated data root."""
import hashlib
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Department.视觉设计部.xiaoha.canvas_api_proxy import build_canvas_token
from Department.视觉设计部.xiaoha.login_state import authenticate_requested_user
from Department.视觉设计部.xiaoha.static_request_handler import create_static_request_handler


def signature(user):
    return hashlib.sha256(("test-only:" + user.lower()).encode()).hexdigest()


def headers(user):
    return {"Authorization": "Bearer " + build_canvas_token(user, signature(user))}


@contextmanager
def serve(root, build=None, port=0):
    runtime = dict(DB_IMAGE_DIR=root / "视觉图片", INFINITE_CANVAS_BUILD_DIR=build or root / "build",
                   INFINITE_CANVAS_STATIC_ROUTE_PREFIX="/infinite-canvas", HISTORY_STATIC_ROUTE_PREFIX="/history_images",
                   JIMENG_UPLOAD_ROUTE_PREFIX="/jimeng_uploads", build_image_attachment_header=lambda *a, **kw: "",
                   build_auth_token=signature)
    server = ThreadingHTTPServer(("127.0.0.1", port), create_static_request_handler(lambda: runtime))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(server.server_port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def project(name="第一版"):
    return {"id": "test1", "title": name, "nodes": [{"metadata": {"storageKey": "image:test",
            "references": ["image:ref"], "layers": [{"storageKey": "image:layer"}]}}],
            "connections": [], "viewport": {"x": 23, "y": 12, "k": 1.1}}


class CanvasBackupTest(unittest.TestCase):
    def test_identity_requires_signed_login(self):
        for token, expected in [("", "访客"), ("wrong", "访客"), (signature("设计甲"), "设计甲")]:
            st = SimpleNamespace(query_params={"token": token}, session_state=SimpleNamespace())
            persist = Mock()
            authenticate_requested_user(AUTH_QUERY_TOKEN_KEY="token", build_auth_token=signature,
                                        clear_query_param=Mock(), get_requested_auth_username=lambda: "设计甲",
                                        persist_auth_session=persist, st=st)
            self.assertEqual(st.session_state.auth_username, expected)
            self.assertEqual(persist.called, expected == "设计甲")

    def test_private_media_restart_conflict_and_deletion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            def endpoint(op, space="a_plus", key=""):
                return url + f"/infinite-canvas/api/canvas-store?workspace={space}&op={op}&key={key}"
            def put(content, base="", **options):
                return requests.post(endpoint("project"), headers=headers("设计甲"),
                                     json={"project": content, "id": "test1", "base": base, **options}, timeout=3)
            first = headers("设计甲")
            other = headers("设计乙")
            with serve(root) as url:
                self.assertEqual(requests.get(endpoint("index")).status_code, 403)
                self.assertEqual(requests.get(endpoint("index"), headers=headers("访客")).status_code, 403)
                bad = {"Authorization": "Bearer " + build_canvas_token("设计甲", signature("设计乙"))}
                self.assertEqual(requests.get(endpoint("index"), headers=bad).status_code, 403)
                self.assertEqual(requests.get(endpoint("index", "../"), headers=first).status_code, 400)
                self.assertEqual(requests.get(endpoint("file", key="../x"), headers=first).status_code, 400)
                self.assertEqual(put(project()).status_code, 422)
                for key in ["image:test", "image:layer", "image:ref"]:
                    response = requests.post(endpoint("file", key=key), headers={**first, "Content-Type": "image/png"}, data=b"first")
                    self.assertEqual(response.status_code, 200)
                self.assertEqual(requests.post(endpoint("missing"), headers=first,
                                               json={"keys": ["image:test", "video:n"]}).json()["missing"], ["video:n"])
                rev = put(project()).json()["rev"]
                self.assertEqual(put(project()).json()["rev"], rev)
                self.assertTrue((root / "画布备份").exists())
                self.assertFalse((root / "视觉图片" / "画布备份").exists())
            with serve(root) as url:
                for h, scope in [(first, "canvas"), (other, "a_plus")]:
                    self.assertEqual(requests.get(endpoint("index", scope), headers=h).json()["projects"], [])
                    self.assertEqual(requests.get(endpoint("project", scope, "test1"), headers=h).status_code, 404)
                self.assertEqual(requests.get(endpoint("file", key="image:test"), headers=other).status_code, 404)
                requests.post(endpoint("file", key="image:test"), headers=first, data=b"changed")
                self.assertEqual(requests.get(endpoint("file", key="image:test"), headers=first).content, b"first")
                self.assertEqual(requests.get(endpoint("project", key="test1"), headers=first).json()["project"], project())
                self.assertEqual(put(project("另一台电脑")).status_code, 409)
                saved = put(project("另一台电脑"), preserve=rev).json()
                copy = requests.get(endpoint("project", key=saved["copy"]), headers=first).json()["project"]
                self.assertIn("第一版", copy["title"])
                self.assertEqual(put(None, rev, deleted=True).status_code, 409)
                self.assertEqual(put(None, saved["rev"], deleted=True).status_code, 200)
                self.assertEqual(requests.get(endpoint("project", key="test1"), headers=first).status_code, 404)
                self.assertTrue(any(item["deleted"] for item in requests.get(endpoint("index"), headers=first).json()["projects"]))


if __name__ == "__main__":
    unittest.main()
