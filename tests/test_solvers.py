"""Точные расчёты: шифр сдвига, тональности, матрицы."""
import pytest

from solver.solvers import CipherSolver, LinearSystemSolver, MatrixSolver, MusicSolver, all_solvers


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


@pytest.mark.parametrize("text", [
    "Дана система {x₁ + 2x₂ − x₃ = 1; 3x₁ − x₂ + x₃ = 4; 2x₁ + x₃ = 5}, тогда |A₂| равен …",
    "Дана система { x_1 + 2·x_2 − x_3 = 1 3·x_1 − x_2 + x_3 = 4. 2·x_1 + x_3 = 5 }, тогда x_2 = …",
])
def test_linear_system(text: str) -> None:
    facts = LinearSystemSolver().facts(text)
    assert "|A| = -5" in facts and "|A1| = -4, |A2| = -9, |A3| = -17" in facts
    assert "x1 = 4/5, x2 = 9/5, x3 = 17/5" in facts and LinearSystemSolver().is_solved(text)


@pytest.mark.parametrize("text, expected", [
    ("x + y = 2; 2x + 2y = 5", "решений нет"),
    ("x + y = 2; 2x + 2y = 4", "бесконечно много"),
    ("x₁ + x₂ + x₃ = 0; x₁ − x₂ = 0", "бесконечно много"),
])
def test_number_of_solutions(text: str, expected: str) -> None:
    assert expected in LinearSystemSolver().facts("Решите систему " + text)
    assert not LinearSystemSolver().is_solved(text)


@pytest.mark.parametrize("text", [
    "x² + y = 3; x − y = 1; x + y = 5",      # не линейная
    "x = 2y; x + y = 3; x − y = 1",          # первое уравнение не разобрать
    "x₁ + x₂ = 0 … \\\\ x₁ − x₂ = 0",       # кусок не прочитан
    "a·x₁ + x₂ = 1; x₁ − x₂ = 0",            # буквы вместо чисел
])
def test_incomplete_system_is_skipped(text: str) -> None:
    assert LinearSystemSolver().facts(text) == ""


@pytest.mark.parametrize("text", ["Кто придумал шифр Цезаря?", "Кто ввёл понятие тональности?", "Столица Франции?"])
def test_knowledge_questions_give_no_hints(text: str) -> None:
    assert [solver.hint(text) for solver in all_solvers()] == [""] * len(all_solvers())
