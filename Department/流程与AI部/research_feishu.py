"""Read only the supplied research directory and its explicitly linked sources."""
from __future__ import annotations

from collections import Counter
import hashlib
import re
import time
from urllib.parse import urlsplit, parse_qs

import requests

from .research_knowledge import DEFAULT_CATALOG, redact, safe_url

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
                })
        if not entries:
            raise SourceError("没有找到“用研主题”目录记录，请检查目录结构")
        return entries

    def read(self, url):
        kind, token, title = self.resolve(url)
        if kind == "docx":
            content = self.get(f"/docx/v1/documents/{token}/raw_content").get("content", "")
            return content, {"format": "docx", "note": "已读取文字；图片、音视频及附件未转写"}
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
        sections, metadata = [], {"format": "bitable", "tables": [], "skipped_tables": [], "note": "已排除联系方式与人员字段；附件未转写"}
        for table in tables:
            if re.search(r"中奖|抽奖|寄送|发奖|联系信息|shipping|winner", table.get("name", ""), re.I):
                metadata["skipped_tables"].append(table.get("name", ""))
                continue
            path = base + f"/tables/{table['table_id']}"
            fields = self.pages(path + "/fields", limit=300)
            fields = [f for f in fields if not PRIVATE_FIELD.search(f["field_name"])
                      and f.get("type") not in {11, 13, 17, 18, 21, 22, 23, 1001, 1002, 1003, 1004, 1005}]
            records = self.pages(path + "/records")
            title = table.get("name", "数据表")
            metadata["tables"].append({"name": title, "records": len(records)})
            if not records or not any(field_text((record.get("fields") or {}).get(f["field_name"]))
                                      for record in records for f in fields if f.get("type") != 15):
                continue
            sections.append(f"数据表：{title}。全表统计：共 {len(records)} 条记录；记录条数不等于去重受访者人数。")
            for field in fields:
                name = field["field_name"]
                if field.get("type") not in {3, 4}:
                    continue
                count, answered = Counter(), 0
                for record in records:
                    value = (record.get("fields") or {}).get(name)
                    if value is None or value == "" or value == []:
                        continue
                    answered += 1
                    values = value if isinstance(value, list) else [value]
                    count.update(set(field_text(v) for v in values if field_text(v)))
                if count:
                    distribution = "；".join(f"{key}：{n} 条（{n / answered:.1%}）" for key, n in count.most_common())
                    sections.append(f"【全表统计｜{title}】题目：{name}\n分母：该题非空回答 {answered} 条；全表 {len(records)} 条。"
                                    f"{'多选题，每个选项按回答记录计数，比例之和可能超过100%。' if field['type'] == 4 else '单选题。'}\n{distribution}")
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
        return redact("\n\n".join(sections)), metadata


def sync_catalog(store, reader, job_id):
    origin = "catalog:" + DEFAULT_CATALOG
    total = 0
    try:
        entries = reader.catalog()
        total = len(entries)
        ready = 0
        for index, entry in enumerate(entries):
            store.update_job(job_id, progress=index, total=total, message="正在读取：" + entry["title"])
            linked = entry.pop("linked")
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
