from django.contrib import admin

from .models import Visualization


@admin.register(Visualization)
class VisualizationAdmin(admin.ModelAdmin):
    list_display = ("id", "chart_type", "recommended_chart_type", "extraction_method", "created_at")
    list_filter = ("chart_type", "extraction_method")
    search_fields = ("input_text",)
