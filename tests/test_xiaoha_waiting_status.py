import unittest
from unittest.mock import Mock

from Department.视觉设计部.xiaoha.waiting_animation import waiting_status


class WaitingStatusTests(unittest.TestCase):
    def test_synchronous_wait_clears_after_success(self):
        st = Mock()
        with waiting_status(st, "正在分析"):
            st.empty.return_value.empty.assert_not_called()
        st.empty.return_value.empty.assert_called_once_with()

    def test_failed_work_clears_indicator_and_preserves_error(self):
        st = Mock()
        with self.assertRaisesRegex(ValueError, "原始错误"):
            with waiting_status(st, "正在分析"):
                raise ValueError("原始错误")
        st.empty.return_value.empty.assert_called_once_with()

    def test_status_text_is_escaped_and_announced(self):
        st = Mock()
        with waiting_status(st, "正在处理 <文件>"):
            markup = st.empty.return_value.markdown.call_args.args[0]
            self.assertIn("正在处理 &lt;文件&gt;", markup)
            self.assertNotIn("<文件>", markup)
            self.assertIn('role="status"', markup)
            self.assertIn('aria-live="polite"', markup)
