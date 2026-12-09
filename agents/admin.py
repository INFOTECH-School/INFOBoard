from django.contrib import admin

from .models import AgentToken


@admin.register(AgentToken)
class AgentTokenAdmin(admin.ModelAdmin):
    list_display = ('name', 'display_prefix', 'user', 'created_at', 'last_used_at', 'revoked_at')
    list_filter = ('revoked_at',)
    search_fields = ('name', 'prefix', 'user__username')
    readonly_fields = ('prefix', 'token_hash', 'created_at', 'last_used_at')
    actions = ['revoke_tokens']

    @admin.action(description='Unieważnij zaznaczone tokeny')
    def revoke_tokens(self, request, queryset):
        for token in queryset:
            token.revoke()
