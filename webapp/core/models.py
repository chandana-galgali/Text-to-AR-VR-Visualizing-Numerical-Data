from django.db import models


class Visualization(models.Model):
    """One text -> chart run. ``spec`` is the renderer contract (see pipeline/spec.py)."""

    input_text = models.TextField()
    spec = models.JSONField()
    chart_type = models.CharField(max_length=10)
    recommended_chart_type = models.CharField(max_length=10)
    extraction_method = models.CharField(max_length=10, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"#{self.pk} {self.chart_type}: {self.spec.get('title', '')[:60]}"
