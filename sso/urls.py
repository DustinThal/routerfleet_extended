from django.urls import path

from .views import (
    RouterFleetOIDCCallbackView,
    RouterFleetOIDCRequestView,
    view_sso_login,
    view_sso_settings,
)

urlpatterns = [
    path('sso/settings/', view_sso_settings, name='sso_settings'),
    path('sso/login/', view_sso_login, name='sso_login'),
    path('oidc/authenticate/', RouterFleetOIDCRequestView.as_view(),
         name='oidc_authentication_init'),
    path('oidc/callback/', RouterFleetOIDCCallbackView.as_view(),
         name='oidc_authentication_callback'),
]
