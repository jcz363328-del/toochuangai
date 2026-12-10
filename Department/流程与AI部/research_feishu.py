"""Read only the supplied research directory and its explicitly linked sources."""
from __future__ import annotations

import hashlib
import json
import re
import time
from urllib.parse import urlsplit, parse_qs

import requests

from .research_knowledge import DEFAULT_CATALOG, redact, safe_url
from .research_statistics import distribution, statistic_text
from .research_access import ResearchAccess, catalog_group
from .research_media import MAX_IMAGE_BYTES, Presentation

API = "https://open.feishu.cn/open-apis"
PRIVATE_FIELD = re.compile(r"邮箱|邮件地址|手机号|电话号码|收货地址|密码|提交人|创建人|修改人|姓名|联系人|email|e-mail|phone|address|password|full.?name|first.?name|last.?name|instagram|tiktok.?handle", re.I)


class SourceError(ValueError):
    pass


def feishu_location(url):
    url = safe_url(url)
    parsed = urlsplit(url)
    if not (parsed.hostname.endswith(".feishu.cn") or parsed.hostname.endswith(".larksuite.com")):
        raise SourceError("该链接不是飞书资料链接，可通过上传文件或粘贴正文补充")
    match = re.fullmatch(r"/(wiki|docx|base|sheets)/([A-Za-z0-9]+)(?:/)?", parsed.path)
    if not match:
        raise SourceError("该链接是填写表单或不支持的分享链接，请改用问卷结果表、文档或知识库链接")
    return match.group(1), match.group(2)


def field_text(value):
    if value is None:
        return ""
    if isinstance(value, dict):
        # Never ingest URL captions: they may carry access credentials rather than evidence.
        if "link" in value:
            return str(value.get("link") or "")
        if "text" in value:
            return str(value["text"])
        if "name" in value:
            return str(value["name"])
        return ""
    if isinstance(value, list):
        return "；".join(filter(None, (field_text(v) for v in value)))
    return str(value)


class FeishuResearchReader:
    def __init__(self, token_getter, http=None):
        self.token_getter = token_getter
        self._token, self._token_at = "", 0.0
        self.http = http or requests.Session()
        if http is None:
            self.http.trust_env = False

    def get(self, path, params=None):
        if not self._token or time.monotonic() - self._token_at > 60:
            self._token = self.token_getter()
            self._token_at = time.monotonic()
        token = self._token
        if not token:
            raise SourceError("飞书应用凭证不可用，请联系 AI 部检查配置")
        for attempt in range(3):
            try:
                response = self.http.get(API + path, params=params,
                                         headers={"Authorization": "Bearer " + token}, timeout=(8, 25))
                data = response.json()
            except (requests.RequestException, ValueError):
                raise SourceError("飞书读取超时或响应异常，请稍后重新同步") from None
            code = data.get("code", -1)
            if response.status_code == 429 or code in {99991400, 99991401}:
                time.sleep(attempt + 1)
                continue
            if response.status_code != 200 or code != 0:
                raise SourceError(f"飞书读取失败（{code}）。请确认已将图创 AI 应用加入该资料的可阅读协作者，并开通对应只读权限")
            return data.get("data") or {}
        raise SourceError("飞书请求频繁，请稍后重新同步")

    def pages(self, path, *, limit=20000, params=None):
        result, page_token, seen = [], "", set()
        while True:
            query = {"page_size": 100, **(params or {})}
            if page_token:
                query["page_token"] = page_token
            data = self.get(path, query)
            result.extend(data.get("items") or [])
            if len(result) > limit:
                raise SourceError(f"资料超过单次 {limit} 条上限，请拆分后导入；未将部分结果当成完整统计")
            if not data.get("has_more"):
                return result
            page_token = data.get("page_token")
            if not page_token or page_token in seen:
                raise SourceError("飞书分页未完整返回，请重新同步")
            seen.add(page_token)

    def download_image(self, token, *, extra=None):
        if not re.fullmatch(r"[A-Za-z0-9_-]{5,200}", token):
            raise SourceError("图片标识无效")
        if not self._token or time.monotonic() - self._token_at > 60:
            self._token, self._token_at = self.token_getter(), time.monotonic()
        if not self._token:
            raise SourceError("飞书应用凭证不可用，图片未保存")
        for attempt in range(3):
            try:
                response = self.http.get(API + f"/drive/v1/medias/{token}/download",
                    headers={"Authorization": "Bearer " + self._token},
                    params={"extra": json.dumps(extra, ensure_ascii=False)} if extra else None,
                    timeout=(8, 30), stream=True, allow_redirects=False)
                try:
                    if response.status_code == 429:
                        time.sleep(attempt + 1)
                        continue
                    if response.status_code != 200:
                        raise SourceError(f"图片读取失败（HTTP {response.status_code}），请检查素材下载权限")
                    chunks, total = [], 0
                    for chunk in response.iter_content(64 * 1024):
                        total += len(chunk)
                        if total > MAX_IMAGE_BYTES:
                            raise SourceError("原图超过 30 MB，未保存")
                        chunks.append(chunk)
                    blob = b"".join(chunks)
                    if "application/json" in response.headers.get("Content-Type", ""):
                        code = json.loads(blob).get("code", -1)
                        if code in {99991400, 99991401}:
                            time.sleep(attempt + 1)
                            continue
                        raise SourceError(f"图片读取失败（{code}），请检查素材下载权限")
                    return blob
                finally:
                    response.close()
            except requests.RequestException:
                raise SourceError("图片读取超时，请稍后重新同步") from None
        raise SourceError("图片读取请求频繁，请稍后重新同步")

    def resolve(self, url):
        kind, token = feishu_location(url)
        title = ""
        if kind == "wiki":
            node = self.get("/wiki/v2/spaces/get_node", {"token": token}).get("node") or {}
            token, kind, title = node.get("obj_token"), node.get("obj_type"), node.get("title", "")
        if not token or not re.fullmatch(r"[A-Za-z0-9]+", token):
            raise SourceError("无法解析文档标识")
        return kind, token, title

    def catalog(self, url=DEFAULT_CATALOG):
        kind, token, _ = self.resolve(url)
        if kind != "bitable" and kind != "base":
            raise SourceError("资料目录需要是飞书多维表格")
        base = f"/bitable/v1/apps/{token}"
        entries = []
        for table in self.pages(base + "/tables", limit=100):
            table_fields = self.pages(base + f"/tables/{table['table_id']}/fields", limit=300)
            if not any(field.get("field_name") == "项目组" for field in table_fields):
                raise SourceError("研究目录缺少“项目组”列，未更新资料权限，请恢复该列后重试")
            for record in self.pages(base + f"/tables/{table['table_id']}/records", limit=1000):
                fields = record.get("fields") or {}
                title = field_text(fields.get("用研主题"))
                if not title:
                    continue
                link_field = fields.get("问卷链接") or {}
                link = link_field.get("link", "") if isinstance(link_field, dict) else ""
                record_id = record.get("record_id") or record.get("id")
                entries.append({
                    "source_id": hashlib.sha256(f"{token}:{table['table_id']}:{record_id}".encode()).hexdigest()[:24],
                    "title": title, "url": link or f"{url}?table={table['table_id']}&record={record_id}",
                    "linked": bool(link), "kind": field_text(fields.get("用研类型")),
                    "topic": field_text(fields.get("主主题")), "stage": field_text(fields.get("状态")),
                    "project_group": catalog_group(field_text(fields.get("项目组"))),
                })
        if not entries:
            raise SourceError("没有找到“用研主题”目录记录，请检查目录结构")
        return entries

    def read(self, url):
        kind, token, title = self.resolve(url)
        if kind == "docx":
            content = self.get(f"/docx/v1/documents/{token}/raw_content").get("content", "")
            metadata = {"format": "docx"}
            try:
                blocks = self.pages(f"/docx/v1/documents/{token}/blocks")
                metadata.update(Presentation(self).docx(blocks))
                missing = metadata["presentation"]["missing_images"]
                metadata["note"] = "已保存文字、文档结构和可读取的原图；图片仅展示，不做内容识别。"
                if missing:
                    metadata["note"] += f"本次 {missing} 处图片未能保存，已在原位置标注。"
            except SourceError as exc:
                metadata.update(presentation_error=True, note="已读取文字，图文结构暂未保存：" + str(exc))
            return content, metadata
        if kind in {"bitable", "base"}:
            return self.read_base(token, url)
        raise SourceError(f"当前资料类型 {kind} 暂不支持自动读取，请上传文字文件或粘贴正文")

    def read_base(self, token, url):
        base = f"/bitable/v1/apps/{token}"
        tables = self.pages(base + "/tables", limit=100)
        table_filter = parse_qs(urlsplit(url).query).get("table", [""])[0]
        if table_filter:
            tables = [t for t in tables if t["table_id"] == table_filter]
        if not tables:
            raise SourceError("没有找到可读取的数据表")
        presentation, view_tables = Presentation(self), []
        sections, metadata = [], {"format": "bitable", "tables": [], "skipped_tables": [], "statistics_version": 1,
                                  "statistics": [], "note": "已保留结果表行列及图片附件；联系方式与人员字段已排除，图片仅展示、不做识别。"}
        for table in tables:
            if re.search(r"中奖|抽奖|寄送|发奖|联系信息|shipping|winner", table.get("name", ""), re.I):
                metadata["skipped_tables"].append(table.get("name", ""))
                continue
            path = base + f"/tables/{table['table_id']}"
            fields = self.pages(path + "/fields", limit=300)
            view_fields = [f for f in fields if not PRIVATE_FIELD.search(f["field_name"])
                           and f.get("type") not in {11, 13, 18, 21, 22, 23, 1001, 1002, 1003, 1004, 1005}]
            fields = [f for f in view_fields if f.get("type") != 17]
            records = self.pages(path + "/records")
            view_tables.append(presentation.table(table, view_fields, records, field_text))
            title = table.get("name", "数据表")
            metadata["tables"].append({"name": title, "records": len(records)})
            if not records or not any(field_text((record.get("fields") or {}).get(f["field_name"]))
                                      for record in records for f in fields if f.get("type") != 15):
                continue
            sections.append(f"数据表：{title}。全表统计：共 {len(records)} 条记录；记录条数不等于去重受访者人数。")
            for field in fields:
                if field.get("type") not in {3, 4}:
                    continue
                stat = distribution(table, field, records, field_text)
                if stat:
                    metadata["statistics"].append(stat)
                    sections.append(statistic_text(stat))
            for index, record in enumerate(records, 1):
                values = record.get("fields") or {}
                pairs = []
                for field in fields:
                    name, value = field["field_name"], values.get(field["field_name"])
                    text = field_text(value)
                    if text and field.get("type") != 15:
                        pairs.append(f"{name}：{text}")
                if pairs:
                    sections.append(f"【{title}｜回答记录 {index}】\n" + "\n".join(pairs))
        metadata.update(presentation.finish(view_tables, "bitable"))
        if presentation.failures:
            metadata["note"] += f"本次 {len(presentation.failures)} 处图片未能保存，已在原位置标注。"
        return redact("\n\n".join(sections)), metadata


def sync_catalog(store, reader, job_id):
    origin = "catalog:" + DEFAULT_CATALOG
    total = 0
    try:
        entries = reader.catalog()
        ResearchAccess(store).sync_groups(entries)
        total = len(entries)
        ready = 0
        for index, entry in enumerate(entries):
            store.update_job(job_id, progress=index, total=total, message="正在读取：" + entry["title"])
            linked = entry.pop("linked")
            entry.pop("project_group", None)
            try:
                if not linked:
                    raise SourceError("尚未填写原文链接，补充后可重新同步")
                content, metadata = reader.read(entry["url"])
                store.save(**entry, content=content, metadata=metadata, origin=origin)
                if content.strip():
                    ready += 1
            except (SourceError, ValueError) as exc:
                # Keep an already authorized local snapshot when the remote resource cannot be read.
                try:
                    store.save(**entry, status="unavailable", detail=str(exc), origin=origin)
                except ValueError:
                    entry["url"] = DEFAULT_CATALOG
                    store.save(**entry, status="unavailable", detail="原文链接无效，请检查目录", origin=origin)
        store.retire_missing(origin, [e["source_id"] for e in entries])
        catalog_ids = {e["source_id"] for e in entries}
        available = sum(s["id"] in catalog_ids and s["status"] == "ready" for s in store.sources())
        store.update_job(job_id, state="done", progress=total, total=total,
                         message=f"已检查 {total} 份资料，本次读取成功 {ready} 份；本地 {available} 份可用于分析，{total - available} 份待补齐")
    except Exception as exc:
        store.update_job(job_id, state="failed", total=total,
                         message=str(exc) if isinstance(exc, SourceError) else "同步中断，请重新同步；未完成的资料不计入本次成功数")
