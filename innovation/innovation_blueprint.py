from flask import Blueprint
import sys
import os

# 添加innovation目录到Python路径
innovation_path = os.path.dirname(__file__)
if innovation_path not in sys.path:
    sys.path.insert(0, innovation_path)

# 导入创新系统的所有函数
from innovation.web_app import (
    reward_access_context, index, submit, dashboard, points, new_year_rewards, points_leaderboard, excellent_cases, manage, manage_demo,
    submit_innovation, get_innovations, transfer_innovation,
    request_help, get_flow_details, get_project_departments,
    handle_innovation, update_committee_score, submit_to_meeting, update_user_points_summary,
    batch_update_all_users_points, get_user_points,
    get_rewards, exchange_reward, get_point_records,
    export_innovations, get_statistics, add_reward,
    upload_reward_image, update_reward, delete_reward,
    add_reward_with_image, uploaded_file, reward_image,
    get_dashboard_data, get_innovation_compare, search_innovation_compare, export_statistics, toggle_favorite,
    add_favorite_category, innovation_react, innovation_update_comment, innovation_get_react_stats, like_image_file,
    add_innovation_star_content, delete_innovation_star_content, edit_innovation_star_content,
    innovation_star_media_file, save_chuangxinxing_proposal_note,
    innovation_meeting_draw_state, innovation_meeting_draw, innovation_meeting_new_round,
    innovation_meeting_cancel_draw
)
from innovation.leaderboard import EMBLEM_TIERS
from innovation.participant_avatars import participant_avatars, participant_emblems
from innovation.participant_contact import participant_contact, participant_schedule
from innovation.specials import (
    specials_page, special_detail_page,
    get_specials, get_special_detail,
    create_special, update_special, publish_special, close_special, delete_special,
    submit_special_idea, review_special_idea,
    adopt_special_idea, reject_special_idea,
)
from innovation.voice_assistant import voice_config, voice_transcribe, voice_draft
from innovation.feishu_voice import voice_feishu_config, voice_feishu_diagnostic

# 创建创新系统蓝图，指定模板和静态文件路径
innovation_bp = Blueprint('innovation', __name__, 
                         url_prefix='/innovation',
                         template_folder='templates',
                         static_folder='static')

innovation_bp.context_processor(reward_access_context)
innovation_bp.context_processor(lambda: {'emblem_tiers': EMBLEM_TIERS})
innovation_bp.add_url_rule('/api/participant-avatars', view_func=participant_avatars, methods=['POST'])
innovation_bp.add_url_rule('/api/participant-emblems', view_func=participant_emblems, methods=['POST'])
innovation_bp.add_url_rule('/api/participant-contact', view_func=participant_contact, methods=['POST'])
innovation_bp.add_url_rule('/api/participant-schedule', view_func=participant_schedule, methods=['POST'])

innovation_bp.add_url_rule('/api/voice/config', 'voice_config', voice_config, methods=['GET'])
innovation_bp.add_url_rule('/api/voice/transcribe', 'voice_transcribe', voice_transcribe, methods=['POST'])
innovation_bp.add_url_rule('/api/voice/draft', 'voice_draft', voice_draft, methods=['POST'])
innovation_bp.add_url_rule('/api/voice/feishu-config', 'voice_feishu_config', voice_feishu_config, methods=['POST'])
innovation_bp.add_url_rule('/api/voice/feishu-diagnostic', 'voice_feishu_diagnostic', voice_feishu_diagnostic, methods=['POST'])

# 将创新系统的所有路由添加到蓝图中
@innovation_bp.route('/mobile')
@innovation_bp.route('/')
def innovation_index():
    """创新系统首页"""
    return index()

@innovation_bp.route('/submit')
def innovation_submit():
    """提交页面"""
    return submit()

@innovation_bp.route('/dashboard')
def innovation_dashboard():
    """仪表板页面"""
    return dashboard()

@innovation_bp.route('/points')
def innovation_points():
    """积分页面"""
    return points()

@innovation_bp.route('/new-year')
def innovation_new_year():
    return new_year_rewards()

@innovation_bp.route('/leaderboard')
def innovation_leaderboard():
    return points_leaderboard()


@innovation_bp.route('/excellent_cases')
def innovation_excellent_cases():
    """优秀案例页面"""
    return excellent_cases()

@innovation_bp.route('/manage/mobile')
@innovation_bp.route('/manage')
def innovation_manage():
    """管理页面"""
    return manage()


@innovation_bp.route('/manage/demo')
def innovation_manage_demo():
    """创新管理新版界面预览。"""
    return manage_demo()


@innovation_bp.route('/specials')
def innovation_specials():
    """创新专项列表。"""
    return specials_page()


@innovation_bp.route('/specials/<int:special_id>')
def innovation_special_detail(special_id):
    """创新专项详情。"""
    return special_detail_page(special_id)

@innovation_bp.route('/manage1')
def innovation_manage1():
    """管理页面 - 简化版"""
    from flask import render_template
    return render_template('manage1.html')

# API路由
@innovation_bp.route('/api/submit_innovation', methods=['POST'])
def innovation_submit_innovation():
    """提交创新项目API"""
    return submit_innovation()


@innovation_bp.route('/api/specials', methods=['GET'])
def innovation_get_specials():
    return get_specials()


@innovation_bp.route('/api/specials', methods=['POST'])
def innovation_create_special():
    return create_special()


@innovation_bp.route('/api/specials/<int:special_id>', methods=['GET'])
def innovation_get_special_detail(special_id):
    return get_special_detail(special_id)


@innovation_bp.route('/api/specials/<int:special_id>', methods=['DELETE'])
def innovation_delete_special(special_id):
    return delete_special(special_id)


@innovation_bp.route('/api/specials/<int:special_id>', methods=['PUT'])
def innovation_update_special(special_id):
    return update_special(special_id)


@innovation_bp.route('/api/specials/<int:special_id>/publish', methods=['POST'])
def innovation_publish_special(special_id):
    return publish_special(special_id)


@innovation_bp.route('/api/specials/<int:special_id>/close', methods=['POST'])
def innovation_close_special(special_id):
    return close_special(special_id)


@innovation_bp.route('/api/specials/<int:special_id>/ideas', methods=['POST'])
def innovation_submit_special_idea(special_id):
    return submit_special_idea(special_id)


@innovation_bp.route('/api/specials/<int:special_id>/ideas/<int:idea_id>/review', methods=['PUT'])
def innovation_review_special_idea(special_id, idea_id):
    return review_special_idea(special_id, idea_id)


@innovation_bp.route('/api/specials/<int:special_id>/ideas/<int:idea_id>/adopt', methods=['POST'])
def innovation_adopt_special_idea(special_id, idea_id):
    return adopt_special_idea(special_id, idea_id)


@innovation_bp.route('/api/specials/<int:special_id>/ideas/<int:idea_id>/reject', methods=['POST'])
def innovation_reject_special_idea(special_id, idea_id):
    return reject_special_idea(special_id, idea_id)


@innovation_bp.route('/api/innovation_star_content', methods=['POST'])
def innovation_add_star_content():
    """添加创新星享/创新星说内容。"""
    return add_innovation_star_content()


@innovation_bp.route('/api/innovation_star_content/<int:item_id>', methods=['DELETE'])
def innovation_delete_star_content(item_id):
    """删除创新星享/创新星说内容。"""
    return delete_innovation_star_content(item_id)


@innovation_bp.route('/api/innovation_star_content/<int:item_id>', methods=['PUT'])
def innovation_edit_star_content(item_id):
    """编辑创新星享/创新星说文字。"""
    return edit_innovation_star_content(item_id)


@innovation_bp.route('/api/chuangxinxing/proposal-note', methods=['POST'])
def innovation_save_chuangxinxing_proposal_note():
    """添加、编辑或清空创新星鉴提案描述。"""
    return save_chuangxinxing_proposal_note()


@innovation_bp.route('/api/meeting_draw/state', methods=['GET'])
def innovation_get_meeting_draw_state():
    """读取两个创新会议各自的当前轮次和候选部门。"""
    return innovation_meeting_draw_state()


@innovation_bp.route('/api/meeting_draw/draw', methods=['POST'])
def innovation_run_meeting_draw():
    """为指定创新会议随机抽取两个部门。"""
    return innovation_meeting_draw()


@innovation_bp.route('/api/meeting_draw/new_round', methods=['POST'])
def innovation_start_meeting_new_round():
    """仅重置指定会议的候选池。"""
    return innovation_meeting_new_round()


@innovation_bp.route('/api/meeting_draw/cancel', methods=['POST'])
def innovation_cancel_meeting_draw():
    """撤销指定会议本轮最近一次抽签。"""
    return innovation_meeting_cancel_draw()


@innovation_bp.route('/api/get_innovations', methods=['GET'])
def innovation_get_innovations():
    """获取创新项目列表API"""
    return get_innovations()

@innovation_bp.route('/api/transfer_innovation', methods=['POST'])
def innovation_transfer_innovation():
    """转移创新项目API"""
    return transfer_innovation()

@innovation_bp.route('/api/request_help', methods=['POST'])
def innovation_request_help():
    """请求帮助API"""
    return request_help()

@innovation_bp.route('/api/get_flow_details/<int:project_id>', methods=['GET'])
def innovation_get_flow_details(project_id):
    """获取流程详情API"""
    return get_flow_details(project_id)

@innovation_bp.route('/api/get_project_departments/<int:project_id>', methods=['GET'])
def innovation_get_project_departments(project_id):
    """获取项目部门API"""
    return get_project_departments(project_id)

@innovation_bp.route('/api/handle_innovation', methods=['POST'])
def innovation_handle_innovation():
    """处理创新项目API"""
    return handle_innovation()

@innovation_bp.route('/api/update_committee_score', methods=['POST'])
def innovation_update_committee_score():
    """更新委员会打分API"""
    return update_committee_score()

@innovation_bp.route('/api/submit_to_meeting', methods=['POST'])
def innovation_submit_to_meeting():
    """一键上会API"""
    return submit_to_meeting()

@innovation_bp.route('/api/update_user_points_summary', methods=['POST'])
def innovation_update_user_points_summary():
    """更新用户积分汇总API"""
    return update_user_points_summary()

@innovation_bp.route('/api/batch_update_all_users_points', methods=['POST'])
def innovation_batch_update_all_users_points():
    """批量更新所有用户积分API"""
    return batch_update_all_users_points()

@innovation_bp.route('/api/get_user_points', methods=['GET'])
def innovation_get_user_points():
    """获取用户积分API"""
    return get_user_points()

@innovation_bp.route('/api/get_rewards', methods=['GET'])
def innovation_get_rewards():
    """获取奖励列表API"""
    return get_rewards()

@innovation_bp.route('/api/exchange_reward', methods=['POST'])
def innovation_exchange_reward():
    """兑换奖励API"""
    return exchange_reward()

@innovation_bp.route('/api/get_point_records', methods=['GET'])
def innovation_get_point_records():
    """获取积分记录API"""
    return get_point_records()

@innovation_bp.route('/api/export_innovations', methods=['GET'])
def innovation_export_innovations():
    """导出创新项目API"""
    return export_innovations()

@innovation_bp.route('/api/get_statistics', methods=['GET'])
def innovation_get_statistics():
    """获取统计数据API"""
    return get_statistics()

@innovation_bp.route('/api/add_reward', methods=['POST'])
def innovation_add_reward():
    """添加奖励API"""
    return add_reward()

@innovation_bp.route('/api/upload_reward_image', methods=['POST'])
def innovation_upload_reward_image():
    """上传奖励图片API"""
    return upload_reward_image()

@innovation_bp.route('/api/update_reward', methods=['POST'])
def innovation_update_reward():
    """更新奖励API"""
    return update_reward()

@innovation_bp.route('/api/delete_reward', methods=['POST'])
def innovation_delete_reward():
    """删除奖励API"""
    return delete_reward()

@innovation_bp.route('/api/add_reward_with_image', methods=['POST'])
def innovation_add_reward_with_image():
    """添加带图片的奖励API"""
    return add_reward_with_image()

@innovation_bp.route('/uploads/<path:filename>')
def innovation_uploaded_file(filename):
    """上传文件访问"""
    return uploaded_file(filename)


@innovation_bp.route('/innovation_star_media/<path:filename>')
def innovation_star_media(filename):
    """创新星主场媒体访问。"""
    return innovation_star_media_file(filename)

@innovation_bp.route('/static/rewards/<filename>')
def innovation_reward_image(filename):
    """奖励图片访问"""
    return reward_image(filename)

@innovation_bp.route('/like_images/<path:filename>')
def innovation_like_image_file(filename):
    return like_image_file(filename)

@innovation_bp.route('/api/get_dashboard_data', methods=['GET'])
def innovation_get_dashboard_data():
    """获取仪表板数据API"""
    return get_dashboard_data()

innovation_bp.add_url_rule('/api/search_innovation_compare', view_func=search_innovation_compare, methods=['GET'])


@innovation_bp.route('/api/get_innovation_compare', methods=['GET'])
def innovation_get_innovation_compare():
    """获取相似提案对比数据API"""
    return get_innovation_compare()

@innovation_bp.route('/api/export_statistics', methods=['GET'])
def innovation_export_statistics():
    """导出统计数据API"""
    return export_statistics()

@innovation_bp.route('/api/react', methods=['POST'])
def innovation_bp_react():
    return innovation_react()

@innovation_bp.route('/api/react/comment', methods=['PUT'])
def innovation_bp_update_comment():
    return innovation_update_comment()

@innovation_bp.route('/api/react/stats', methods=['GET'])
def innovation_bp_get_react_stats():
    return innovation_get_react_stats()


@innovation_bp.route('/api/toggle_favorite', methods=['POST'])
def innovation_bp_toggle_favorite():
    return toggle_favorite()

@innovation_bp.route('/api/add_favorite_category', methods=['POST'])
def innovation_bp_add_favorite_category():
    return add_favorite_category()
