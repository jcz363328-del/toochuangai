"""Layout for the layer workbench, scoped away from other image tools."""

WORKBENCH_CSS = """
<style>
.st-key-seedream_layers_workspace {container-type:inline-size;container-name:layer-workbench;}
.st-key-seedream_layers_workspace [data-testid="stColumn"] {min-width:0!important;}
.st-key-seedream_layers_workspace [data-testid="stColumn"]:has(.st-key-seedream_layers_source_panel) {flex:0 0 280px!important;width:280px!important;}
.st-key-seedream_layers_workspace [data-testid="stColumn"]:has(.st-key-seedream_layers_editor_panel) {flex:1 1 0!important;width:0!important;}
.st-key-seedream_layers_workspace [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-seedream_layers_source_panel) {gap:12px!important;}
.st-key-seedream_layers_source_panel.st-key-seedream_layers_source_panel {
    padding:18px!important;border:1px solid #28354e!important;border-radius:14px!important;
    background:rgba(13,23,42,.78)!important;gap:14px!important;
}
.st-key-seedream_layers_source_panel.st-key-seedream_layers_source_panel.st-key-seedream_layers_source_panel [data-testid="stFileUploaderDropzone"] {
    height:270px!important;min-height:270px!important;border-color:#394765!important;border-radius:10px!important;
}
body .st-key-seedream_layers_source_panel.st-key-seedream_layers_source_panel textarea {
    min-height:128px!important;height:128px!important;border-radius:10px!important;
}
.st-key-seedream_layers_source_panel [data-testid="stCaptionContainer"] p {font-size:11px!important;color:#8293b0!important;}
.st-key-seedream_layers_editor_panel {gap:12px!important;min-width:0!important;}
.st-key-seedream_layers_editor_panel iframe {display:block;}
.st-key-seedream_layers_source_panel [data-testid="stElementContainer"]:has(.layer-section-label) {min-height:24px!important;}
.st-key-seedream_layers_export_bar [data-testid="stElementContainer"]:has(.layer-project-heading) {min-height:40px!important;}
.layer-project-heading {display:flex;flex-direction:column;gap:5px;line-height:1.4;}
.layer-project-heading strong {font-size:15px;font-weight:600;color:#e0e8f7;}
.layer-project-heading span {font-size:11px;color:#91a2bf;}
.st-key-seedream_layers_export_bar {gap:8px!important;}
.st-key-seedream_layers_export_bar [data-testid="stMarkdownContainer"] p {margin:0!important;font-size:15px!important;font-weight:600!important;}
.st-key-seedream_layers_export_bar [data-testid="stCaptionContainer"] p {margin:2px 0 0!important;font-size:11px!important;color:#96a5bf!important;}
.st-key-seedream_layers_export_bar button {border-radius:9px!important;min-height:36px!important;padding:6px 14px!important;background:#18243b!important;border:1px solid #354362!important;}
.st-key-seedream_layers_export_bar button[kind="primary"] {background:#7756e8!important;border-color:#9271ef!important;color:white!important;}
.st-key-seedream_layers_workspace [data-testid="stExpander"] {border-color:#28354e!important;border-radius:10px!important;background:rgba(13,23,42,.55)!important;}
.layer-section-label {font-size:13px;font-weight:600;color:#dbe4f5;letter-spacing:.3px;margin-bottom:0;}
.layer-section-note {font-size:11px;color:#8493b0;line-height:1.7;margin:4px 0 0;}
.layer-empty {height:560px;border:1px solid #28354e;border-radius:14px;background:#0a1425;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;color:#dce5f6;padding:30px;}
.layer-empty-icon {width:58px;height:58px;display:grid;place-items:center;color:#a990ff;background:#211d3e;border:1px solid #44356f;border-radius:16px;margin-bottom:18px;font-size:29px;}
.layer-empty strong {font-size:17px;font-weight:600;}
.layer-empty p {font-size:13px;color:#8a9bb8;line-height:1.9;max-width:300px;margin-top:10px;}
@container layer-workbench (min-width:851px) {
    /* Header and materials sit outside the shared-height source/canvas row. */
    .st-key-seedream_layers_workspace .st-key-seedream_layers_export_bar,
    .st-key-seedream_layers_workspace .st-key-seedream_layers_materials {margin-left:292px!important;width:calc(100% - 292px)!important;}
    /* Stretch through Streamlit's container wrapper to match the canvas frame. */
    .st-key-seedream_layers_workspace [data-testid="stLayoutWrapper"]:has(> .st-key-seedream_layers_source_panel) {flex:1 1 auto!important;}
    .st-key-seedream_layers_source_panel > .st-key-seedream_layers_prompt {flex:1 1 auto!important;display:flex!important;}
    .st-key-seedream_layers_prompt [data-testid="stTextArea"] {flex:1 1 auto!important;}
    .st-key-seedream_layers_prompt [data-testid="stTextAreaRootElement"] {flex:1 1 auto!important;display:flex!important;}
    body .st-key-seedream_layers_source_panel.st-key-seedream_layers_source_panel textarea {height:auto!important;min-height:96px!important;resize:none;}
}
@container layer-workbench (max-width:850px) {
    .st-key-seedream_layers_workspace [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-seedream_layers_source_panel) {flex-direction:column!important;}
    .st-key-seedream_layers_workspace [data-testid="stColumn"]:is(:has(.st-key-seedream_layers_source_panel),:has(.st-key-seedream_layers_editor_panel)) {width:100%!important;flex:1 1 100%!important;}
    .st-key-seedream_layers_source_panel.st-key-seedream_layers_source_panel.st-key-seedream_layers_source_panel [data-testid="stFileUploaderDropzone"] {height:190px!important;min-height:190px!important;}
}
</style>
"""


def render_empty(st):
    st.markdown('''<div class="layer-empty"><div class="layer-empty-icon">▱</div>
<strong>将一张图片，变成可编辑的图层</strong>
<p>上传原图并开始拆分，或从历史记录打开已有项目。完成后可直接拖动、缩放和调整层级。</p></div>''', unsafe_allow_html=True)
