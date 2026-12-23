"""Точные расчёты: шифр сдвига, тональности, матрицы."""
import pytest

from solver.solvers import CipherSolver, MatrixSolver, MusicSolver, all_solvers


def test_cipher_with_known_shift() -> None:
    facts = CipherSolver().facts("Расшифруйте слово шифром Цезаря со сдвигом на 3: ТУЛЕЗХ")
    assert "на 3 назад — ПРИВЕТ" in facts


def test_cipher_without_shift_lists_all() -> None:
    assert "3 — HELLO" in CipherSolver().facts("Шифр Цезаря, сдвиг неизвестен. Расшифруйте KHOOR")


def test_music_key() -> None:
    facts = MusicSolver().facts("Назовите параллельную тональность ля мажор")
    assert "знаков при ключе — 3 диез." in facts and "параллельная тональность — фа-диез минор" in facts


def test_matrix_determinant_and_minor_sum() -> None:
    facts = MatrixSolver().facts("Найдите определитель и сумму миноров M_12 + M_21 матрицы A = [[2, 3], [4, −5]]")
    assert "матрица A: определитель = -22" in facts and "M_12 + M_21 = 7" in facts


def test_matrix_with_letters_is_skipped() -> None:
    assert MatrixSolver().facts("Определитель [[a, b], [1, 2]]") == ""


@pytest.mark.parametrize("text", ["Кто придумал шифр Цезаря?", "Кто ввёл понятие тональности?", "Столица Франции?"])
def test_knowledge_questions_give_no_hints(text: str) -> None:
    assert [solver.hint(text) for solver in all_solvers()] == ["", "", ""]
