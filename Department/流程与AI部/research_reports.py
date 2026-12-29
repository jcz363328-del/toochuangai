"""Generate a decision memo using only the project's own approved, public facts."""
from collections import Counter
import re

from . import research_people as people
from .research_decision import MIN_GROUP, usable
from .research_workbench import Problem, public, terms


def report(db, who, p, received, valid, conclusion=""):
    tags = people.dictionary(db)
    stats = people.distributions(db, p["id"], tags)
    counts = db.one("""SELECT COUNT(*) AS imported, COUNT(DISTINCT user_id) AS linked,
        COUNT(CASE WHEN pending_count>0 OR match_status='conflict' THEN 1 END) AS pending
        FROM dbo.research_responses WHERE project_id=%s""", p["id"])
    labels = terms(p["title"] + " " + p["details"])
    supporting = []
    lead = ""
    for q in sorted(stats, key=lambda field: -len(terms(field) & labels)):
        row = stats[q]
        choices = Counter(row["values"]).most_common(3)
        if not choices:
            continue
        options = "、".join(f"「{v}」{n}/{row['answered']} 条（{n / row['answered']:.1%}）" for v, n in choices)
        supporting.append(f"{q} · {options}")
        if not lead:
            label, n = choices[0]
            lead = f"本次「{q}」有 {row['answered']} 条可核对记录，其中 {n} 条为「{label}」（{n/row['answered']:.1%}）。"
        if len(supporting) == 3:
            break
    # Participant attributes must come from this project, not the operator's
    # broader directory rights. No cross-department profile data in shared memos.
    segments = []
    if counts["linked"] >= MIN_GROUP:
        values = {key: Counter() for key in ("H", "M", "BT", "V", "Y")}
        for row in db.all("""SELECT u.profile_cipher FROM dbo.research_users u
                WHERE u.merged_into IS NULL AND EXISTS (SELECT 1 FROM dbo.research_responses r
                WHERE r.user_id=u.id AND r.project_id=%s)""", p["id"]):
            profile = db.open(row["profile_cipher"])
            for key, counter in values.items():
                if key not in tags or tags[key]["is_private"]:
                    continue
                value = next((x["v"] for x in reversed(profile.get(key, [])) if x.get("p") == p["id"]), "")
                if usable(value) and len(value) <= 60:
                    counter[value] += 1
        for key, counter in values.items():
            for value, n in counter.most_common(2):
                if n >= MIN_GROUP:
                    segments.append(f'{tags[key]["label"]}「{value}」{n} 份关联档案')
    limits = []
    if valid < MIN_GROUP:
        limits.append("有效样本较少，仅作探索线索")
    if valid < p["target_count"]:
        limits.append("尚未达到目标样本量")
    if counts["pending"]:
        limits.append("仍有记录待复核，画像可能调整")
    if counts["imported"] and counts["imported"] != valid:
        limits.append("已导入记录与核定有效量不一致，逐题统计仅供参考")
    if not supporting:
        limits.append("未形成可公开的逐题分布，需结合原始记录核实")
    else:
        limits.append("题目按已导入的回答记录计算，可能含匿名记录，未展示小样本选项")
    decision = public(conclusion.strip()) if conclusion else ""
    if not decision:
        decision = lead if lead and valid >= MIN_GROUP and valid == counts["imported"] else "现有可核对信息不足以决定全面推广，先补充反馈再验证。"
    direction = ("将上述结论作为小范围验证假设，按目标用户分组试用，记录完成率与具体障碍。"
                 if valid >= MIN_GROUP and (lead or conclusion) else
                 "优先补访目标用户，核实实际使用场景和原因，再决定是否调整产品或运营方案。")
    if re.search(r"运营|复购|转化|营销|活动|渠道", p["title"] + p["details"]) and valid >= MIN_GROUP:
        direction = "在对应人群中小范围对照测试不同运营方案，跟踪转化和复购，避免直接外推。"
    audience = "、".join(segments[:4]) or "仅限本次实际作答或受访的用户，暂无可公开的细分人群统计"
    evidence = f"累计回收 {received}，人工核定有效 {valid}，目标 {p['target_count']}。"
    content = "\n".join([decision, "【判断依据】" + evidence, *supporting,
                         "【适用人群】" + audience,
                         "【决策建议】" + direction, "【证据局限】" + "。".join(limits) + "。"])
    return {"conclusion": decision, "report": content, "has_support": bool(lead), "linked": counts["linked"],
            "pending": counts["pending"], "imported": counts["imported"]}


def linked_rows(reader, url):
    """Import only the one result table bound by an operator. No media or membership lists."""
    from .research_feishu import field_text
    from .research_workbench import table_id, text

    table = table_id(url)
    try:
        kind, token, _ = reader.resolve(url)
        if kind not in ("base", "bitable"):
            raise Problem("仅支持飞书多维表格结果表。")
        base, tables = reader._tables(token, url)
        if len(tables) != 1 or tables[0]["table_id"] != table or re.search(
                r"中奖|抽奖|联系信息|评论|寄送|发奖|shipping|winner|review", tables[0].get("name", ""), re.I):
            raise Problem("请核对绑定的问卷或深访结果表。")
        path = base + f"/tables/{table}"
        headers = [f["field_name"] for f in reader.pages(path + "/fields", limit=300)
                   if f.get("type") not in {11, 17, 18, 21, 22, 23, 1001, 1002, 1003, 1004, 1005}]
        rows = []
        for index, record in enumerate(reader.pages(path + "/records", limit=10000), 1):
            fields = record.get("fields") or {}
            answers = {q: text(field_text(fields[q]), 16000) for q in headers if field_text(fields.get(q)).strip()}
            if not answers:
                continue
            rid = text(record.get("record_id") or record.get("id"), 128, True)
            if not any(people.norm(k) in {"答卷编号", "提交编号", "recordid"} for k in answers):
                answers["record_id"] = rid
            rows.append((index, answers))
        return headers, rows
    except Problem:
        raise
    except Exception as exc:
        raise Problem("无法读取绑定的结果表，本次尚未归档。请检查飞书权限或改用文件导入。", 409) from exc
