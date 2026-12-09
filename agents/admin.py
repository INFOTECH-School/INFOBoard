from django.contrib import admin

from .models import AgentToken


@admin.register(AgentToken)
class AgentTokenAdmin(admin.ModelAdmin):
    list_display = ('name', 'display_prefix', 'user', 'created_at', 'last_used_at')
    search_fields = ('name', 'prefix', 'user__username')
    readonly_fields = ('prefix', 'created_at', 'last_used_at')
    exclude = ('token_hash', 'token_encrypted')
    actions = ['revoke_tokens']

    @admin.action(description='Unieważnij (usuń) zaznaczone tokeny')
    def revoke_tokens(self, request, queryset):
        queryset.delete()
