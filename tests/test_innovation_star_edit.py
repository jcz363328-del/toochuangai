"""Run the real star edit route with a disposable database and upload directory."""
import ast
from datetime import datetime
from io import BytesIO
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
import uuid

from flask import Flask, jsonify, request, session

ROOT = Path(__file__).resolve().parents[1]


class StarEditApiHarness:
    def __init__(self, app=None):
        self.app = app or Flask(__name__)
        self.app.secret_key = 'test-only'
        self.uploads = TemporaryDirectory()
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('''CREATE TABLE chuangxinxing (
            ID INTEGER PRIMARY KEY, TuPian TEXT, ShiPin TEXT, RIQI TEXT,
            LeiXing TEXT, WenAn TEXT, TiJiaoRen TEXT
        )''')
        self.db.execute('INSERT INTO chuangxinxing VALUES (1, ?, ?, ?, ?, ?, ?)', (
            str(Path(self.uploads.name, 'original.png')), 'original-video.mp4',
            '2026-07-15 17:43', '创新星享', '  原有文案与标题  ', '原作者',
        ))
        Path(self.uploads.name, 'original.png').write_bytes(b'original image')
        self.db.commit()
        self.can_edit = True
        self.fail_writes = False
        tree = ast.parse((ROOT / 'innovation/web_app.py').read_text(encoding='utf-8'))
        names = {'edit_innovation_star_content', '_innovation_star_upload_files', '_innovation_star_cleanup_files'}
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        for function in functions:
            function.decorator_list = []
        extensions = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == 'INNOVATION_STAR_IMAGE_EXTENSIONS' for target in node.targets))
        namespace = {
            'request': request, 'session': session, 'jsonify': jsonify,
            'sf_db': lambda sql: [tuple(row) for row in self.db.execute(sql.replace('TOP 1', '')).fetchall()],
            'dui_db': self.execute, '_safe_print': lambda *args: None,
            '_innovation_star_editor_context': lambda: {'can_add': self.can_edit},
            '_escape_sql_literal_for_pytds': lambda value: value.replace("'", "''"),
            'INNOVATION_STAR_MEDIA_FOLDER': self.uploads.name,
            'INNOVATION_STAR_IMAGE_EXTENSIONS': extensions,
            'os': os, 'datetime': datetime, 'uuid': uuid,
        }
        exec(compile(ast.Module(body=functions, type_ignores=[]), 'star_edit_route', 'exec'), namespace)
        self.app.add_url_rule('/innovation/api/innovation_star_content/<int:item_id>', 'test_star_edit', namespace['edit_innovation_star_content'], methods=['PUT'])
        self.client = self.app.test_client()
        with self.client.session_transaction() as current_session:
            current_session['feishu_user_id'] = 'test-user'

    def execute(self, sql):
        if self.fail_writes:
            raise RuntimeError('simulated database failure')
        self.db.execute(sql.replace("N'", "'"))
        self.db.commit()

    def row(self):
        return dict(self.db.execute('SELECT * FROM chuangxinxing WHERE ID = 1').fetchone())

    def close(self):
        self.db.close()
        self.uploads.cleanup()


class InnovationStarEditTests(unittest.TestCase):
    def setUp(self):
        self.harness = StarEditApiHarness()
        self.addCleanup(self.harness.close)
        self.client = self.harness.client
        self.url = '/innovation/api/innovation_star_content/1'
        self.original = self.harness.row()

    def test_image_only_replaces_all_images_and_preserves_every_other_field(self):
        response = self.client.put(self.url, data={'images': [(BytesIO(b'first image'), 'first.PNG'), (BytesIO(b'second image'), 'second.webp')]})
        self.assertEqual(response.status_code, 200)
        updated = self.harness.row()
        for column, value in self.original.items():
            if column != 'TuPian':
                self.assertEqual(updated[column], value, column)
        paths = updated['TuPian'].split(';')
        self.assertEqual([Path(path).read_bytes() for path in paths], [b'first image', b'second image'])
        self.assertTrue(Path(self.original['TuPian']).exists(), 'Previously shared files must remain available')

    def test_text_only_json_and_multipart_keep_images_and_videos(self):
        for kwargs in ({'json': {'copy': "O'Brien 的分享"}}, {'data': {'copy': '新文案'}}):
            response = self.client.put(self.url, **kwargs)
            self.assertEqual(response.status_code, 200)
            row = self.harness.row()
            self.assertEqual(row['TuPian'], self.original['TuPian'])
            self.assertEqual(row['ShiPin'], self.original['ShiPin'])
            self.assertEqual(row['WenAn'], next(iter(kwargs.values()))['copy'])

    def test_combined_update_and_explicit_text_clear(self):
        response = self.client.put(self.url, data={'copy': '图片说明', 'images': (BytesIO(b'image'), 'photo.jpg')})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.harness.row()['WenAn'], '图片说明')
        images = self.harness.row()['TuPian']
        self.assertEqual(self.client.put(self.url, json={'copy': ''}).status_code, 200)
        self.assertIsNone(self.harness.row()['WenAn'])
        self.assertEqual(self.harness.row()['TuPian'], images)

    def test_empty_or_invalid_request_does_not_clear_existing_content(self):
        for payload in ({}, [], {'unrelated': 'value'}):
            self.assertEqual(self.client.put(self.url, json=payload).status_code, 400)
            self.assertEqual(self.harness.row(), self.original)
        response = self.client.put(self.url, data={'images': [(BytesIO(b'valid'), 'photo.png'), (BytesIO(b'invalid'), 'script.svg')]})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.harness.row(), self.original)
        self.assertEqual([path.name for path in Path(self.harness.uploads.name).iterdir()], ['original.png'])

    def test_database_failure_removes_new_uploads_and_keeps_original(self):
        self.harness.fail_writes = True
        response = self.client.put(self.url, data={'copy': '新文案', 'images': (BytesIO(b'new'), 'new.png')})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.harness.row(), self.original)
        self.assertEqual([path.name for path in Path(self.harness.uploads.name).iterdir()], ['original.png'])

    def test_authorization_and_missing_item_reject_before_uploading(self):
        self.harness.can_edit = False
        self.assertEqual(self.client.put(self.url, data={'images': (BytesIO(b'new'), 'new.png')}).status_code, 403)
        self.harness.can_edit = True
        self.assertEqual(self.client.put(self.url.replace('/1', '/999'), data={'images': (BytesIO(b'new'), 'new.png')}).status_code, 404)
        with self.client.session_transaction() as current_session:
            current_session.clear()
        self.assertEqual(self.client.put(self.url, data={'images': (BytesIO(b'new'), 'new.png')}).status_code, 401)
        self.assertEqual(self.harness.row(), self.original)
        self.assertEqual([path.name for path in Path(self.harness.uploads.name).iterdir()], ['original.png'])

    def test_talk_image_edit_preserves_video_and_section(self):
        self.harness.db.execute("UPDATE chuangxinxing SET LeiXing = '创新星说'")
        response = self.client.put(self.url, data={'images': (BytesIO(b'new'), 'new.png')})
        self.assertEqual(response.json['section'], 'talk')
        self.assertEqual(self.harness.row()['ShiPin'], self.original['ShiPin'])
