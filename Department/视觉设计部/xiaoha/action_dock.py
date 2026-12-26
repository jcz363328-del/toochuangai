"""Shared full-width footer for image workbench parameters and actions."""

ACTION_DOCK_CSS = """
<style>
:is(.st-key-workbench_action_dock.st-key-workbench_action_dock, .st-key-fusion_action_dock.st-key-fusion_action_dock, .st-key-qa_chat_composer.st-key-qa_chat_composer) {
    position:fixed!important;transform:none!important;
    inset:auto 0 0 var(--xiaoha-dock-left, 0px)!important;
    width:auto!important;max-width:none!important;
    max-height:42dvh;overflow-y:auto;
    z-index:1000!important;margin:0!important;
    padding:12px 20px max(12px, env(safe-area-inset-bottom))!important;
    background:rgba(12,20,40,.98)!important;
    border:0!important;border-top:1px solid #3c4169!important;border-radius:0!important;
    box-shadow:0 -8px 24px #0003;
}
.st-key-workbench_parameters, .st-key-workbench_actions {min-width:0!important;flex:0 1 auto!important;height:auto!important;}
.st-key-workbench_action_dock > [data-testid="stLayoutWrapper"]:has(> .st-key-workbench_parameters) {flex:1 1 360px!important;min-width:0!important;}
.st-key-workbench_action_dock > [data-testid="stLayoutWrapper"]:has(> .st-key-workbench_actions) {flex:0 0 240px!important;max-width:100%!important;}
.st-key-qa_chat_composer.st-key-qa_chat_composer [data-testid="stHorizontalBlock"] {max-width:650px!important;}
.st-key-workbench_parameters [data-testid="stWidgetLabel"] p {font-size:12px!important;}
:root body:has(.st-key-workbench_action_dock, .st-key-fusion_action_dock, .st-key-qa_chat_composer) .block-container {
    padding-bottom:calc(var(--xiaoha-dock-height, 160px) + 24px)!important;
}
@media(max-width:767px) {
    :is(.st-key-workbench_action_dock.st-key-workbench_action_dock, .st-key-fusion_action_dock.st-key-fusion_action_dock, .st-key-qa_chat_composer.st-key-qa_chat_composer) {
        left:0!important;padding:10px 12px max(10px, env(safe-area-inset-bottom))!important;
    }
    .st-key-workbench_action_dock > [data-testid="stLayoutWrapper"]:has(> .st-key-workbench_parameters),
    .st-key-workbench_action_dock > [data-testid="stLayoutWrapper"]:has(> .st-key-workbench_actions) {flex:1 1 100%!important;width:100%!important;}
}
</style>
"""


def inject_action_dock_styles(st):
    st.markdown(ACTION_DOCK_CSS, unsafe_allow_html=True)
    import json
    from pathlib import Path
    import streamlit.components.v1 as components
    script = Path(__file__).with_name("action_dock_menu.js").read_text(encoding="utf-8")
    components.html('<script>const s=window.parent.document.createElement("script");'
                    + 's.textContent=' + json.dumps(script).replace('</', r'<\/')
                    + ';window.parent.document.head.appendChild(s);s.remove();</script>', height=0)


def create_action_dock(st, *, include_generation=True):
    """One full-width footer for generation parameters and actions on every tool."""
    with st.container(key="workbench_action_dock", border=True, horizontal=True,
                      vertical_alignment="bottom", gap="medium"):
        parameters = st.container(key="workbench_parameters", horizontal=True,
                                  vertical_alignment="bottom", gap="small")
        actions = st.container(key="workbench_actions", width=240)
    if include_generation:
        render_generation_parameters(st, parameters)
    return parameters, actions


def render_generation_parameters(st, parameters):
    from .generation_settings import IMAGE_MODELS, DEFAULT_IMAGE_MODEL, default_resolution, resolution_options
    feature_key = str(st.session_state.get("selected_feature_key") or "")
    if feature_key in {"image_resize", "image_smart_analysis", "jimeng_hd_upscale", "prepress_check"}:
        return
    choices = st.session_state.setdefault("generation_choices", {})
    saved = choices.get(feature_key, {})
    model_key = "generation_model_" + feature_key
    if st.session_state.get(model_key) not in IMAGE_MODELS:
        previous = saved.get("model", DEFAULT_IMAGE_MODEL)
        st.session_state[model_key] = previous if previous in IMAGE_MODELS else DEFAULT_IMAGE_MODEL
    model = parameters.selectbox("模型", list(IMAGE_MODELS), format_func=IMAGE_MODELS.get, key=model_key, width=240)
    options = resolution_options(model)
    size_key = "generation_resolution_" + feature_key
    if st.session_state.get(size_key) not in options:
        previous_size = saved.get("resolution")
        st.session_state[size_key] = previous_size if previous_size in options else default_resolution(feature_key, model)
    resolution = parameters.selectbox("分辨率", options, key=size_key, width=130,
        help="GPT 档位预设：1K 为 1024×1024，2K 为 2048×2048，4K 方图为 2880×2880；16:9 的 4K 为 3840×2160。" if model.startswith("gpt-image-") else None)
    choices[feature_key] = {"model": model, "resolution": resolution}
