from rest_framework import serializers

from .models import RequestTimingLog


class RequestTimingLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = RequestTimingLog
        fields = [
            "id",
            "method",
            "path",
            "query_string",
            "status_code",
            "duration_ms",
            "client_ip",
            "created_at",
        ]


class RequestTimingSummarySerializer(serializers.Serializer):
    total_requests = serializers.IntegerField()
    avg_duration_ms = serializers.FloatField()
    max_duration_ms = serializers.FloatField()
    min_duration_ms = serializers.FloatField()
