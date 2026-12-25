"""Open the dedicated A+ node canvas."""
FEATURE_KEY = "a_plus_canvas"


def render(api, feature, model, aspect_ratio):
    if api.st.button("历史记录", icon=":material/history:", key=f"workbench_history_{feature['key']}"):
        api.render_fusion_history_dialog(api.get_feature_by_key(api.MULTI_REFERENCE_COMPOSER_FEATURE_KEY))
    api.st.caption(
        "左侧的「卖点」「海报」「模特」「字体」可以同时使用。重复点击定位已有工具，双击工具卡片可放大，点卡片右上角的垃圾桶可单独删除。"
        "使用参考图反推时，每个节点放 1 张图片，可将输出的可编辑文案连入「文案组合生图」。"
    )
    api.render_replacement_infinite_canvas_feature(api.get_feature_by_key(FEATURE_KEY))
