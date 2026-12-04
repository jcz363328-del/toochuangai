import gzip
import io
import json
import unittest

from flask import Flask, jsonify, send_file

from core.replenishment_http import compress_replenishment_response


class ReplenishmentCompressionTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.after_request(compress_replenishment_response)
        self.payload = {"rows": [["授权SKU", 84, "保留批注和库存口径"]] * 500}

        @self.app.get("/data")
        def data():
            response = jsonify(self.payload)
            response.headers["Cache-Control"] = "private, no-store"
            response.vary.add("Cookie")
            return response

        @self.app.get("/export")
        def export():
            return send_file(io.BytesIO(b"xlsx" * 1000), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

        self.client = self.app.test_client()

    def test_compression_preserves_all_authorized_data_and_cache_policy(self):
        plain = self.client.get("/data")
        compressed = self.client.get("/data", headers={"Accept-Encoding": "gzip, br"})
        self.assertEqual("gzip", compressed.headers["Content-Encoding"])
        self.assertEqual(self.payload, json.loads(gzip.decompress(compressed.data)))
        self.assertLess(len(compressed.data), len(plain.data) / 10)
        self.assertEqual(len(compressed.data), compressed.content_length)
        self.assertEqual("private, no-store", compressed.headers["Cache-Control"])
        self.assertIn("Cookie", compressed.vary)
        self.assertIn("Accept-Encoding", compressed.vary)
        self.assertIn("Accept-Encoding", plain.vary)

    def test_encoding_negotiation_respects_explicit_opt_out(self):
        for encoding in ["", "identity", "gzip;q=0", "gzip;q=0, *;q=1"]:
            with self.subTest(encoding=encoding):
                response = self.client.get("/data", headers={"Accept-Encoding": encoding})
                self.assertNotIn("Content-Encoding", response.headers)
                self.assertEqual(self.payload, response.get_json())

    def test_downloads_small_responses_and_nontransformable_bodies_stay_intact(self):
        exported = self.client.get("/export", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(b"xlsx" * 1000, exported.data)
        self.assertNotIn("Content-Encoding", exported.headers)
        with self.app.test_request_context(headers={"Accept-Encoding": "gzip"}):
            small = self.app.response_class("{}", mimetype="application/json")
            self.assertIs(small, compress_replenishment_response(small))
            self.assertNotIn("Content-Encoding", small.headers)
            protected = self.app.response_class("x" * 5000, mimetype="text/html")
            protected.cache_control.no_transform = True
            self.assertEqual(b"x" * 5000, compress_replenishment_response(protected).data)
            encoded = self.app.response_class(b"encoded" * 1000, mimetype="application/json", headers={"Content-Encoding": "br"})
            self.assertEqual(b"encoded" * 1000, compress_replenishment_response(encoded).data)


if __name__ == "__main__":
    unittest.main()
