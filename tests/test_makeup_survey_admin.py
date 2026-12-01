import unittest
from unittest.mock import patch

from flask import Flask
from Department.彩妆品类事业部 import cai_zhuang_diao_yan as survey


class MakeupSurveyAdminTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        survey.register_survey(self.app, lambda permission: lambda view: view)
        self.client = self.app.test_client()
        self.connection = patch.object(survey.pytds, 'connect').start()
        self.addCleanup(patch.stopall)
        self.cursor = self.connection.return_value.__enter__.return_value.cursor.return_value
        self.cursor.fetchall.return_value = [('missing-id', 'missing.json'), ('valid-id', 'valid.json')]

    def test_missing_file_does_not_hide_readable_answers(self):
        good = {'id': 'valid-id', 'submitted_at': '2026-12-01', 'layout': 'test'}
        with patch.object(survey, 'read_answer', side_effect=[FileNotFoundError(), good]):
            answers = survey.list_answers()
        self.assertEqual(len(answers), 2)
        self.assertIn('_load_error', answers[0])
        self.assertEqual(answers[1], good)

    def test_admin_renders_missing_record_without_edit_form(self):
        self.cursor.fetchall.return_value = [('missing-id', 'missing.json')]
        with patch.object(survey, 'read_answer', side_effect=FileNotFoundError()):
            response = self.client.get('/makeup-survey/admin')
        self.assertEqual(response.status_code, 200)
        self.assertIn('无法读取', response.get_data(as_text=True))
        self.assertNotIn('<form', response.get_data(as_text=True))

    def test_export_blocks_incomplete_results(self):
        with patch.object(survey, 'read_answer', side_effect=FileNotFoundError()), patch.object(survey, 'export_xlsx') as export:
            response = self.client.get('/makeup-survey/admin/export')
        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.json['success'])
        export.assert_not_called()
