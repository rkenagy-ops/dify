from unittest.mock import MagicMock, patch

from sqlalchemy.orm import Session, scoped_session, sessionmaker

from configs import dify_config
from controllers.web import site as site_module
from enums import DeploymentEdition
from extensions.storage.storage_type import StorageType
from models.account import Tenant
from models.enums import EndUserType
from models.model import App, AppMode, CustomizeTokenStrategy, EndUser, IconType, Site
from services.entities.feature_entities import FeatureModel


def test_app_site_api_returns_legacy_agent_compatible_mode(
    sqlite_session: Session,
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    tenant = Tenant(name="Web Tenant")
    tenant.id = "tenant-id"
    app_model = App(
        id="app-id",
        tenant_id=tenant.id,
        name="Agent Chat App",
        mode=AppMode.AGENT_CHAT,
        enable_site=True,
        enable_api=False,
    )
    end_user = EndUser(
        id="end-user-id",
        tenant_id=tenant.id,
        app_id=app_model.id,
        type=EndUserType.BROWSER,
        name="Web User",
        session_id="browser-session",
    )
    site = Site(
        app_id=app_model.id,
        title="Agent Chat Site",
        default_language="en-US",
        customize_token_strategy=CustomizeTokenStrategy.UUID,
        code="agent-chat-site",
    )
    sqlite_session.add_all([tenant, app_model, end_user, site])
    sqlite_session.commit()
    session_proxy = scoped_session(sqlite_session_factory)
    response = MagicMock()
    response.model_dump.return_value = {"mode": AppMode.AGENT_CHAT}

    with (
        patch.object(site_module.db, "session", session_proxy),
        patch.object(site_module.FeatureService, "get_features", return_value=FeatureModel(can_replace_logo=False)),
        patch.object(site_module, "_build_site_icon_url", return_value=None),
        patch.object(site_module.WebAppSiteResponse, "from_app_site", return_value=response) as mock_from_app_site,
    ):
        result = site_module.AppSiteApi().get(app_model, end_user)

    session_proxy.remove()
    assert result["mode"] == AppMode.AGENT_CHAT
    mock_from_app_site.assert_called_once()
    call_kwargs = mock_from_app_site.call_args.kwargs
    assert call_kwargs["tenant"].id == tenant.id
    assert call_kwargs["app_model"] is app_model
    assert call_kwargs["mode"] == AppMode.AGENT_CHAT
    assert call_kwargs["site"].id == site.id
    assert call_kwargs["end_user_id"] == end_user.id
    assert call_kwargs["features"] == FeatureModel(can_replace_logo=False)
    assert call_kwargs["can_replace_logo"] is False
    assert call_kwargs["icon_url"] is None


def test_build_site_icon_url_uses_s3_presigned_url() -> None:
    site = Site(
        icon_type=IconType.IMAGE,
        icon="11111111-1111-4111-8111-111111111111",
    )

    with (
        patch.object(dify_config, "DEPLOYMENT_EDITION", DeploymentEdition.CLOUD),
        patch.object(dify_config, "STORAGE_TYPE", StorageType.S3),
        patch.object(site_module, "db") as mock_db,
        patch.object(site_module, "FileService") as mock_file_service,
        patch.object(site_module, "build_icon_url") as mock_build_icon_url,
    ):
        mock_file_service.return_value.get_file_presigned_url.return_value = (
            "https://s3.example.com/icon.png?signature=test"
        )

        result = site_module._build_site_icon_url(site=site, tenant_id="tenant-id")

    assert result == "https://s3.example.com/icon.png?signature=test"
    mock_file_service.assert_called_once_with(mock_db.engine)
    mock_file_service.return_value.get_file_presigned_url.assert_called_once_with(
        file_id="11111111-1111-4111-8111-111111111111",
        tenant_id="tenant-id",
    )
    mock_build_icon_url.assert_not_called()


def test_build_site_icon_url_keeps_preview_url_for_self_hosted_s3() -> None:
    site = Site(
        icon_type=IconType.IMAGE,
        icon="11111111-1111-4111-8111-111111111111",
    )

    with (
        patch.object(dify_config, "DEPLOYMENT_EDITION", DeploymentEdition.COMMUNITY),
        patch.object(dify_config, "STORAGE_TYPE", StorageType.S3),
        patch.object(site_module, "FileService") as mock_file_service,
        patch.object(site_module, "build_icon_url", return_value="https://api.example.com/files/icon/file-preview"),
    ):
        result = site_module._build_site_icon_url(site=site, tenant_id="tenant-id")

    assert result == "https://api.example.com/files/icon/file-preview"
    mock_file_service.assert_not_called()


def test_build_site_icon_url_keeps_preview_url_for_non_s3_storage() -> None:
    site = Site(
        icon_type=IconType.IMAGE,
        icon="11111111-1111-4111-8111-111111111111",
    )

    with (
        patch.object(dify_config, "DEPLOYMENT_EDITION", DeploymentEdition.CLOUD),
        patch.object(dify_config, "STORAGE_TYPE", StorageType.LOCAL),
        patch.object(site_module, "FileService") as mock_file_service,
        patch.object(site_module, "build_icon_url", return_value="https://api.example.com/files/icon/file-preview"),
    ):
        result = site_module._build_site_icon_url(site=site, tenant_id="tenant-id")

    assert result == "https://api.example.com/files/icon/file-preview"
    mock_file_service.assert_not_called()
