"""Repositories that serialize typed models and keep secrets out of storage."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import datetime, timezone
from typing import TypeVar

from dynamic_agents.core.events import RunEvent
from dynamic_agents.models.capabilities import (
    CapabilityFingerprint,
    normalize_capabilities,
)
from dynamic_agents.models.domain import (
    AgentExecutionRecord,
    AgentLifecycleState,
    AgentPerformanceSummary,
    CapabilityPerformanceSummary,
    EvaluationRecord,
    RegisteredAgent,
    ResumeTokenRecord,
    RunRecord,
    RunStatus,
    Team,
    TeamSnapshot,
)
from dynamic_agents.persistence.db import Database

T = TypeVar("T")

#: Words that carry no retrieval signal and would otherwise dominate ranking.
_STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "but",
        "not",
        "you",
        "all",
        "any",
        "can",
        "had",
        "her",
        "was",
        "one",
        "our",
        "out",
        "day",
        "get",
        "has",
        "him",
        "his",
        "how",
        "its",
        "new",
        "now",
        "old",
        "see",
        "two",
        "who",
        "boy",
        "did",
        "she",
        "use",
        "with",
        "this",
        "that",
        "from",
        "they",
        "what",
        "when",
        "where",
        "which",
        "their",
        "would",
        "there",
        "been",
        "have",
        "more",
        "than",
        "then",
        "into",
        "about",
        "please",
        "tell",
        "give",
        "does",
        "your",
        "will",
        "should",
        "could",
        "case",
    }
)

_TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


def _query_terms(query: str, limit: int = 24) -> list[str]:
    """Extract meaningful lowercase terms from a free-text query."""
    tokens = _TOKEN_PATTERN.findall(query.lower())
    terms: list[str] = []
    for token in tokens:
        if len(token) < 3 or token in _STOP_WORDS or token in terms:
            continue
        terms.append(token)
    return terms[:limit]


def _query_phrases(query: str, limit: int = 6) -> list[str]:
    """Extract adjacent meaningful term pairs as exact-phrase probes."""
    tokens = [token for token in _TOKEN_PATTERN.findall(query.lower()) if len(token) >= 3]
    phrases: list[str] = []
    for first, second in zip(tokens, tokens[1:], strict=False):
        if first in _STOP_WORDS or second in _STOP_WORDS:
            continue
        phrase = f"{first} {second}"
        if phrase not in phrases:
            phrases.append(phrase)
    return phrases[:limit]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Repository:
    """Persistence facade with atomic upserts for application records."""

    def __init__(self, database: Database) -> None:
        self.database = database
        self.database.upgrade()

    def save_run(self, record: RunRecord) -> None:
        payload = record.model_dump_json()
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO runs(run_id,request_id,status,payload,created_at,updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(run_id) DO UPDATE SET status=excluded.status,payload=excluded.payload,updated_at=excluded.updated_at",
                (
                    record.run_id,
                    record.request_id,
                    record.status.value,
                    payload,
                    record.started_at.isoformat(),
                    now_iso(),
                ),
            )

    def save_interrupted_run(self, record: RunRecord, event: RunEvent) -> bool:
        """Atomically recover only a still-active run owned by the observed process."""
        active_statuses = (
            RunStatus.accepted.value,
            RunStatus.planning.value,
            RunStatus.executing.value,
            RunStatus.paused.value,
            RunStatus.verifying.value,
        )
        placeholders = ",".join("?" for _ in active_statuses)
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT status,payload FROM runs WHERE run_id=?", (record.run_id,)
            ).fetchone()
            if row is None or row["status"] not in active_statuses:
                return False
            current = RunRecord.model_validate_json(row["payload"])
            if current.worker_pid != record.worker_pid:
                return False
            update = connection.execute(
                f"UPDATE runs SET status=?,payload=?,updated_at=? WHERE run_id=? "
                f"AND status IN ({placeholders})",
                (
                    record.status.value,
                    record.model_dump_json(),
                    now_iso(),
                    record.run_id,
                    *active_statuses,
                ),
            )
            if update.rowcount != 1:
                return False
            sequence_row = connection.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 AS sequence FROM run_events WHERE run_id=?",
                (event.run_id,),
            ).fetchone()
            sequenced_event = event.model_copy(update={"sequence": int(sequence_row["sequence"])})
            connection.execute(
                "INSERT INTO run_events(event_id,run_id,sequence,event_type,payload,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (
                    sequenced_event.event_id,
                    sequenced_event.run_id,
                    sequenced_event.sequence,
                    sequenced_event.event_type,
                    sequenced_event.model_dump_json(),
                    sequenced_event.timestamp.isoformat(),
                ),
            )
            return True

    def append_run_event(self, event: RunEvent) -> None:
        """Append one immutable event with a unique per-run sequence number."""
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO run_events(event_id,run_id,sequence,event_type,payload,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (
                    event.event_id,
                    event.run_id,
                    event.sequence,
                    event.event_type,
                    event.model_dump_json(),
                    event.timestamp.isoformat(),
                ),
            )

    def last_run_event_sequence(self, run_id: str) -> int:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) AS sequence FROM run_events WHERE run_id=?",
                (run_id,),
            ).fetchone()
        return int(row["sequence"])

    def list_run_events(
        self, run_id: str, *, after_sequence: int = 0, limit: int = 100
    ) -> tuple[list[RunEvent], bool]:
        """Read the next ordered event page after an inclusive cursor."""
        if after_sequence < 0:
            raise ValueError("after_sequence must be non-negative")
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM run_events WHERE run_id=? AND sequence>? "
                "ORDER BY sequence ASC LIMIT ?",
                (run_id, after_sequence, limit + 1),
            ).fetchall()
        has_more = len(rows) > limit
        events = [RunEvent.model_validate_json(row["payload"]) for row in rows[:limit]]
        return events, has_more

    def get_run(self, run_id: str) -> RunRecord | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()
        return RunRecord.model_validate_json(row["payload"]) if row else None

    def save_team(self, team: Team) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO teams(team_id,payload,created_at) VALUES(?,?,?)",
                (team.team_id, team.model_dump_json(), team.created_at.isoformat()),
            )

    def get_team(self, team_id: str) -> Team | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM teams WHERE team_id=?", (team_id,)
            ).fetchone()
        return Team.model_validate_json(row["payload"]) if row else None

    def save_snapshot(self, snapshot: TeamSnapshot) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO snapshots(snapshot_id,team_id,run_id,payload,created_at) VALUES(?,?,?,?,?)",
                (
                    snapshot.snapshot_id,
                    snapshot.team_id,
                    snapshot.run_id,
                    snapshot.model_dump_json(),
                    snapshot.created_at.isoformat(),
                ),
            )

    def get_snapshot(self, snapshot_id: str) -> TeamSnapshot | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM snapshots WHERE snapshot_id=?", (snapshot_id,)
            ).fetchone()
        return TeamSnapshot.model_validate_json(row["payload"]) if row else None

    def save_registered_agent(self, agent: RegisteredAgent) -> RegisteredAgent:
        """Persist an immutable capability identity and its versioned configuration."""
        fingerprint = agent.identity.capability_fingerprint
        canonical = json.dumps(
            normalize_capabilities(agent.configuration.capabilities),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        values = (
            agent.identity.agent_id,
            fingerprint.digest,
            fingerprint.schema_version,
            fingerprint.algorithm,
            fingerprint.capability_count,
            canonical,
            agent.identity.version,
            agent.lifecycle_state.value,
            agent.model_dump_json(),
            agent.created_at.isoformat(),
            agent.updated_at.isoformat(),
        )
        with self.database.connect() as connection:
            existing = connection.execute(
                "SELECT payload, canonical_capabilities, fingerprint_schema_version "
                "FROM registered_agents WHERE agent_id=?",
                (agent.identity.agent_id,),
            ).fetchone()
            if existing and (
                existing["canonical_capabilities"] != canonical
                or existing["fingerprint_schema_version"] != fingerprint.schema_version
            ):
                raise ValueError("registered agent capability identity is immutable")
            try:
                connection.execute(
                    "INSERT INTO registered_agents(agent_id,capability_fingerprint,fingerprint_schema_version,"
                    "fingerprint_algorithm,capability_count,canonical_capabilities,identity_version,"
                    "lifecycle_state,payload,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(agent_id) DO UPDATE SET lifecycle_state=excluded.lifecycle_state,"
                    "payload=excluded.payload,updated_at=excluded.updated_at",
                    values,
                )
            except sqlite3.IntegrityError:
                duplicate = connection.execute(
                    "SELECT payload FROM registered_agents WHERE fingerprint_schema_version=? "
                    "AND canonical_capabilities=? AND identity_version=?",
                    (fingerprint.schema_version, canonical, agent.identity.version),
                ).fetchone()
                if duplicate is None:
                    raise
                return RegisteredAgent.model_validate_json(duplicate["payload"])
        return agent

    def get_registered_agent(self, agent_id: str) -> RegisteredAgent | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM registered_agents WHERE agent_id=?", (agent_id,)
            ).fetchone()
        return RegisteredAgent.model_validate_json(row["payload"]) if row else None

    def find_registered_agents_by_fingerprint(
        self, fingerprint: CapabilityFingerprint
    ) -> list[RegisteredAgent]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM registered_agents WHERE fingerprint_schema_version=? "
                "AND fingerprint_algorithm=? AND capability_fingerprint=? AND capability_count=? "
                "ORDER BY identity_version DESC, created_at ASC, agent_id ASC",
                (
                    fingerprint.schema_version,
                    fingerprint.algorithm,
                    fingerprint.digest,
                    fingerprint.capability_count,
                ),
            ).fetchall()
        return [RegisteredAgent.model_validate_json(row["payload"]) for row in rows]

    def list_registered_agents(
        self, *, include_archived: bool = False, limit: int = 100
    ) -> list[RegisteredAgent]:
        with self.database.connect() as connection:
            if include_archived:
                rows = connection.execute(
                    "SELECT payload FROM registered_agents ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT payload FROM registered_agents WHERE lifecycle_state!='archived' "
                    "ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [RegisteredAgent.model_validate_json(row["payload"]) for row in rows]

    def clear_agent_registry(self) -> dict[str, int]:
        """Remove registered definitions and their performance history."""
        with self.database.connect() as connection:
            history_count = connection.execute(
                "DELETE FROM agent_execution_history"
            ).rowcount
            agent_count = connection.execute("DELETE FROM registered_agents").rowcount
        return {
            "deleted_agents": max(0, agent_count),
            "deleted_executions": max(0, history_count),
        }

    def update_registered_agent_state(
        self, agent_id: str, state: AgentLifecycleState
    ) -> RegisteredAgent | None:
        agent = self.get_registered_agent(agent_id)
        if agent is None:
            return None
        updated = agent.model_copy(
            update={"lifecycle_state": state, "updated_at": datetime.now(timezone.utc)}
        )
        return self.save_registered_agent(updated)

    def save_agent_execution(self, record: AgentExecutionRecord) -> None:
        """Append one safe attempt result without mutating the reusable agent definition."""
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO agent_execution_history(execution_id,run_id,task_id,agent_id,status,"
                "duration_ms,model_calls,tool_calls,tool_failures,capability_keys,error_class,completed_at,"
                "prompt_tokens,completion_tokens,reported_cost_usd) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    record.execution_id,
                    record.run_id,
                    record.task_id,
                    record.agent_id,
                    record.status,
                    record.duration_ms,
                    record.model_calls,
                    record.tool_calls,
                    record.tool_failures,
                    json.dumps(record.capability_keys, separators=(",", ":")),
                    record.error_class,
                    record.completed_at.isoformat(),
                    record.prompt_tokens,
                    record.completion_tokens,
                    record.reported_cost_usd,
                ),
            )

    def list_agent_execution_history(
        self, agent_id: str, *, limit: int = 50
    ) -> list[AgentExecutionRecord]:
        bounded_limit = max(1, min(limit, 200))
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT execution_id,run_id,task_id,agent_id,status,duration_ms,model_calls,"
                "tool_calls,tool_failures,capability_keys,error_class,completed_at,"
                "prompt_tokens,completion_tokens,reported_cost_usd "
                "FROM agent_execution_history WHERE agent_id=? "
                "ORDER BY completed_at DESC, execution_id DESC LIMIT ?",
                (agent_id, bounded_limit),
            ).fetchall()
        records = []
        for row in rows:
            data = dict(row)
            data["capability_keys"] = json.loads(data["capability_keys"] or "[]")
            records.append(AgentExecutionRecord.model_validate(data))
        return records

    def get_agent_performance_summaries(
        self, agent_ids: list[str] | None = None
    ) -> dict[str, AgentPerformanceSummary]:
        """Aggregate measured attempts; use a Beta(2,2) prior to temper small samples."""
        if agent_ids == []:
            return {}
        where_clause = ""
        parameters: tuple[object, ...] = ()
        if agent_ids is not None:
            placeholders = ",".join("?" for _ in agent_ids)
            where_clause = f" WHERE agent_id IN ({placeholders})"
            parameters = tuple(agent_ids)
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT agent_id,COUNT(*) AS attempted_count,"
                "SUM(CASE WHEN status='succeeded' THEN 1 ELSE 0 END) AS succeeded_count,"
                "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed_count,"
                "AVG(duration_ms) AS average_duration_ms,SUM(model_calls) AS model_calls,"
                "AVG(CASE WHEN prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL "
                "THEN prompt_tokens END) AS average_prompt_tokens,"
                "AVG(CASE WHEN prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL "
                "THEN completion_tokens END) AS average_completion_tokens,"
                "COUNT(CASE WHEN prompt_tokens IS NOT NULL AND completion_tokens IS NOT NULL "
                "THEN 1 END) AS token_usage_attempt_count,"
                "SUM(tool_calls) AS tool_calls,SUM(tool_failures) AS tool_failures,"
                "MAX(completed_at) AS last_execution_at FROM agent_execution_history"
                + where_clause
                + " GROUP BY agent_id",
                parameters,
            ).fetchall()
            capability_rows = connection.execute(
                "SELECT agent_id,status,capability_keys FROM agent_execution_history"
                + where_clause,
                parameters,
            ).fetchall()
        capability_counts: dict[str, dict[str, dict[str, int]]] = {}
        for row in capability_rows:
            agent_id = str(row["agent_id"])
            try:
                keys = json.loads(row["capability_keys"] or "[]")
            except ValueError:
                keys = []
            if not isinstance(keys, list):
                continue
            for key in set(item for item in keys if isinstance(item, str)):
                counts = capability_counts.setdefault(agent_id, {}).setdefault(
                    key,
                    {"attempted_count": 0, "succeeded_count": 0, "failed_count": 0},
                )
                counts["attempted_count"] += 1
                status_key = "succeeded_count" if row["status"] == "succeeded" else "failed_count"
                counts[status_key] += 1
        summaries: dict[str, AgentPerformanceSummary] = {}
        for row in rows:
            attempted = int(row["attempted_count"])
            succeeded = int(row["succeeded_count"])
            summaries[str(row["agent_id"])] = AgentPerformanceSummary(
                attempted_count=attempted,
                succeeded_count=succeeded,
                failed_count=int(row["failed_count"]),
                success_rate=succeeded / attempted if attempted else None,
                reliability_score=(succeeded + 2) / (attempted + 4),
                average_duration_ms=(
                    round(float(row["average_duration_ms"]))
                    if row["average_duration_ms"] is not None
                    else None
                ),
                model_calls=int(row["model_calls"]),
                average_prompt_tokens=(
                    float(row["average_prompt_tokens"])
                    if row["average_prompt_tokens"] is not None
                    else None
                ),
                average_completion_tokens=(
                    float(row["average_completion_tokens"])
                    if row["average_completion_tokens"] is not None
                    else None
                ),
                token_usage_attempt_count=int(row["token_usage_attempt_count"]),
                tool_calls=int(row["tool_calls"]),
                tool_failures=int(row["tool_failures"]),
                last_execution_at=row["last_execution_at"],
                capability_success_rates=[
                    CapabilityPerformanceSummary(
                        capability_key=key,
                        attempted_count=counts["attempted_count"],
                        succeeded_count=counts["succeeded_count"],
                        failed_count=counts["failed_count"],
                        success_rate=(
                            counts["succeeded_count"] / counts["attempted_count"]
                            if counts["attempted_count"]
                            else None
                        ),
                    )
                    for key, counts in sorted(
                        capability_counts.get(str(row["agent_id"]), {}).items()
                    )
                ],
            )
        for agent_id in agent_ids or []:
            summaries.setdefault(agent_id, AgentPerformanceSummary())
        return summaries

    def save_token(self, token: ResumeTokenRecord) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO resume_tokens(token_id,token_hash,snapshot_id,payload,created_at) VALUES(?,?,?,?,?)",
                (
                    token.token_id,
                    token.token_hash,
                    token.snapshot_id,
                    token.model_dump_json(),
                    token.created_at.isoformat(),
                ),
            )

    def get_token_by_hash(self, token_hash: str) -> ResumeTokenRecord | None:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT payload FROM resume_tokens WHERE token_hash=?", (token_hash,)
            ).fetchone()
        return ResumeTokenRecord.model_validate_json(row["payload"]) if row else None

    def save_evaluation(self, evaluation: EvaluationRecord) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO evaluations(evaluation_id,case_id,payload,created_at) VALUES(?,?,?,?)",
                (
                    evaluation.evaluation_id,
                    evaluation.case_id,
                    evaluation.model_dump_json(),
                    evaluation.created_at.isoformat(),
                ),
            )

    def add_knowledge_chunk(
        self, chunk_id: str, company_id: str | None, payload: dict[str, object]
    ) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO knowledge_chunks(chunk_id,company_id,payload,created_at) VALUES(?,?,?,?)",
                (chunk_id, company_id, json.dumps(payload), now_iso()),
            )

    def search_knowledge(
        self, query: str, company_id: str | None, top_k: int = 8
    ) -> list[dict[str, object]]:
        """Rank knowledge chunks by weighted term relevance.

        A raw substring count treats every match as equally important, so a
        chunk that repeats a common word outranks a chunk that answers the
        actual question. Scoring here therefore:
          * drops stop words and very short terms,
          * weights rarer terms higher (inverse document frequency),
          * gives title matches more weight than body matches,
          * rewards multi-word phrase matches (title phrase above body phrase),
          * favours company-specific chunks over shared ones.
        """
        terms = _query_terms(query)
        phrases = _query_phrases(query)
        if not terms:
            return []
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM knowledge_chunks WHERE company_id IS NULL OR company_id=?",
                (company_id,),
            ).fetchall()

        documents: list[tuple[dict[str, object], str, str]] = []
        for row in rows:
            payload = json.loads(row["payload"])
            body = str(payload.get("text", "")).lower()
            title = str(payload.get("title") or payload.get("source_name") or "").lower()
            documents.append((payload, title, body))

        document_frequency: dict[str, int] = {}
        for _, _, body in documents:
            for term in terms:
                if term in body:
                    document_frequency[term] = document_frequency.get(term, 0) + 1

        total = max(1, len(documents))
        scored: list[tuple[float, dict[str, object]]] = []
        for payload, title, body in documents:
            score = 0.0
            matched = 0
            for term in terms:
                occurrences = body.count(term)
                if not occurrences and term not in title:
                    continue
                matched += 1
                idf = math.log((total + 1) / (document_frequency.get(term, 0) + 1)) + 1.0
                # Saturating term frequency keeps one repetitive chunk on top.
                contribution = idf * (occurrences / (occurrences + 1.5))
                if term in title:
                    contribution += idf * 1.0
                score += contribution
            if not matched:
                continue
            # Reward chunks that match more of the distinct query terms.
            score *= 1.0 + (matched / len(terms) - 1.0) * 0.35
            # An exact phrase hit is a much stronger signal than loose terms.
            # A phrase in the title outranks a phrase buried in the body: the
            # title states the chunk's own topic, the body merely mentions it.
            for phrase in phrases:
                if phrase in title:
                    score += 3.0
                elif phrase in body:
                    score += 2.0
            if company_id and payload.get("company_id") == company_id:
                score *= 1.2
            scored.append((score, payload))
        return [
            payload
            for _, payload in sorted(scored, key=lambda item: (-item[0], str(item[1].get("chunk_id"))))[
                :top_k
            ]
        ]

    def get_all_knowledge_chunks(self, company_id: str | None = None) -> list[dict[str, object]]:
        with self.database.connect() as connection:
            if company_id:
                rows = connection.execute(
                    "SELECT chunk_id, company_id, payload, created_at FROM knowledge_chunks WHERE company_id=?",
                    (company_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT chunk_id, company_id, payload, created_at FROM knowledge_chunks ORDER BY created_at DESC LIMIT 100"
                ).fetchall()
        results = []
        for row in rows:
            data = json.loads(row["payload"])
            data["company_id"] = row["company_id"]
            data["created_at"] = row["created_at"]
            results.append(data)
        return results

    def list_active_runs(self) -> list[RunRecord]:
        """Return all nonterminal runs for API startup recovery."""
        active_statuses = (
            RunStatus.accepted.value,
            RunStatus.planning.value,
            RunStatus.executing.value,
            RunStatus.paused.value,
            RunStatus.verifying.value,
        )
        placeholders = ",".join("?" for _ in active_statuses)
        with self.database.connect() as connection:
            rows = connection.execute(
                f"SELECT payload FROM runs WHERE status IN ({placeholders}) ORDER BY created_at ASC",
                active_statuses,
            ).fetchall()
        return [RunRecord.model_validate_json(row["payload"]) for row in rows]

    def list_runs(self, limit: int = 20) -> list[RunRecord]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [RunRecord.model_validate_json(row["payload"]) for row in rows]
