from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from models.agent import (
    Agent,
    AgentConfigDraft,
    AgentConfigDraftType,
    AgentConfigSnapshot,
    AgentConfigVersionKind,
    AgentHomeSnapshot,
    AgentScope,
    AgentSource,
    AgentStatus,
    AgentWorkingResourceStatus,
    AgentWorkspace,
    AgentWorkspaceBinding,
    AgentWorkspaceOwnerType,
)
from models.agent_config_entities import AgentSoulConfig
from services.agent.errors import AgentBuildSandboxNotFoundError
from services.agent.home_snapshot_service import AgentHomeSnapshotService, validate_home_snapshot_binding


def _build_draft(*, home_snapshot_id: str | None = "home-old") -> AgentConfigDraft:
    return AgentConfigDraft(
        id="build-1",
        tenant_id="tenant-1",
        agent_id="agent-1",
        draft_type=AgentConfigDraftType.DEBUG_BUILD,
        account_id="account-1",
        draft_owner_key="account-1",
        home_snapshot_id=home_snapshot_id,
        agent_workspace_binding_id="binding-1",
        config_snapshot=AgentSoulConfig(),
    )


def _client(*, snapshot_ref: str = "snapshot-ref-1") -> MagicMock:
    client = MagicMock()
    client.create_home_snapshot_from_binding_sync.return_value = SimpleNamespace(snapshot_ref=snapshot_ref)
    return client


def test_validate_home_snapshot_binding_accepts_default_home_without_ledger_lookup(unbound_session: Session) -> None:
    validate_home_snapshot_binding(
        session=unbound_session,
        agent=Agent(id="agent-1"),
        home_snapshot_id=None,
    )


def _persist_build_binding(
    session: Session,
    *,
    app_id: str,
    backing_app_id: str | None,
    base_home_snapshot_id: str | None = "home-old",
) -> None:
    runtime_app_id = backing_app_id or app_id
    session.add_all(
        [
            Agent(
                id="agent-1",
                tenant_id="tenant-1",
                name="Builder",
                scope=AgentScope.ROSTER,
                source=AgentSource.AGENT_APP,
                status=AgentStatus.ACTIVE,
                app_id=app_id,
                backing_app_id=backing_app_id,
            ),
            AgentWorkspace(
                id="workspace-1",
                tenant_id="tenant-1",
                app_id=runtime_app_id,
                owner_type=AgentWorkspaceOwnerType.BUILD_DRAFT,
                owner_id="build-1",
                owner_scope_key="root",
                backend_workspace_ref="workspace-ref-1",
                status=AgentWorkingResourceStatus.ACTIVE,
            ),
            AgentWorkspaceBinding(
                id="binding-1",
                tenant_id="tenant-1",
                app_id=runtime_app_id,
                workspace_id="workspace-1",
                agent_id="agent-1",
                base_home_snapshot_id=base_home_snapshot_id,
                agent_config_version_id="build-1",
                agent_config_version_kind=AgentConfigVersionKind.BUILD_DRAFT,
                backend_binding_ref="binding-ref-1",
                status=AgentWorkingResourceStatus.ACTIVE,
            ),
        ]
    )
    session.commit()


@pytest.mark.parametrize(
    ("app_id", "backing_app_id", "expected_runtime_app_id"),
    [
        ("app-1", None, "app-1"),
        ("workflow-app-1", "runtime-app-1", "runtime-app-1"),
    ],
)
def test_build_apply_checkpoints_exact_active_binding(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
    app_id: str,
    backing_app_id: str | None,
    expected_runtime_app_id: str,
) -> None:
    _persist_build_binding(sqlite_session, app_id=app_id, backing_app_id=backing_app_id)
    client = _client(snapshot_ref="snapshot-ref-2")
    monkeypatch.setattr(AgentHomeSnapshotService, "_client", lambda: nullcontext(client))

    snapshot = AgentHomeSnapshotService.create_for_build_apply(
        session=sqlite_session,
        build_draft=_build_draft(),
    )
    sqlite_session.flush()

    stored = sqlite_session.scalar(select(AgentHomeSnapshot).where(AgentHomeSnapshot.id == snapshot.id))
    assert stored is snapshot
    request = client.create_home_snapshot_from_binding_sync.call_args.args[0]
    assert request.tenant_id == "tenant-1"
    assert request.agent_id == "agent-1"
    assert request.backend_binding_ref == "binding-ref-1"
    assert snapshot.snapshot_ref == "snapshot-ref-2"
    workspace = sqlite_session.get(AgentWorkspace, "workspace-1")
    assert workspace is not None
    assert workspace.app_id == expected_runtime_app_id


def test_build_apply_forwards_default_home_generation(monkeypatch: pytest.MonkeyPatch, sqlite_session: Session) -> None:
    _persist_build_binding(sqlite_session, app_id="app-1", backing_app_id=None, base_home_snapshot_id=None)
    client = _client(snapshot_ref="snapshot-ref-2")
    monkeypatch.setattr(AgentHomeSnapshotService, "_client", lambda: nullcontext(client))

    snapshot = AgentHomeSnapshotService.create_for_build_apply(
        session=sqlite_session,
        build_draft=_build_draft(home_snapshot_id=None),
    )
    sqlite_session.flush()

    assert snapshot.snapshot_ref == "snapshot-ref-2"
    assert sqlite_session.get(AgentHomeSnapshot, snapshot.id) is snapshot


def test_build_apply_fails_fast_without_source_binding(unbound_session: Session) -> None:
    build_draft = _build_draft()
    build_draft.agent_workspace_binding_id = None

    with pytest.raises(AgentBuildSandboxNotFoundError):
        AgentHomeSnapshotService.create_for_build_apply(
            session=unbound_session,
            build_draft=build_draft,
        )


def test_home_snapshot_collection_database_failure_propagates(sqlite_engine: Engine) -> None:
    error = RuntimeError("database unavailable")

    def fail_query(*_args: object) -> None:
        raise error

    event.listen(sqlite_engine, "before_cursor_execute", fail_query)
    try:
        with pytest.raises(RuntimeError) as exc_info:
            AgentHomeSnapshotService.collect_retired_home_snapshot(
                tenant_id="tenant-1",
                home_snapshot_id="home-1",
            )
    finally:
        event.remove(sqlite_engine, "before_cursor_execute", fail_query)

    assert exc_info.value is error


@pytest.mark.parametrize(
    "sqlite_session",
    [(AgentHomeSnapshot, AgentConfigDraft, AgentConfigSnapshot)],
    indirect=True,
)
def test_home_snapshot_collection_backend_failure_propagates_and_preserves_retired_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    snapshot = AgentHomeSnapshot(
        id="home-1",
        tenant_id="tenant-1",
        agent_id="agent-1",
        snapshot_ref="snapshot-ref-1",
        status=AgentWorkingResourceStatus.RETIRED,
    )
    sqlite_session.add(snapshot)
    sqlite_session.commit()
    error = RuntimeError("Agent backend unavailable")
    delete = MagicMock(side_effect=error)
    monkeypatch.setattr(AgentHomeSnapshotService, "delete", delete)

    with pytest.raises(RuntimeError) as exc_info:
        AgentHomeSnapshotService.collect_retired_home_snapshot(
            tenant_id="tenant-1",
            home_snapshot_id=snapshot.id,
        )

    assert exc_info.value is error
    with sqlite_session_factory() as observer:
        stored_snapshot = observer.get(AgentHomeSnapshot, snapshot.id)
        assert stored_snapshot is not None
        assert stored_snapshot.status is AgentWorkingResourceStatus.RETIRED


@pytest.mark.parametrize(
    "sqlite_session",
    [(AgentHomeSnapshot, AgentConfigDraft, AgentConfigSnapshot)],
    indirect=True,
)
def test_home_snapshot_collection_final_delete_failure_propagates(
    monkeypatch: pytest.MonkeyPatch,
    sqlite_session: Session,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    snapshot = AgentHomeSnapshot(
        id="home-1",
        tenant_id="tenant-1",
        agent_id="agent-1",
        snapshot_ref="snapshot-ref-1",
        status=AgentWorkingResourceStatus.RETIRED,
    )
    sqlite_session.add(snapshot)
    sqlite_session.commit()
    error = RuntimeError("database unavailable")
    delete = MagicMock()
    monkeypatch.setattr(AgentHomeSnapshotService, "delete", delete)

    def fail_commit(_session: Session) -> None:
        raise error

    event.listen(sqlite_session_factory.class_, "before_commit", fail_commit)
    try:
        with pytest.raises(RuntimeError) as exc_info:
            AgentHomeSnapshotService.collect_retired_home_snapshot(
                tenant_id="tenant-1",
                home_snapshot_id="home-1",
            )
    finally:
        event.remove(sqlite_session_factory.class_, "before_commit", fail_commit)

    assert exc_info.value is error
    delete.assert_called_once_with(snapshot_ref="snapshot-ref-1")
    with sqlite_session_factory() as observer:
        assert observer.get(AgentHomeSnapshot, "home-1") is not None
