"""Exercise real Flask handlers without writing business data, calling AI or sending Feishu cards."""

import io
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import quote

from flask import session

import app as portal
from shared_modules.reports import submission_status


KEY = "1234567890abcdef"


class ReportSubmitTest(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.tasks = []

        def fake_thread(*, target, daemon, args=()):
            return Mock(start=lambda: self.tasks.append(lambda: target(*args)))

        def relocate(path):
            if str(path).startswith("D:\\tuchuangai\\"):
                return str(self.root / Path(path).name)
            return str(path)

        self.store = Mock()
        self.store.lookup.return_value = []
        self.store.save_report.return_value = True
        self.stack.enter_context(patch.multiple(
            portal, _report_status=self.store, Thread=fake_thread, relocate_storage_path=relocate,
            _get_feishu_user_access_token=Mock(return_value="test"),
            _get_cloud_documents_agent=Mock(return_value=Mock()),
            _xiaotu_lookup_org_perf_context=Mock(return_value="KPI"),
            _xiaotu_generate_org_perf_contribution=Mock(return_value="项目贡献"),
            _xiaotu_read_report_memory_context=Mock(return_value="历史背景"),
            _xiaotu_update_report_memory=Mock(),
            _generate_ai_answer_with_doc=Mock(return_value="原有评价"),
            _xiaotu_send_report_notification=Mock(return_value=True),
            _xiaotu_pick_primary_department=Mock(return_value=("dep", "部门")),
            _xiaotu_get_department_leader_user_id=Mock(return_value="ou_leader"),
            _xiaotu_query_user_names_by_open_ids=Mock(return_value={"ou_b": "乙"}),
            _xiaotu_remember_report_owner_open_id=Mock(),
            _xiaotu_upsert_report_cache_notify=Mock(),
            _xiaotu_upsert_report_cache_draft=Mock(),
            _xiaotu_get_report_cache=Mock(return_value={}),
            _feishu_upload_image_by_path_safe=Mock(return_value="cover"),
            _ocr_images_bytes_with_ai=Mock(return_value="图片原文"),
            dui_db=Mock(), sf_db=Mock(side_effect=AssertionError("unexpected DB query")),
        ))
        for kind in ('uploaded', 'inline_html', 'remote_html'):
            name = f'_xiaotu_save_{kind}_images_and_ocr_safe'
            fn = getattr(portal, name)

            def wrapped(*args, fn=fn, **kwargs):
                kwargs.setdefault("root_base_dir", str(self.root / '报告图片'))
                return fn(*args, **kwargs)

            self.stack.enter_context(patch.object(portal, name, wrapped))

    def request(self, view, data=None, json=None, owner="ou_test"):
        body = dict(data=data, content_type='multipart/form-data') if data else dict(json=json)
        with portal.app.test_request_context('/test', method='POST', **body):
            session['feishu_user_id'] = owner
            session['feishu_user_name'] = '测试'
            response = portal.app.make_response(view.__wrapped__())
            return response.status_code, response.get_json()

    def submit(self, **overrides):
        form = dict(request_id=KEY, rich_content_html='<p>完成工作</p>', report_type='day')
        form.update(overrides)
        status, result = self.request(portal.api_xiaotu_report_submit, data=form)
        self.assertEqual(status, 200, result)
        return result['data']

    def test_ocr_does_not_block_receipt_and_reaches_both_workers(self):
        receipt = self.submit(images=(io.BytesIO(b'png'), 'test.png'),
                              rich_content_html='<p>工作</p><img src="about:blank" data-local-image="1">')
        self.assertEqual(receipt['stage'], 'ocr')
        self.assertEqual(Path(receipt['image_paths'][0]).read_bytes(), b'png')
        self.assertNotIn("about:blank", self.store.save_report.call_args.args[2])
        portal._ocr_images_bytes_with_ai.assert_not_called()
        portal._feishu_upload_image_by_path_safe.assert_not_called()
        portal._xiaotu_send_report_notification.assert_not_called()
        self.tasks.pop(0)()
        self.tasks.pop(0)()
        portal._ocr_images_bytes_with_ai.assert_called_once_with([(b'png', 'image/png')])
        self.assertEqual(portal.dui_db.call_args_list[0].kwargs['params'][0], '图片原文')
        source = portal._generate_ai_answer_with_doc.call_args.kwargs['doc_text']
        self.assertIn("历史背景", source)
        self.assertIn("图片原文", source)
        self.assertIn("图片原文", portal._xiaotu_update_report_memory.call_args.kwargs['report_material'])
        self.assertIn("图片原文", portal._xiaotu_generate_org_perf_contribution.call_args.args[2])
        calls = portal._xiaotu_send_report_notification.call_args_list
        self.assertEqual([c.args[0] for c in calls], ['ou_test', 'ou_leader'])
        self.assertEqual(calls[0].args[4], "原有评价\n\n组织绩效贡献：项目贡献")
        self.assertEqual(calls[0].kwargs['image_key'], "cover")
        self.assertEqual([c.args[2] for c in self.store.set_stage.call_args_list],
                         ['analyzing', 'notifying', 'sent'])

    def test_real_worker_can_still_be_waiting_for_ocr_after_response(self):
        started, release = threading.Event(), threading.Event()
        workers = []

        def worker(**kwargs):
            thread = threading.Thread(**kwargs)
            workers.append(thread)
            return thread

        def slow_ocr(images):
            started.set()
            release.wait(4)
            return '识别完成'

        portal._ocr_images_bytes_with_ai.side_effect = slow_ocr
        with patch.object(portal, 'Thread', worker):
            try:
                receipt = self.submit(images=(io.BytesIO(b'png'), 'slow.png'))
                self.assertEqual(receipt['stage'], 'ocr')
                self.assertTrue(started.wait(2))
                self.assertTrue(workers[0].is_alive())
                portal._generate_ai_answer_with_doc.assert_not_called()
                portal._xiaotu_send_report_notification.assert_not_called()
            finally:
                release.set()
                for thread in workers:
                    thread.join(5)
        self.assertFalse(any(thread.is_alive() for thread in workers))
        self.assertIn('识别完成', portal._generate_ai_answer_with_doc.call_args.kwargs['doc_text'])
        self.assertEqual(self.store.set_stage.call_args.args[2], 'sent')

    def test_retry_only_sends_to_failed_selected_recipient(self):
        send = portal._xiaotu_send_report_notification
        send.side_effect = [True, False, True]
        self.submit(notify_open_ids='["ou_b","ou_test","ou_b"]', notify_mode='selected_only')
        self.tasks.pop(0)()
        self.assertEqual([c.args[0] for c in send.call_args_list], ['ou_test', 'ou_b'])
        portal._xiaotu_pick_primary_department.assert_not_called()
        args = self.store.set_stage.call_args.args
        self.assertEqual(args[2], 'notify_failed')
        self.assertEqual(args[3]['targets'], ['ou_b'])
        self.store.claim_retry.side_effect = [args[3], None]
        for expected in (200, 409):
            code, _ = self.request(portal.api_xiaotu_report_submission_status,
                                   json={'request_id': KEY, 'retry': True, 'targets': ['ou_other']})
            self.assertEqual(code, expected)
        self.tasks.pop()()
        self.assertEqual(send.call_args_list[1], send.call_args_list[2])
        self.assertEqual(self.store.set_stage.call_args.args[2], 'sent')
        portal._generate_ai_answer_with_doc.assert_called_once()

    def test_weekly_keeps_default_and_explicit_recipient_modes(self):
        self.submit(report_type='week', notify_open_ids='["ou_b"]', notify_mode='selected_plus_default')
        while self.tasks:
            self.tasks.pop(0)()
        portal._xiaotu_read_report_memory_context.assert_not_called()
        portal._xiaotu_update_report_memory.assert_not_called()
        portal._xiaotu_generate_org_perf_contribution.assert_not_called()
        self.assertEqual([c.args[0] for c in portal._xiaotu_send_report_notification.call_args_list],
                         ['ou_test', 'ou_b', 'ou_leader'])

    def test_retry_after_timeout_or_concurrent_insert_starts_no_workers(self):
        receipt = dict(report_id='existing', request_id=KEY)
        self.store.lookup.side_effect = [[receipt], [], [receipt]]
        self.store.save_report.return_value = False
        self.assertTrue(self.submit(edit_wendangid='existing')['duplicate'])
        self.assertTrue(self.submit()['duplicate'])
        self.store.save_report.assert_called_once()
        self.assertFalse(self.tasks)
        portal._xiaotu_upsert_report_cache_notify.assert_not_called()

    def test_failed_evaluation_is_visible_and_does_not_send(self):
        portal._generate_ai_answer_with_doc.side_effect = RuntimeError('test')
        self.submit()
        self.tasks.pop(0)()
        self.assertEqual(self.store.set_stage.call_args.args[2], 'analysis_failed')
        portal._xiaotu_send_report_notification.assert_not_called()

    def test_draft_skips_ocr_then_submission_uses_saved_image(self):
        status, data = self.request(portal.api_xiaotu_report_draft, data={
            'rich_content_html': '<img src="about:blank" data-local-image="1">',
            'images': (io.BytesIO(b'cached'), 'image.png')})
        self.assertEqual(status, 200, data)
        _, html, paths = portal._xiaotu_upsert_report_cache_draft.call_args.args
        self.assertNotIn("about:blank", html)
        self.assertEqual(len(paths), 1)
        portal._ocr_images_bytes_with_ai.assert_not_called()
        result = self.submit(rich_content_html=f'<img src="/api/xiaotu/report_image?path={quote(paths[0])}">')
        self.assertEqual(result['image_count'], 1)
        self.assertNotEqual(paths[0], result['image_paths'][0])
        self.tasks.pop(0)()
        portal._ocr_images_bytes_with_ai.assert_called_once_with([(b'cached', 'image/png')])

    def test_edit_preserves_original_report_and_its_images(self):
        image = self.root / "报告图片" / "upload_existing" / "1.png"
        image.parent.mkdir(parents=True)
        image.write_bytes(b"original")
        row = dict(xingming='测试', riqi='2026-01-15 08:15:00', tupianlujin=str(image))
        with patch.object(portal, '_xiaotu_get_report_edit_ready_session', return_value={'ready': True}), \
             patch.object(portal, '_xiaotu_get_report_row', return_value=row):
            result = self.submit(edit_wendangid="manual__1234",
                rich_content_html=f'<p>更新</p><img src="/api/xiaotu/report_image?path={quote(str(image))}">')
        self.assertEqual(result['report_id'], "manual__1234")
        self.assertEqual(result['image_count'], 1)
        self.assertIn("2026-01-15 08:15:00", self.store.save_report.call_args.args[2])
        self.assertTrue(self.store.save_report.call_args.args[3])
        self.tasks.pop(0)()
        portal._ocr_images_bytes_with_ai.assert_called_once_with([(b'original', 'image/png')])

    def test_cloud_and_uploaded_images_keep_original_ocr_order(self):
        agent = portal._get_cloud_documents_agent.return_value
        agent.fetch_document_text.return_value = ("正文", "")
        agent.resolve_url_to_doc.return_value = ("test_token", "docx", "")
        agent.download_media_bytes.return_value = (b'doc', 'image/png', '')
        portal._ocr_images_bytes_with_ai.side_effect = ["文档图片", "上传图片"]
        with patch.object(portal, '_xiaotu_pick_doc_for_request', return_value={'url': 'https://example.invalid/docx/test'}), \
             patch.object(portal, '_xiaotu_extract_doc_token', return_value='test_token'), \
             patch.object(portal, '_xiaotu_slice_daily_doc_content', return_value=('正文', ['a'], {})):
            result = self.submit(doc_url="https://example.invalid/docx/test", images=(io.BytesIO(b'file'), 'image.png'))
        self.assertEqual(result["image_count"], 2)
        portal._ocr_images_bytes_with_ai.assert_not_called()
        self.tasks.pop(0)()
        self.assertIn("文档图片\n\n上传图片", portal._generate_ai_answer_with_doc.call_args.kwargs['doc_text'])
        portal._feishu_upload_image_by_path_safe.assert_called_once_with(result['image_paths'][0])

    def test_bad_attachment_preserves_draft(self):
        code, _ = self.request(portal.api_xiaotu_report_submit, data={
            'images': (io.BytesIO(b''), 'empty.png'), 'request_id': KEY})
        self.assertGreaterEqual(code, 400)
        self.store.save_report.assert_not_called()
        portal._xiaotu_upsert_report_cache_notify.assert_not_called()

    def test_status_scoped_to_session_and_validates_input(self):
        view = portal.api_xiaotu_report_submission_status
        self.assertEqual(self.request(view, json={'report_ids': ['a']}, owner='')[0], 401)
        self.assertEqual(self.request(view, json={'report_ids': ['a'] * 101})[0], 400)
        self.assertEqual(self.request(view, json={'report_ids': ['a'], 'owner': 'other'})[0], 200)
        self.store.lookup.assert_called_once_with('ou_test', request_id='', report_ids=['a'])


class ReceiptStoreTest(unittest.TestCase):
    def test_one_feishu_name_lookup_per_request_and_one_draft_clear(self):
        with portal.app.test_request_context('/test'), \
             patch.object(portal._report_notify_directory, '_xiaotu_query_user_names_by_open_ids',
                          return_value={'ou_b': '乙'}) as names, patch.object(portal, 'dui_db') as write:
            self.assertEqual(portal._xiaotu_resolve_notify_names(['ou_b']), ['乙'])
            portal._xiaotu_upsert_report_cache_notify('测试', ['ou_b'], [], '18:00', clear_draft=True)
            names.assert_called_once()
            write.assert_called_once()
            self.assertEqual(write.call_args.args[0].count("HuanCunWenBen=N''"), 2)
            portal._xiaotu_upsert_report_cache_notify('测试', ['ou_b'], [], '18:00')
            self.assertNotIn("HuanCunWenBen=N''", write.call_args.args[0])

    @patch.object(submission_status, 'ensure_schema')
    @patch.object(submission_status.pytds, 'connect')
    def test_receipt_and_report_rollback_together(self, connect, _schema):
        conn = connect.return_value
        cur = conn.cursor.return_value
        cur.fetchone.return_value = None
        cur.execute.side_effect = [None, None, RuntimeError('report insert')]
        with self.assertRaisesRegex(RuntimeError, 'report insert'):
            submission_status.save_report('ou_user', dict(request_id=KEY, report_id='rid', report_kind='日报',
                submitted_at='2026-12-26 12:00:00', image_count=0, stage='analyzing'), 'INSERT report', False)
        conn.commit.assert_not_called()
        conn.rollback.assert_called_once()
        conn.close.assert_called_once()
