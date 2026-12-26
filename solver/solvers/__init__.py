"""Точные расчёты без модели."""
from .base import FactSolver
from .cipher import CipherSolver
from .linear_system import LinearSystemSolver
from .matrix import MatrixSolver
from .music import MusicSolver

__all__ = ["CipherSolver", "FactSolver", "LinearSystemSolver", "MatrixSolver", "MusicSolver", "all_solvers"]


def all_solvers() -> list[FactSolver]:
    """Все расчёты в том порядке, в котором их подсказки идут в вопросе."""
    return [MusicSolver(), MatrixSolver(), LinearSystemSolver(), CipherSolver()]
