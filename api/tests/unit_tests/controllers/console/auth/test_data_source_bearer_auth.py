from __future__ import annotations

from datetime import UTC, datetime
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy.orm import Session

from controllers.console.auth.data_source_bearer_auth import (
    ApiKeyAuthBindingPayload,
    ApiKeyAuthDataSource,
    ApiKeyAuthDataSourceBinding,
    ApiKeyAuthDataSourceBindingDelete,
)
from models.source import DataSourceApiKeyAuthBinding


def test_list_data_source_auth_uses_injected_tenant_id(sqlite_session: Session) -> None:
    api = ApiKeyAuthDataSource()
    method = unwrap(api.get)
    binding = DataSourceApiKeyAuthBinding(tenant_id="tenant-1", category="api_key", provider="custom", disabled=False)
    binding.id = "binding-1"
    binding.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    binding.updated_at = datetime(2026, 1, 2, tzinfo=UTC)
    decoy = DataSourceApiKeyAuthBinding(tenant_id="tenant-2", category="api_key", provider="decoy", disabled=False)
    decoy.id = "binding-2"
    decoy.created_at = datetime(2026, 1, 1, tzinfo=UTC)
    decoy.updated_at = datetime(2026, 1, 2, tzinfo=UTC)
    sqlite_session.add_all([binding, decoy])
    sqlite_session.flush()

    with patch(
        "controllers.console.auth.data_source_bearer_auth.db",
        SimpleNamespace(session=lambda: sqlite_session),
    ):
        result = method(api, "tenant-1")

    assert len(result["sources"]) == 1
    assert result["sources"][0]["id"] == "binding-1"
    assert result["sources"][0]["provider"] == "custom"


def test_create_data_source_auth_binding_uses_injected_tenant_id(sqlite_session: Session) -> None:
    api = ApiKeyAuthDataSourceBinding()
    method = unwrap(api.post)
    payload = {
        "category": "api_key",
        "provider": "custom",
        "credentials": {"auth_type": "api_key", "config": {"api_key": "secret"}},
    }
    req_data = ApiKeyAuthBindingPayload.model_validate(payload)

    with (
        patch(
            "controllers.console.auth.data_source_bearer_auth.db",
            SimpleNamespace(session=lambda: sqlite_session),
        ),
        patch("controllers.console.auth.data_source_bearer_auth.ApiKeyAuthService.validate_api_key_auth_args"),
        patch("controllers.console.auth.data_source_bearer_auth.ApiKeyAuthService.create_provider_auth") as create_auth,
    ):
        result, status = method(api, req_data, "tenant-1")

    create_auth.assert_called_once_with("tenant-1", payload, session=sqlite_session)
    assert result == {"result": "success"}
    assert status == 200


def test_delete_data_source_auth_binding_uses_injected_tenant_id(sqlite_session: Session) -> None:
    api = ApiKeyAuthDataSourceBindingDelete()
    method = unwrap(api.delete)

    with (
        patch(
            "controllers.console.auth.data_source_bearer_auth.db",
            SimpleNamespace(session=lambda: sqlite_session),
        ),
        patch(
            "controllers.console.auth.data_source_bearer_auth.ApiKeyAuthService.delete_provider_auth"
        ) as delete_provider_auth,
    ):
        result, status = method(api, "tenant-1", "binding-1")

    delete_provider_auth.assert_called_once_with("tenant-1", "binding-1", session=sqlite_session)
    assert result == ""
    assert status == 204
