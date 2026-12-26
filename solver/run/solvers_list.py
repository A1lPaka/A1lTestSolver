"""Какой класс решает тест при каждом выборе."""
from ..events import Listener
from ..google import GoogleSolver
from .model_solver import ModelSolver
from .settings import Settings, SolverKind
from .test_solver import TestSolver

SOLVER_CLASSES: dict[SolverKind, type[TestSolver]] = {
    SolverKind.MODEL: ModelSolver,
    SolverKind.GOOGLE: GoogleSolver,
}


def create_solver(settings: Settings, tell: Listener) -> TestSolver:
    return SOLVER_CLASSES[settings.solver](settings, tell)
