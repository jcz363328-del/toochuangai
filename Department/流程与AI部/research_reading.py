"""Versioned reading material for staged research. The model selects IDs, never URLs or SQL."""
from collections import Counter
import hashlib
import json
import re

from flask import current_app

from .research_digest import PRIVATE
from .research_knowledge import passages, snapshot_url, tokens
from .research_statistics import archived_statistics
from .research_workbench import actor, ledger, pack, public, transaction


def excerpt(value, limit=500):
    text = public(str(value or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def catalog(store, scope):
    """The first pass reads metadata only. Never broaden an explicit selection."""
    kind = scope.get("kind")
    chosen = set(scope.get("source_ids", []))
    with store.knowledge.connect() as db:
        rows = [dict(r) for r in db.execute("""SELECT s.id,s.title,s.topic,s.subtopic,s.kind,s.stage,s.digest,a.saved_at,
                  b.completed_at AS summary_at,substr(json_extract(b.payload,'$.purpose'),1,46) AS purpose
                  FROM sources s JOIN source_snapshots a ON a.source_id=s.id AND a.digest=s.digest
                  LEFT JOIN research_summaries b ON b.source_id=s.id AND b.digest=s.digest AND b.state='ready'
                  WHERE s.status='ready' ORDER BY s.title,s.id""")
                if (not chosen or r["id"] in chosen) and (not kind or kind == r["kind"]) and store.can_read(r["id"])]
    for row in rows:
        row.update(source_id=row["id"], local_url=snapshot_url(row["id"], row["digest"]))
    error = False
    if (not chosen and kind != "搜集" and (not current_app.config.get("RESEARCH_KNOWLEDGE_PATH")
                                        or "research_workbench_db" in current_app.extensions)):
        from .research_insights import tier
        try:
            who = actor()
            level = tier(who)
            if level:
                with transaction() as db:
                    for p in ledger(db, who):
                        category = "调研" if p["kind"] == "问卷" else "深访"
                        if p["status"] != "done" or kind and kind != category:
                            continue
                        rows.append(dict(title=p["title"], kind=category, stage="已归档", project=p["id"],
                                         source_id=f"wb:{level}:" + p["id"], local_url="/ai/user-research?study=" + p["id"],
                                         digest=hashlib.sha256(pack(p).encode()).hexdigest()))
                    if not kind:
                        rows.append(dict(title="用户画像汇总（可按已记录的特征统计人群）", kind="画像", stage="动态",
                                         source_id=f"wb:{level}:profiles", local_url="/ai/user-research?study=people",
                                         digest="live", profiles=True))
        except Exception as exc:
            current_app.logger.warning("Reading catalog unavailable: %s", type(exc).__name__)
            error = True
    return dict(enumerate(rows, 1)), error


def ref(row, key, content="", position=1):
    link = row["local_url"]
    if row.get("id"):
        link = snapshot_url(row["id"], row["digest"], position)
    return {**{k: row[k] for k in ("source_id", "title", "kind", "stage", "digest")},
            "local_url": link, "url": link, "position": position, "evidence_id": key, "content": content}


def _workbench(row, detail=False, filters=None, *, full_directory=False):
    from .research_decision import profile_index
    from .research_insights import archived_statistics
    from .research_people import dictionary, norm
    from .research_workbench import project

    who = actor()
    with transaction() as db:
        tags = dictionary(db)
        if row.get("profiles"):
            codes = [k for k, t in tags.items() if not t["is_private"] and t["value_kind"] not in {"标识", "受限关联"}]
            if not detail:
                return {"fields": {k: tags[k]["label"] for k in codes}}
            total, groups = profile_index(db, who, tags)
            cohort = (1 << total) - 1
            labels = []
            if filters and not isinstance(filters, dict):
                return {}
            for code, value in (filters or {}).items():
                if code not in groups or not isinstance(value, str):
                    return {}
                matches = [(v, mask) for v, mask in groups[code][1].items() if norm(v) == norm(value)]
                if len(matches) != 1:
                    return {}
                actual, mask = matches[0]
                labels.append(tags[code]["label"] + "为" + actual)
                cohort &= mask
            if cohort.bit_count() < 5:
                return {}
            prefix = "、".join(labels) + "的档案 · " if labels else ""
            return {k: (prefix + tags[k]["label"], cohort.bit_count(), (filled & cohort).bit_count(),
                        {v: (m & cohort).bit_count() for v, m in choices.items()}) for k, (filled, choices) in groups.items()
                    if k not in (filters or {})}
        p = project(db, who, row["project"])
        if p["status"] != "done":
            raise ValueError("Project changed")
        if not detail:
            if full_directory:
                _, stats = archived_statistics(db, who, row["project"], tags)
                fields = list(stats)
            else:
                fields = [line.split(" · ")[0] for line in p["conclusion"].splitlines() if " · " in line][:12]
            return {"objective": excerpt(p["details"], 240), "target": excerpt(p["audience"], 120),
                    "report": excerpt(p["conclusion"].split("【判断依据】")[0], 450),
                    "fields": fields}
        n, stats = archived_statistics(db, who, row["project"], tags)
        return {label: (label, n, stat["answered"], stat["values"]) for label, stat in stats.items()}


def saved_briefs(store, rows):
    """Load only selected, permitted versions. Never fall back to another digest."""
    selected = {row["id"]: row for row in rows if row.get("id") and row.get("summary_at")}
    if not selected:
        return {}
    if not all(store.can_read(key) for key in selected):
        raise PermissionError()
    result = {}
    with store.knowledge.connect() as db:
        placeholders = ",".join("?" for _ in selected)
        for item in db.execute(f"""SELECT b.source_id,b.digest,b.completed_at,b.payload FROM research_summaries b
                JOIN sources s ON b.source_id=s.id AND b.digest=s.digest
                WHERE b.source_id IN ({placeholders}) AND b.state='ready'""", tuple(selected)):
            row = selected[item["source_id"]]
            if row["digest"] == item["digest"] and row["summary_at"] == item["completed_at"]:
                result[row["id"]] = json.loads(item["payload"])
    return result


def _questions(db, row):
    # Keep original question numbers, including gaps left by sensitive fields.
    questions = {str(i + 1): excerpt(q, 120) for i, q in db.execute("""SELECT f.key,json_extract(f.value,'$.question')
        FROM source_snapshots s,json_each(s.metadata,'$.statistics') f
        WHERE s.source_id=? AND s.digest=? AND typeof(f.key)='integer'
        AND f.type='object' AND json_type(f.value,'$.question')='text'""",
        (row["id"], row["digest"])) if q and not PRIVATE.search(q)}
    if not questions:
        # Legacy exports have no question index. Only the verified table preamble
        # can supply field numbers, never respondent text that looks like a table.
        old = db.execute("""SELECT content,metadata FROM source_snapshots
            WHERE source_id=? AND digest=? AND json_extract(metadata,'$.format')='bitable'
            AND json_type(metadata,'$.statistics') IS NULL AND instr(content,'【全表统计｜')>0""",
            (row["id"], row["digest"])).fetchone()
        if old:
            stats = archived_statistics({"content": old[0], "metadata": json.loads(old[1])})
            questions = {str(i): excerpt(s["question"], 120) for i, s in enumerate(stats, 1)
                         if not PRIVATE.search(s["question"])}
    return questions


def summary(store, row, saved=None, *, detailed=False):
    """Read the study outline, never the full response set. Separate notes from sampled excerpts."""
    if not row.get("id"):
        return _workbench(row, full_directory=detailed)
    if not store.can_read(row["id"]):
        raise PermissionError()
    if saved is None and row.get("summary_at"):
        saved = saved_briefs(store, [row]).get(row["id"])
    if saved:
        brief = {k: saved[k] for k in ("overview", "purpose", "sample", "findings", "needs", "differences", "limits")}
        if saved.get("plan_only"):
            brief.update(plan_only=True, scope="研究方案，无实际作答")
        brief["questions"] = {k[1:]: excerpt(v["question"], 110) for k, v in saved["metrics"].items()
                              if not PRIVATE.search(v["question"])}
        if detailed and not saved.get("plan_only"):
            # The saved digest only highlights eight metrics. Select against the
            # full directory without loading response rows or option values.
            with store.knowledge.connect() as db:
                brief["questions"] = _questions(db, row) or brief["questions"]
        return brief
    with store.knowledge.connect() as db:
        info = db.execute("""SELECT json_extract(metadata,'$.summary'),json_extract(metadata,'$.abstract'),
            json_extract(metadata,'$.note'),json_extract(metadata,'$.format') FROM source_snapshots
            WHERE source_id=? AND digest=?""", (row["id"], row["digest"])).fetchone()
        if not info:
            raise ValueError("Source changed")
        brief = {"description": excerpt(info[0] or info[1] or info[2], 480)}
        questions = _questions(db, row)
        if questions:
            brief["questions"] = questions
        elif info[3] == "bitable":
            header = db.execute("""SELECT substr(content,1,4200) FROM source_snapshots
                WHERE source_id=? AND digest=?""", (row["id"], row["digest"])).fetchone()[0]
            brief["outline"] = [excerpt(line, 128) for line in re.findall(
                r"】题目：([^\n]+)", header.split("｜回答记录")[0])][:22]
        elif not (info[0] or info[1]):
            # Without an author summary, supply samples distributed across the document.
            sample = db.execute("""SELECT substr(content,1,270),
                substr(content,max(1,length(content)/2),270),substr(content,-270)
                FROM source_snapshots WHERE source_id=? AND digest=?""", (row["id"], row["digest"])).fetchone()
            brief["samples"] = list(dict.fromkeys(excerpt(t, 270) for t in sample))
    return brief


def _position(content, offset):
    cursor = 0
    for position, chunk in enumerate(passages(content), 1):
        cursor = content.find(chunk, cursor)
        if cursor <= offset < cursor + len(chunk):
            return position
        cursor += len(chunk)
    return 1


def _distribution(stat, row, key, pos):
    options = [dict(opt, percent=round(opt["count"] * 100 / stat["answered"], 1)) for opt in stat["options"]]
    doc = ref(row, "E" + key, stat["text"], pos)
    return doc, {**doc, **{k: stat[k] for k in ("question", "table", "answered", "total_records", "multiple", "text")},
                 "missing": stat["total_records"] - stat["answered"], "statistic_id": "S" + key,
                 "saved_at": row.get("saved_at", ""), "options": options}


def read(store, row, plan, question, start, count):
    """The query and question IDs come from the overview, never from a business-rule template."""
    keys = plan.get("fields", [])
    keys = [str(k) for k in keys] if isinstance(keys, list) else []
    query = excerpt(plan.get("query"), 200) or question
    if not row.get("id"):
        stats = _workbench(row, True, plan.get("filters"))
        for k in dict.fromkeys((keys or ([] if row.get("profiles") else list(stats)))[:count]):
            if k not in stats:
                continue
            label, total, n, values = stats[k]
            opts = [{"label": v, "count": c} for v, c in Counter(values).most_common(15) if c >= 5]
            if not opts or n < 5:
                continue
            stat = dict(question=label, table="可见档案（按人去重）" if row.get("profiles") else "已导入答卷（含匿名）",
                        total_records=total, answered=n, multiple=False, options=opts,
                        text=f"{label} · 有值 {n} 条，只展示至少 5 条的整项值。" + pack(opts))
            yield _distribution(stat, row, str(start), 1)
            start += 1
        return
    snap = store.snapshot(row["id"], row["digest"])
    if not snap:
        raise PermissionError()
    stats = archived_statistics(snap)
    targets = snap["metadata"].get("statistics") or stats
    wanted = set(tokens(query))
    if stats:
        if keys:
            # The summary's field numbers refer to metadata, not the filtered array of valid statistics.
            keys = [k.strip().upper().removeprefix("Q") for k in keys]
            selected = [targets[int(k)-1] for k in keys if k.isdigit() and len(k) < 5 and 0 < int(k) <= len(targets)]
            # Apply the per-study cap in requested relevance order, not form order.
            order = list(dict.fromkeys((t.get("table"), t.get("question")) for t in selected if isinstance(t, dict)))
            by_question = {(stat["table"], stat["question"]): stat for stat in stats}
            stats = [by_question[key] for key in order if key in by_question]
        else:
            stats = sorted(stats, key=lambda x: -len(wanted & set(tokens(x["question"]))))
            stats = [stat for stat in stats if wanted & set(tokens(stat["question"]))]
        for stat in stats[:count]:
            if PRIVATE.search(stat["question"]) or len(stat["options"]) > 100 or len(stat["text"]) > 12000:
                continue
            yield _distribution(stat, row, str(start), _position(snap["content"], stat["offset"]))
            start += 1
        if plan.get("quotes") is not True:
            return
    ranked = []
    for pos, part in enumerate(passages(snap["content"]), 1):
        # Retrieve the best matching sections of this one frozen study, independently of other products.
        lines = [line.strip() for line in part.splitlines() if line.strip() and not PRIVATE.search(line) and not re.search(
            r"@|https?://|邮箱|账号|地址|姓名|微信|instagram|whatsapp|phone|e-mail|password|(?:\d[ -]*){8}", line, re.I)]
        text = "\n".join(lines)
        score = len(wanted & set(tokens(text)))
        if score or len(snap["content"]) <= 2800:
            ranked.append((score, pos, text))
    for _, pos, body in sorted(ranked, key=lambda item: -item[0])[:count or 2]:
        if body:
            yield ref(row, "E" + str(start), public(body), pos), None
            start += 1
