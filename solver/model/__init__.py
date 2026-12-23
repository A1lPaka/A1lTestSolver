"""Модель: разговор с Ollama, размышления, исправление ответов и действия, которые модель может вызвать."""
from .actions import AgentActions
from .quiz_model import QuizModel

__all__ = ["AgentActions", "QuizModel"]
