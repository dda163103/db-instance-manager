from django.contrib import admin

from .models import RequestTimingLog


@admin.register(RequestTimingLog)
class RequestTimingLogAdmin(admin.ModelAdmin):
    list_display = ("id", "method", "path", "status_code", "duration_ms", "client_ip", "created_at")
    list_filter = ("method", "status_code")
    search_fields = ("path", "client_ip")
    readonly_fields = ("method", "path", "query_string", "status_code", "duration_ms", "client_ip", "created_at")
