"""Developer-productivity metrics: onboarding signals, DORA, SPACE and DX Core 4.

Every metric is a `Metric` with a framework, a dimension and a source, so the
same snapshot can feed a dashboard, OpenTelemetry, Splunk or a webhook.
"""

from .model import Metric, MetricsSnapshot

__all__ = ["Metric", "MetricsSnapshot"]
