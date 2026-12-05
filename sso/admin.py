from django.contrib import admin

from .models import OIDCConfiguration, OIDCIdentity


@admin.register(OIDCConfiguration)
class OIDCConfigurationAdmin(admin.ModelAdmin):
    list_display = ('name', 'enabled', 'issuer_url', 'client_id', 'updated')
    list_filter = ('enabled',)
    search_fields = ('name', 'issuer_url', 'client_id')
    # The secret is never rendered in the admin either.
    exclude = ('client_secret',)


@admin.register(OIDCIdentity)
class OIDCIdentityAdmin(admin.ModelAdmin):
    list_display = ('user', 'issuer', 'subject', 'updated')
    search_fields = ('user__username', 'issuer', 'subject')
    readonly_fields = ('created', 'updated')
