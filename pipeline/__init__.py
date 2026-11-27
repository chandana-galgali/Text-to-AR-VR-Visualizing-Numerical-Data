"""Text -> AR/VR chart pipeline (framework independent).

Stages: ``extract`` (LLM / rules) -> ``profile.map_axes`` (X/Y mapping) ->
``recommender`` (RAG over the OGD knowledge base) -> ``spec`` (renderer JSON).
"""
from .core import PipelineError, TextToChartPipeline  # noqa: F401

__all__ = ["TextToChartPipeline", "PipelineError"]
