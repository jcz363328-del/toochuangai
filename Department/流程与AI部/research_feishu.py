"""Direct Feishu research sources and the legacy one-time catalog import."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit, parse_qs, parse_qsl, urlencode

import requests

from .research_knowledge import DEFAULT_CATALOG, finished, redact, result_table, safe_url
from .research_statistics import distribution, statistic_text
from .research_access import ResearchAccess, catalog_group
from .research_departments import IDS, ROOTS, TEAM, canonical, resolve as resolve_departments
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


OWNER_FIELDS = ("提报部门", "需求部门", "归属部门", "所属部门", "发起部门", "部门", "需求方")


def catalog_owner(fields):
    """Only explicit department fields and unambiguous requester labels can grant visibility."""
    labels = {"用户部": TEAM, "用户部自主发起": TEAM, "TK": "TK运营部"}
    for column in OWNER_FIELDS:
        value = fields.get(column)
        if isinstance(value, list) and len(value) == 1:
            value = value[0]
        raw = (value.get("open_department_id") if isinstance(value, dict) else "") or field_text(value).strip()
        if not raw:
            continue
        if isinstance(value, dict) and value.get("open_department_id"):
            name = next(iter(resolve_departments([value]).workbench), "")
        else:
            name = ROOTS.get(raw) or labels.get(raw) or canonical(raw)
        # No names or contact details need to be stored in the permission metadata.
        return {"department": name if name in IDS else "",
                "catalog_key": hashlib.sha256((column + "\0" + raw).encode()).hexdigest()}
    return {"department": "", "catalog_key": "empty"}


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
        self._token_lock = threading.Lock()
        self._http = http
        self._local = threading.local()
        self.image_progress = None

    @property
    def http(self):
        # Fast-count workers share the directory token, never a requests.Session.
        if self._http is not None:
            return self._http
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session()
            self._local.session.trust_env = False
        return self._local.session

    def _access_token(self):
        with self._token_lock:
            if not self._token or time.monotonic() - self._token_at > 60:
                self._token = self.token_getter()
                self._token_at = time.monotonic()
            return self._token

    def get(self, path, params=None):
        token = self._access_token()
        if not token:
            raise SourceError("飞书应用凭证不可用，请联系 AI 部检查配置")
        counting = getattr(self._local, "counting", False)
        for attempt in range(3):
            try:
                response = self.http.get(API + path, params=params,
                                         headers={"Authorization": "Bearer " + token},
                                         timeout=(3, 6) if counting else (8, 25))
                data = response.json()
            except (requests.Timeout, requests.ConnectionError):
                # Retry only the failed request. Other totals are already visible.
                if counting and attempt == 0:
                    continue
                raise SourceError("飞书读取超时或响应异常，请稍后重新同步") from None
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
        access_token = self._access_token()
        if not access_token:
            raise SourceError("飞书应用凭证不可用，图片未保存")
        for attempt in range(3):
            try:
                response = self.http.get(API + f"/drive/v1/medias/{token}/download",
                    headers={"Authorization": "Bearer " + access_token},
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
            if not any(field.get("field_name") in (*OWNER_FIELDS, "项目组")
                       for field in table_fields):
                raise SourceError("研究目录缺少部门或需求方列，无法核对资料归属")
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
                    "topic": field_text(fields.get("主主题")).strip(),
                    "subtopic": field_text(fields.get("子主题")).strip(),
                    "stage": field_text(fields.get("状态")),
                    "project_group": catalog_group(field_text(fields.get("项目组"))),
                    **catalog_owner(fields),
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

    def _tables(self, token, url):
        base = f"/bitable/v1/apps/{token}"
        tables = self.pages(base + "/tables", limit=100)
        table_filter = parse_qs(urlsplit(url).query).get("table", [""])[0]
        if table_filter:
            tables = [t for t in tables if t["table_id"] == table_filter]
        if not tables:
            raise SourceError("没有找到可读取的数据表")
        return base, tables

    def survey_table(self, url):
        """Never download unrelated tables from a base-level historical URL."""
        kind, token, _ = self.resolve(url)
        if kind not in ("base", "bitable"):
            raise SourceError("请绑定飞书问卷结果表")
        _, tables = self._tables(token, url)
        explicit = bool(parse_qs(urlsplit(url).query).get("table"))
        if not explicit:
            tables = [t for t in tables if result_table(t.get("name", ""))]
        if len(tables) != 1:
            raise SourceError("无法唯一确定问卷结果表，请在调研详情绑定含 table 参数的链接")
        table = tables[0]
        if re.search(r"中奖|抽奖|寄送|发奖|联系信息|评论|模板|统计|汇总|shipping|winner|review|template|summary",
                     table.get("name", ""), re.I):
            raise SourceError("请选择问卷结果表，不能使用联系、抽奖或汇总表")
        return token, table

    def bind_survey(self, url):
        _, table = self.survey_table(url)
        parsed = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parsed.query) if k != "table"]
        return parsed._replace(query=urlencode(query + [("table", table["table_id"])])).geturl()

    def read_survey(self, url):
        token, table = self.survey_table(url)
        content, metadata = self.read_base(token, url, selected=[table])
        if len(metadata["tables"]) != 1 or metadata["presentation"].get("missing_images"):
            raise SourceError("结果表或图片读取不完整，请核对权限后重试")
        metadata["survey_table"] = table["table_id"]
        return content, metadata

    def submission_counts(self, url):
        """Read one small page per result table. Never fetch fields, full pages or media."""
        self._local.counting = True
        try:
            kind, token, _ = self.resolve(url)
            if kind not in ("base", "bitable"):
                return []
            base, tables = self._tables(token, url)
            counts = []
            for table in tables:
                name = table.get("name", "")
                if not result_table(name):
                    continue
                data = self.get(base + f"/tables/{table['table_id']}/records", {"page_size": 1})
                total = data.get("total")
                if type(total) is not int or total < 0 or (total == 0 and (data.get("items") or data.get("has_more"))):
                    raise SourceError("未能确认问卷提交数量")
                counts.append({"name": name, "records": total})
            return counts
        finally:
            self._local.counting = False

    def read_base(self, token, url, *, selected=None):
        base, tables = self._tables(token, url) if selected is None else (f"/bitable/v1/apps/{token}", selected)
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
                           and not re.search(r"微信|联系方式|社交账号|\big\b|whats?app|\btiktok\b.*(?:id|account|username)|^(?:tiktok|name|username)$",
                                             f["field_name"].strip(), re.I)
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


def _catalog_plan(store, entries, origin):
    """Always refresh directory membership and permissions, including archived rows."""
    ResearchAccess(store).sync_groups(entries)
    normalized, unavailable = [], {}
    for item in entries:
        entry = {k: item[k] for k in ("source_id", "title", "kind", "url", "topic", "subtopic", "stage") if k in item}
        key = entry["source_id"]
        try:
            entry["url"] = safe_url(entry["url"])
        except ValueError:
            entry["url"] = DEFAULT_CATALOG
            unavailable[key] = "原文链接无效，请检查目录"
        if not item.get("linked"):
            unavailable[key] = "尚未填写原文链接，补充后可重新同步"
        normalized.append(entry)
    previous = store.prepare_catalog(normalized, origin)
    store.retire_missing(origin, [e["source_id"] for e in normalized])
    counts, content, archives = [], [], []
    for entry in normalized:
        key, url = entry["source_id"], entry["url"]
        old = previous.get(key, {})
        closed = finished(entry.get("stage"))
        if (closed and finished(old.get("stage")) and old.get("status") == "ready"
                and old.get("sync_status") in (None, "ready") and old.get("url") == url
                and old.get("kind") == entry.get("kind")):
            continue
        if key not in unavailable:
            try:
                location = feishu_location(url)[0]
                if location not in ("base", "wiki", "docx"):
                    unavailable[key] = "当前资料类型暂不支持自动读取，请上传文字文件或粘贴正文"
            except SourceError as exc:
                unavailable[key] = str(exc)
        if key in unavailable:
            store.save(**entry, origin=origin, status="unavailable", detail=unavailable[key])
            continue
        # Capture new archives and the final version after a transition to closed
        # once, only after all open surveys have published their counts.
        (archives if closed else content).append(entry)
        if not closed and entry.get("kind") == "调研" and location in ("base", "wiki"):
            counts.append(entry)
    return counts, content + archives


def sync_catalog(store, reader, job_id):
    origin = "catalog:" + DEFAULT_CATALOG
    total = progress = 0
    stats = {"phase": "counts", "closed": 0, "refreshed": 0, "content_done": 0, "content_total": 0}

    def report(message, state="running"):
        store.update_job(job_id, state=state, progress=progress, total=total, stats=stats, message=message)

    try:
        entries = reader.catalog()
        counts, content = _catalog_plan(store, entries, origin)
        total = len(counts)
        stats.update(closed=sum(finished(e.get("stage")) for e in entries), content_total=len(content))
        report("正在更新问卷提交数量")
        # Only the coordinator writes SQLite. Publish each completed request
        # immediately, without waiting on a slow table or any content downloads.
        with ThreadPoolExecutor(max_workers=8, thread_name_prefix="research-count") as pool:
            pending = {pool.submit(reader.submission_counts, e["url"]): e for e in counts}
            for future in as_completed(pending):
                entry = pending[future]
                try:
                    tables = future.result()
                except Exception as exc:
                    logging.getLogger(__name__).warning("Survey count unavailable (%s)", type(exc).__name__)
                    tables = []
                if store.record_submission_counts(entry["source_id"], entry["url"], tables):
                    stats["refreshed"] += 1
                progress += 1
                report("正在更新问卷提交数量")

        stats["phase"] = "content"
        ready = 0
        last_image_update = 0.0

        def image_progress(done, size):
            nonlocal last_image_update
            stamp = time.monotonic()
            if done in (0, size) or stamp - last_image_update >= 2:
                stats["images"] = {"done": done, "total": size}
                report("后台同步正文和图片 · " + entry["title"])
                last_image_update = stamp

        if isinstance(reader, FeishuResearchReader):
            reader.image_progress = image_progress
        for entry in content:
            report("后台同步正文和图片 · " + entry["title"])
            try:
                text, metadata = reader.read(entry["url"])
                store.save(**entry, content=text, metadata=metadata, origin=origin)
                if text.strip():
                    ready += 1
            except (SourceError, ValueError) as exc:
                store.save(**entry, status="unavailable", detail=str(exc), origin=origin)
            stats.pop("images", None)
            stats["content_done"] += 1
        catalog_ids = {e["source_id"] for e in entries}
        available = sum(s["id"] in catalog_ids and s["status"] == "ready" for s in store.sources())
        stats["phase"] = "done"
        report(f"已检查 {len(entries)} 份资料，本次读取成功 {ready} 份；本地 {available} 份可用于分析，"
               f"{len(entries) - available} 份待补齐", "done")
    except Exception as exc:
        logging.getLogger(__name__).warning("Research sync interrupted (%s)", type(exc).__name__)
        report(str(exc) if isinstance(exc, SourceError) else "同步中断，请重新同步；未完成的资料不计入本次成功数", "failed")
    finally:
        if isinstance(reader, FeishuResearchReader):
            reader.image_progress = None
