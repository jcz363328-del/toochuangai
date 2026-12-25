from io import BytesIO
import hashlib
import json
from threading import Barrier
from unittest.mock import Mock, patch

import pytest
from PIL import Image

from test_research_agent import knowledge, web_client
from test_research_access import login_group
from Department.流程与AI部 import research_agent as routes
from Department.流程与AI部.research_access import ResearchAccess
from Department.流程与AI部.research_feishu import FeishuResearchReader, SourceError
from Department.流程与AI部.research_media import Presentation, image_info, safe_link


def png(color='red'):
    stream = BytesIO()
    Image.new('RGB', (4, 3), color).save(stream, format='PNG')
    return stream.getvalue()


def media(blob=None):
    view = Presentation(Mock(download_image=Mock(return_value=blob or png())))
    image = view.image('filetoken123')
    return view.finish([{'kind': 'p', 'runs': [{'text': '<script>unsafe</script>', 'classes': '', 'href': ''}]},
                        image, {'kind': 'p', 'runs': [{'text': '图片后面的正文', 'classes': '', 'href': ''}]}], 'docx')


def save(store, source_id='first', metadata=None, content='胶水用户原话'):
    return store.save(source_id=source_id, title='图文资料', url='https://a.feishu.cn/docx/' + source_id,
                      content=content, metadata=metadata if metadata is not None else media())


def image_url(snapshot):
    image_id = snapshot['metadata']['presentation']['nodes'][1]['image_id']
    return f"/ai/user-research/sources/{snapshot['source_id']}/images/{snapshot['digest']}/{image_id}"


def test_exact_originals_dedup_versions_and_shared_deletion(knowledge):
    save(knowledge)
    first = knowledge.snapshot('first')
    ident = hashlib.sha256(png()).hexdigest()
    assert knowledge.image('first', first['digest'], ident)['data'] == png()
    save(knowledge, 'second')
    with knowledge.connect() as db:
        assert db.execute('SELECT count(*) FROM research_images').fetchone()[0] == 1
    save(knowledge, metadata=media(png('blue')))
    second = knowledge.snapshot('first')
    assert first['digest'] != second['digest']
    assert first['content'] == second['content']
    assert knowledge.image('first', first['digest'], ident)['data'] == png()
    assert knowledge.image('first', second['digest'], ident) is None
    assert knowledge.image('other', first['digest'], ident) is None
    knowledge.delete('first')
    with knowledge.connect() as db:
        assert db.execute('SELECT count(*) FROM research_images').fetchone()[0] == 1
    knowledge.delete('second')
    with knowledge.connect() as db:
        assert db.execute('SELECT count(*) FROM research_images').fetchone()[0] == 0


def test_layout_alone_creates_version_and_list_does_not_return_full_layout(knowledge):
    save(knowledge)
    first = knowledge.snapshot('first')
    updated = media()
    updated['presentation']['nodes'].reverse()
    save(knowledge, metadata=updated)
    assert knowledge.snapshot('first')['digest'] != first['digest']
    assert knowledge.snapshot('first', first['digest']) == first
    assert 'nodes' not in knowledge.sources()[0]['metadata']['presentation']
    exported = knowledge.export_archive()
    assert len(exported['sources'][0]['versions']) == 2
    assert '"_images"' not in json.dumps(exported)
    assert first['metadata']['content_sha256'] == hashlib.sha256(first['content'].encode()).hexdigest()


@pytest.mark.parametrize('failed', [True, False])
def test_partial_or_failed_sync_preserves_complete_original(knowledge, failed):
    save(knowledge)
    first = knowledge.snapshot('first')
    if failed:
        metadata = {'presentation_error': True, 'note': '图文结构暂未读取'}
    else:
        metadata = media()
        metadata['presentation']['missing_images'] = 1
    save(knowledge, metadata=metadata, content='新的文字')
    assert knowledge.snapshot('first') == first
    assert knowledge.sources()[0]['sync_status'] == 'unavailable'


def test_image_only_document_survives_failed_read_and_retirement(knowledge):
    save(knowledge, content='')
    original = knowledge.snapshot('first')
    assert original and not original['content']
    knowledge.save(source_id='first', title='图文资料', url='https://a.feishu.cn/docx/first', status='unavailable')
    knowledge.retire_missing('manual', [])
    assert knowledge.snapshot('first') == original
    assert knowledge.sources()[0]['status'] == 'ready'
    assert not knowledge.retrieve('红色图片')


def test_missing_original_rolls_back_entire_update(knowledge):
    save(knowledge)
    first = knowledge.snapshot('first')
    invalid = media(png('blue'))
    invalid['_images'] = []
    with pytest.raises(ValueError, match='尚未保存'):
        save(knowledge, metadata=invalid)
    assert knowledge.snapshot('first') == first
    invalid = media()
    invalid['_images'][0]['id'] = 'incorrect'
    with pytest.raises(ValueError, match='不匹配'):
        save(knowledge, metadata=invalid)


def test_original_route_checks_current_group_and_exact_version(web_client):
    web_client.application.add_url_rule('/dashboard', 'dashboard', lambda: 'dashboard')
    with web_client.application.app_context():
        store = routes.store()
        save(store)
        save(store, 'second')
        policy = ResearchAccess(store)
        policy.sync_groups([{'source_id': 'first', 'project_group': 'LKK'},
                            {'source_id': 'second', 'project_group': 'COMMON'}])
        snapshot = store.snapshot('first')
        url = image_url(snapshot)
        second_url = image_url(store.snapshot('second'))
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'ok')):
        login_group(web_client, 'LKK')
        result = web_client.get(url)
        assert result.status_code == 200 and result.data == png()
        assert result.mimetype == 'image/png'
        assert result.headers['Cache-Control'] == 'private, no-store'
        assert result.headers['X-Content-Type-Options'] == 'nosniff'
        assert 'attachment' in web_client.get(url + '?download=1').headers['Content-Disposition']
        assert web_client.get(url.replace(snapshot['digest'], '0' * 64)).status_code == 404
        login_group(web_client, 'TK')
        assert web_client.get(url).status_code == 404
        assert web_client.get(second_url).status_code == 200  # same blob, separately authorized source
        policy.sync_groups([{'source_id': 'first', 'project_group': 'COMMON'}])
        assert web_client.get(url).status_code == 200
        policy.sync_groups([{'source_id': 'first', 'project_group': 'LKK'}])
        assert web_client.get(url).status_code == 404  # old URLs cannot preserve old access
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(False, 'denied')):
        assert web_client.get(second_url).status_code == 302
    with web_client.session_transaction() as sess:
        sess.clear()
    assert web_client.get(second_url).status_code != 200


def test_original_page_renders_images_in_place_and_keeps_citation_anchor(web_client):
    with web_client.application.app_context():
        store = routes.store()
        save(store)
        snapshot = store.snapshot('first')
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'ok')):
        with patch.object(FeishuResearchReader, 'get', side_effect=AssertionError('Must not read Feishu')):
            response = web_client.get('/ai/user-research/sources/first')
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert '&lt;script&gt;unsafe&lt;/script&gt;' in html and '<script>unsafe</script>' not in html
    assert html.index('unsafe') < html.index('<img') < html.index('图片后面的正文')
    assert image_url(snapshot) in html
    assert 'id="passage-1"' in html and '<details class="archive-transcript">' in html
    assert 'filetoken123' not in html
    save(store, metadata=media(png('blue')))
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'ok')):
        old_html = web_client.get('/ai/user-research/sources/first?v='+snapshot['digest']).get_data(as_text=True)
    assert image_url(snapshot) in old_html and '查看最新存档' in old_html


def test_docx_structure_merged_table_grid_styles_and_missing_image():
    download = Mock(side_effect=[png(), SourceError('素材权限不足')])
    view = Presentation(Mock(download_image=download))
    blocks = [
        {'block_id': 'root', 'block_type': 1, 'children': ['h', 'grid', 'table', 'bad', 'o1', 'o2']},
        {'block_id': 'h', 'parent_id': 'root', 'block_type': 3, 'heading1': {'elements': [
            {'text_run': {'content': '标题', 'text_element_style': {'bold': True, 'link': {'url': 'javascript:alert(1)'}}}}]}},
        {'block_id': 'grid', 'parent_id': 'root', 'block_type': 24, 'children': ['column']},
        {'block_id': 'column', 'parent_id': 'grid', 'block_type': 25, 'grid_column': {'width_ratio': 42}, 'children': ['image']},
        {'block_id': 'image', 'parent_id': 'column', 'block_type': 27, 'image': {'token': 'validtoken', 'width': 210, 'align': 2}},
        {'block_id': 'table', 'parent_id': 'root', 'block_type': 31, 'children': ['c1', 'c2'], 'table': {'property': {
            'column_size': 2, 'column_width': [150, 250], 'header_row': True, 'merge_info': [{'col_span': 2, 'row_span': 1}, {}]}}},
        {'block_id': 'c1', 'parent_id': 'table', 'block_type': 32}, {'block_id': 'c2', 'parent_id': 'table', 'block_type': 32},
        {'block_id': 'bad', 'parent_id': 'root', 'block_type': 27, 'image': {'token': 'failedtoken'}},
        {'block_id': 'o1', 'parent_id': 'root', 'block_type': 13}, {'block_id': 'o2', 'parent_id': 'root', 'block_type': 13}]
    result = view.docx(blocks)
    nodes = result['presentation']['nodes']
    assert [n['kind'] for n in nodes] == ['h1', 'grid', 'table', 'missing-image', 'ordered', 'ordered']
    assert nodes[0]['runs'][0] == {'text': '标题', 'classes': 'bold', 'href': ''}
    assert nodes[1]['children'][0]['ratio'] == 42
    assert nodes[1]['children'][0]['children'][0]['align'] == 'center'
    assert nodes[2]['children'][0]['children'][0]['colspan'] == 2
    assert len(nodes[2]['children'][0]['children']) == 1
    assert [n['number'] for n in nodes[-2:]] == [1, 2]
    assert result['presentation']['image_count'] == 1 and result['presentation']['missing_images'] == 1


def test_questionnaire_images_stay_in_original_row_column_and_out_of_ai_text():
    reader = FeishuResearchReader(lambda: 'test')
    attachment = {'file_token': 'originaltoken', 'type': 'image/png', 'name': '实拍.png'}
    reader.pages = Mock(side_effect=[
        [{'table_id': 'tbl1', 'name': '问卷回答'}],
        [{'field_id': 'q', 'field_name': '偏好', 'type': 1}, {'field_id': 'pic', 'field_name': '产品实拍', 'type': 17},
         {'field_id': 'private', 'field_name': '收货地址图片', 'type': 17}],
        [{'record_id': 'rec1', 'fields': {'偏好': '自然', '产品实拍': [attachment], '收货地址图片': [attachment]}},
         {'record_id': 'rec2', 'fields': {'偏好': '柔软'}}]])
    reader.download_image = Mock(return_value=png())
    content, meta = reader.read_base('app1', 'https://a.feishu.cn/base/app1')
    rows = meta['presentation']['nodes'][0]['children']
    assert len(rows) == 3 and len(rows[0]['children']) == 3
    assert rows[1]['children'][2]['children'][0]['kind'] == 'image'
    assert rows[2]['children'][2]['children'] == []
    assert 'originaltoken' not in content and '产品实拍' not in content
    assert '自然' in content and '柔软' in content
    reader.download_image.assert_called_once_with('originaltoken', extra={
        'bitablePerm': {'tableId': 'tbl1', 'attachments': {'pic': {'rec1': ['originaltoken']}}}})


def test_table_images_download_in_bounded_batches_with_stable_positions():
    barrier = Barrier(4, timeout=5)
    colors = ['red', 'green', 'blue', 'yellow', 'black']
    blobs = [png(color) for color in colors]
    reader = FeishuResearchReader(lambda: 'test')
    progress = []
    reader.image_progress = lambda done, total: progress.append((done, total))

    def download(token, *, extra):
        index = int(token[-1])
        if index < 4:
            barrier.wait()
        else:
            assert progress[-1] == (4, 5)
        if index == 2:
            raise SourceError('附件不可读')
        return blobs[index]

    reader.download_image = download
    view = Presentation(reader)
    table = view.table({'table_id': 't'}, [{'field_id': 'p', 'field_name': '照片', 'type': 17}],
                       [{'record_id': str(i), 'fields': {'照片': [{'file_token': f'token{i}', 'name': '原图.png'}]}}
                        for i in range(5)], str)
    assert progress == [(0, 5), (4, 5), (5, 5)]
    pictures = [row['children'][1]['children'][0] for row in table['children'][1:]]
    assert pictures[2]['kind'] == 'missing-image'
    assert [pic.get('image_id') for pic in pictures] == [
        None if i == 2 else hashlib.sha256(blob).hexdigest() for i, blob in enumerate(blobs)]
    assert len(view.images) == 4 and len(view.failures) == 1


def test_download_uses_fixed_feishu_url_and_keeps_bytes():
    response = Mock(status_code=200, headers={'Content-Type': 'image/png'})
    response.iter_content.return_value = [png()[:10], png()[10:]]
    http = Mock(get=Mock(return_value=response))
    reader = FeishuResearchReader(lambda: 'test-only', http)
    assert reader.download_image('filetoken') == png()
    assert http.get.call_args.args[0] == 'https://open.feishu.cn/open-apis/drive/v1/medias/filetoken/download'
    assert http.get.call_args.kwargs['allow_redirects'] is False
    response.close.assert_called_once()
    with pytest.raises(ValueError):
        reader.download_image('../unsafe')
    assert http.get.call_count == 1
    with patch('Department.流程与AI部.research_feishu.MAX_IMAGE_BYTES', 5), pytest.raises(SourceError, match='30 MB'):
        reader.download_image('filetoken')
    assert response.close.call_count == 2


@pytest.mark.parametrize('url', ['javascript:alert(1)', 'data:image/png,a', 'https://user:pw@a.com', 'https://a.com/?access_token=secret'])
def test_unsafe_links_are_not_rendered(url):
    assert safe_link(url) == ''


def test_invalid_image_is_rejected_and_nonimage_attachment_not_downloaded():
    with pytest.raises(ValueError):
        image_info(b'<html>not an image</html>')
    download = Mock()
    view = Presentation(Mock(download_image=download))
    assert view.attachment({'name': 'report.pdf', 'type': 'application/pdf'}, 't', 'f', 'r')['kind'] == 'unsupported'
    download.assert_not_called()


def test_phone_mpo_preserves_original_jpeg_bytes():
    # A multi-picture JPEG fixture mirrors phone uploads without changing user images.
    stream = BytesIO()
    Image.new('RGB', (4, 3), 'red').save(stream, format='MPO', save_all=True,
                                       append_images=[Image.new('RGB', (4, 3), 'blue')])
    blob = stream.getvalue()
    info = image_info(blob)
    assert info['mime'] == 'image/jpeg' and info['displayable']
    assert info['id'] == hashlib.sha256(blob).hexdigest()
    archived = media(blob)
    assert archived['_images'][0]['data'] == blob
    assert archived['presentation']['nodes'][1]['height'] == 3


def test_tiff_original_saved_without_conversion_and_offered_as_download(web_client):
    stream = BytesIO()
    Image.new('RGB', (4, 3), 'red').save(stream, format='TIFF')
    blob = stream.getvalue()
    assert not image_info(blob)['displayable']
    with web_client.application.app_context():
        store = routes.store()
        save(store, metadata=media(blob))
        snapshot = store.snapshot('first')
    with patch.object(routes.permission_manager, 'check_user_permission', return_value=(True, 'ok')):
        response = web_client.get(image_url(snapshot))
        assert response.data == blob and 'attachment' in response.headers['Content-Disposition']
        html = web_client.get('/ai/user-research/sources/first').get_data(as_text=True)
        assert '此格式需下载后查看' in html and '<img' not in html
