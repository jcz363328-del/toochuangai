"""Account-owned research conversations, including immutable answer/evidence copies."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import uuid

from .research_knowledge import now


class HistoryConflict(ValueError):
    pass


class ResearchHistory:
    def __init__(self, knowledge):
        self.knowledge = knowledge

    @staticmethod
    def _owned(db, owner, conversation_id):
        row = db.execute("SELECT * FROM research_conversations WHERE id=? AND owner_id=?",
                         (conversation_id, owner)).fetchone()
        if not row:
            raise KeyError(conversation_id)
        return dict(row)

    @staticmethod
    def _turn(row):
        result = dict(row)
        for key in ("owner_id", "request_id", "request_hash"):
            result.pop(key, None)
        result["scope"] = json.loads(result["scope"])
        result["answer"] = json.loads(result["answer"]) if result["answer"] else None
        return result

    @staticmethod
    def _expire(db, owner):
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(timespec="seconds")
        db.execute("""UPDATE research_turns SET status='failed',answer=NULL,error=?,updated_at=?
            WHERE owner_id=? AND status='running' AND created_at<?""",
                   ("上次分析中断，请重新提交问题。", now(), owner, cutoff))

    def list(self, owner, *, offset=0, query="", limit=40):
        with self.knowledge.connect() as db:
            self._expire(db, owner)
            rows = db.execute("""SELECT c.id,c.title,c.created_at,c.updated_at,
                (SELECT COUNT(*) FROM research_turns t WHERE t.conversation_id=c.id) turn_count,
                EXISTS(SELECT 1 FROM research_turns t WHERE t.conversation_id=c.id AND t.status='running') running
                FROM research_conversations c WHERE c.owner_id=? AND instr(lower(c.title),lower(?))>0
                ORDER BY c.updated_at DESC,c.rowid DESC LIMIT ? OFFSET ?""", (owner, query, limit + 1, offset)).fetchall()
        return {"conversations": [dict(row) for row in rows[:limit]], "has_more": len(rows) > limit}

    def detail(self, owner, conversation_id, *, before=0, limit=30):
        with self.knowledge.connect() as db:
            self._expire(db, owner)
            conversation = self._owned(db, owner, conversation_id)
            conversation.pop("owner_id")
            rows = db.execute("""SELECT * FROM research_turns WHERE conversation_id=?
                AND (?=0 OR sequence<?) ORDER BY sequence DESC LIMIT ?""",
                              (conversation_id, before, before, limit + 1)).fetchall()
        return {"conversation": conversation, "turns": [self._turn(row) for row in reversed(rows[:limit])],
                "has_more": len(rows) > limit}

    def begin(self, owner, question, scope, conversation_id=None, request_id=None):
        request_id = request_id or uuid.uuid4().hex
        fingerprint = hashlib.sha256(json.dumps([question, scope, conversation_id], sort_keys=True,
                                                ensure_ascii=False).encode()).hexdigest()
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._expire(db, owner)
            if conversation_id:
                self._owned(db, owner, conversation_id)
            existing = db.execute("SELECT * FROM research_turns WHERE owner_id=? AND request_id=?",
                                  (owner, request_id)).fetchone()
            if existing:
                if existing["request_hash"] != fingerprint:
                    raise HistoryConflict("同一次请求的内容已改变，请重新提交。")
                return self._turn(existing), False
            timestamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            if conversation_id:
                if db.execute("SELECT 1 FROM research_turns WHERE conversation_id=? AND status='running'",
                              (conversation_id,)).fetchone():
                    raise HistoryConflict("该会话正在分析，请完成后再提交。")
            else:
                conversation_id = uuid.uuid4().hex
                db.execute("INSERT INTO research_conversations VALUES (?,?,?,?,?)",
                           (conversation_id, owner, " ".join(question.split())[:60], timestamp, timestamp))
            turn_id = uuid.uuid4().hex
            db.execute("""INSERT INTO research_turns
                (id,conversation_id,owner_id,request_id,request_hash,question,scope,status,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,'running',?,?)""",
                       (turn_id, conversation_id, owner, request_id, fingerprint, question,
                        json.dumps(scope, ensure_ascii=False), timestamp, timestamp))
            db.execute("UPDATE research_conversations SET updated_at=? WHERE id=?", (timestamp, conversation_id))
            return self._turn(db.execute("SELECT * FROM research_turns WHERE id=?", (turn_id,)).fetchone()), True

    def recent(self, owner, question, scope, fingerprint):
        """Only original, verified answers for the very same inputs can be reused."""
        cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="microseconds")
        with self.knowledge.connect() as db:
            row = db.execute("""SELECT answer FROM research_turns
                WHERE owner_id=? AND status='complete' AND created_at>=? AND question=? AND scope=?
                AND json_extract(answer,'$.analysis_key')=? ORDER BY sequence DESC LIMIT 1""",
                (owner, cutoff, question, json.dumps(scope, ensure_ascii=False), fingerprint)).fetchone()
        answer = json.loads(row["answer"]) if row else None
        if answer and answer.get("expanded"):
            answer.update(answer["expanded"])
        if answer and answer.get("mode") == "analysis" and (answer.get("findings") or answer.get("overview") or answer.get("advice")):
            return answer

    def attach_detail(self, owner, turn_id, expanded, fingerprint):
        """Append once, without replacing the first answer or reviving deleted turns."""
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT answer FROM research_turns
                WHERE owner_id=? AND id=? AND status='complete'""", (owner, turn_id)).fetchone()
            if not row:
                return
            answer = json.loads(row["answer"])
            if not answer.pop("expanding", None):
                return
            if expanded:
                answer["expanded"] = expanded
                if fingerprint:
                    answer["analysis_key"] = fingerprint
            db.execute("UPDATE research_turns SET answer=? WHERE owner_id=? AND id=?",
                       (json.dumps(answer, ensure_ascii=False), owner, turn_id))

    def completed_answer(self, owner, turn_id):
        with self.knowledge.connect() as db:
            row = db.execute("""SELECT answer FROM research_turns
                WHERE owner_id=? AND id=? AND status='complete'""", (owner, turn_id)).fetchone()
        return json.loads(row["answer"]) if row else None

    def stage(self, owner, turn_id, preview):
        # A preview contains retrieved sources and complete, citation-checked findings only.
        with self.knowledge.connect() as db:
            result = db.execute("""UPDATE research_turns SET answer=?
                WHERE owner_id=? AND id=? AND status='running'""",
                (json.dumps(preview, ensure_ascii=False), owner, turn_id))
            return result.rowcount == 1

    def progress(self, owner, turn_id, seen):
        with self.knowledge.connect() as db:
            row = db.execute("""SELECT status, error, answer, created_at FROM research_turns
                                WHERE owner_id=? AND id=?""", (owner, turn_id)).fetchone()
            if not row:
                raise KeyError(turn_id)
            if row["status"] == "running" and row["created_at"] < (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat():
                self._expire(db, owner)
                return {"status": "failed", "error": "上次分析中断，请重新提交问题。", "answer": None}
            answer = json.loads(row["answer"]) if row["answer"] else None
            if row["status"] == "running" and answer and answer.get("revision") == seen:
                answer = None
            return {"status": row["status"], "error": row["error"], "answer": answer}

    def preview(self, owner, request_id):
        with self.knowledge.connect() as db:
            row = db.execute("""SELECT answer FROM research_turns
                WHERE owner_id=? AND request_id=? AND status='running'""", (owner, request_id)).fetchone()
        return json.loads(row["answer"]) if row and row["answer"] else None

    def finish(self, owner, turn_id, answer=None, error=""):
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT conversation_id FROM research_turns WHERE id=? AND owner_id=?",
                             (turn_id, owner)).fetchone()
            # A conversation deleted in another tab must never be recreated by a late answer.
            if not row:
                return False
            timestamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            db.execute("UPDATE research_turns SET answer=?,status=?,error=?,updated_at=? WHERE id=? AND status='running'",
                       (json.dumps(answer, ensure_ascii=False) if answer is not None else None,
                        "failed" if error else "complete", error, timestamp, turn_id))
            db.execute("UPDATE research_conversations SET updated_at=? WHERE id=?", (timestamp, row[0]))
            return True

    def rename(self, owner, conversation_id, title):
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owned(db, owner, conversation_id)
            db.execute("UPDATE research_conversations SET title=? WHERE id=?", (title, conversation_id))

    def delete(self, owner, conversation_id):
        with self.knowledge.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._owned(db, owner, conversation_id)
            db.execute("DELETE FROM research_turns WHERE conversation_id=?", (conversation_id,))
            db.execute("DELETE FROM research_conversations WHERE id=?", (conversation_id,))
