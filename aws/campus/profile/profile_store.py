"""Ticket-only PostgreSQL transport. Keep DB transactions out of file and model I/O."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
from threading import Lock

import psycopg
import profile_replay
from psycopg.types.json import Jsonb

CA = Path(__file__).resolve().parents[2] / "ingestion" / "supabase-ca.pem"
PIPELINES = ("campus-v1", "campus-us-sol61", "campus-us-nova-pro", "campus-us-sol-breadth")


class Store:
    """One serialized, transaction-pooled connection per one-shot task."""

    def __init__(self, db, *, pipeline="campus-v1"):
        if pipeline not in PIPELINES:
            raise ValueError("profile-pipeline")
        self.db = db
        self._schema = "private"
        self.pipeline = pipeline
        self.lock = Lock()

    def _scalar(self, statement, args=()):
        with self.lock:
            # Only internal literal statements, never a schema from a job or env.
            row, = self.db.execute(statement.replace("private.", self._schema + "."), args).fetchall()
        return row[0]

    def take(self):
        job = self._scalar("select private.campus_profile_take(%s)", (self.pipeline,))
        if job is not None and job["data"].get("pipeline") != self.pipeline:
            raise PermissionError("profile-pipeline")
        return job

    def pool_take(self, event_id):
        """No ticket while waiting. A null result retires the process."""
        if self.pipeline not in PIPELINES[1:]:
            raise PermissionError("profile-pipeline")
        job = self._scalar("select private.campus_profile_pool_take(%s)", (event_id,))
        if job is not None and job != {} and job["data"].get("pipeline") != self.pipeline:
            raise PermissionError("profile-pipeline")
        return job

    def guard(self, ticket, action, phase=None):
        return self._scalar("select private.campus_profile_guard(%s,%s,%s::integer)",
                            (ticket, action, phase))

    def directory(self, ticket):
        from written_ontology.public_names import Catalogue
        data = self._scalar("select private.campus_profile_directory(%s)", (ticket,))
        if not data:
            raise PermissionError("no-catalogue")
        return Catalogue.published(data["rows"], identities=data["identities"])

    def complete(self, ticket, report):
        return self._scalar("select private.campus_profile_complete(%s,%s)", (ticket, Jsonb(report)))

    def sol_reserve(self, ticket, units):
        return self._scalar("select private.campus_sol_reserve(%s,%s::integer)",(ticket,units))

    def sol_preview(self, ticket, proposal):
        if self._schema != "student_private" or self.pipeline != "campus-us-sol-breadth":
            raise PermissionError("student-preview-only")
        return self._scalar("select private.sol_preview(%s,%s::jsonb)", (ticket, Jsonb(proposal)))

    def sol_joint(self, ticket, pending):
        return self._scalar("select private.campus_sol_joint(%s,%s::jsonb)",
                            (ticket,Jsonb(pending) if pending is not None else None))


@contextmanager
def connect(ref, host, password, *, pipeline="campus-v1"):
    if pipeline not in PIPELINES:
        raise ValueError("profile-pipeline")
    if (not re.fullmatch(r"[a-z0-9]{20}", ref) or not password or
            not re.fullmatch(r"aws-[0-9]+-us-east-1[.]pooler[.]supabase[.]com", host)):
        raise ValueError("profile-db-binding")
    # The login only inherits the ticket API. It has no table or bucket privileges.
    student = pipeline == "campus-us-sol-breadth"
    login = "written_student_job" if student else "written_profile_job"
    worker = "written_student_worker" if student else "written_profile_worker"
    if student and ref == profile_replay.PROJECT:
        raise ValueError("student-db-binding")
    namespace = ("student_private" if student else
                 "written_profile_replay" if ref == profile_replay.PROJECT else "private")
    with psycopg.connect(host=host, port=6543, dbname="postgres", user=login+"."+ref,
                         password=password, connect_timeout=12, autocommit=True, prepare_threshold=None,
                         gssencmode="disable", sslmode="verify-full", sslrootcert=str(CA),
                         keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3) as db:
        guard = """
            select current_user='written_profile_job' and not rolsuper and not rolbypassrls
                and pg_has_role(current_user,'written_profile_worker','usage')
                and not has_table_privilege(current_user,'private.campus_profile_runs','select')
                and not has_table_privilege(current_user,'private.personality_jobs','update')
            from pg_roles where rolname=current_user
        """.replace("private.", namespace + ".").replace("written_profile_job", login).replace(
            "written_profile_worker", worker)
        if student:
            # Check the student delivery contract before taking a lease or
            # spending a call. A partially upgraded server cannot stage a deck.
            guard += """
                and not pg_has_role(current_user,'written_profile_worker','member')
                and has_function_privilege(current_user,
                    to_regprocedure('student_private.sol_preview(uuid,jsonb)'), 'execute')
            """
            if os.getenv("WRITTEN_STUDENT_LUNA_WORKERS") == "4":
                guard += """
                    and position('luna_send:' in pg_get_functiondef(
                        'student_private.campus_profile_guard(uuid,text,integer)'::regprocedure)) > 0
                """
        limited = db.execute(guard).fetchone()
        if limited != (True,):
            raise PermissionError("profile-role")
        store = Store(db, pipeline=pipeline)
        store._schema = namespace
        yield store
