"""Unit tests for convert-to-workflow endpoint."""

from __future__ import annotations

from inspect import unwrap
from types import SimpleNamespace

import pytest
from flask import Flask

from controllers.console.app import workflow as workflow_module
from controllers.console.app.workflow import ConvertToWorkflowApi
from models.account import Account
from models.model import App, AppMode


def _app(app_id: str) -> App:
    return App(
        id=app_id,
        tenant_id="tenant-1",
        name="Workflow app",
        description="",
        mode=AppMode.WORKFLOW,
        enable_site=True,
        enable_api=True,
        max_active_requests=0,
    )


class TestConvertToWorkflowApi:
    @pytest.fixture
    def api(self):
        return workflow_module.ConvertToWorkflowApi()

    def test_convert_to_workflow_attaches_permission_keys_when_rbac_enabled(
        self, api: ConvertToWorkflowApi, app: Flask, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        method = unwrap(api.post)

        monkeypatch.setattr(
            workflow_module,
            "WorkflowService",
            lambda: SimpleNamespace(convert_to_workflow=lambda **_kwargs: _app("new-app-1")),
        )
        monkeypatch.setattr(
            workflow_module,
            "get_app_permission_keys",
            lambda tenant_id, account_id, app_id: ["app.acl.view_layout", "app.acl.edit"],
        )

        with app.test_request_context(
            "/console/api/apps/app-1/convert-to-workflow",
            method="POST",
            json={},
        ):
            current_user = Account(name="User", email="user@example.com")
            current_user.id = "u1"
            response = method(
                api,
                current_tenant_id="tenant-1",
                current_user=current_user,
                app_model=_app("app-1"),
            )

        assert response["new_app_id"] == "new-app-1"
        assert response["permission_keys"] == ["app.acl.view_layout", "app.acl.edit"]
