"""Модель: разговор с Ollama, размышления, исправление ответов и действия, которые модель может вызвать."""
from .actions import AgentActions
from .model_check import check_model
from .quiz_model import QuizModel

__all__ = ["AgentActions", "QuizModel", "check_model"]
