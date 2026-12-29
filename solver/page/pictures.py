"""Картинки в вопросах: снимки для модели и чтение текста с картинки."""
import asyncio
import base64
import logging

import ollama

from ..page_js import _BADGES_JS
from ..questions import Question
from ..run.settings import Settings
from .picture_labels import PictureLabels
from .picture_text import enlarge, plain_latex, question_only

_MAX_SNAPSHOTS = 2       # снимков за один шаг модели
_READ_TIMEOUT = 45
_READ_TASK = (
    "Перепиши дословно весь текст с картинки. Матрицу пиши по строкам: [[a, b], [c, d]]; минус перед "
    "числом — это его знак, в каждой строке матрицы одинаковое количество чисел. Индексы пиши так: M_12. "
    "Не решай и ничего не добавляй от себя.")


class PictureReader:
    """Делает то, без чего модель не увидит картинку: снимок вопроса или текст, переписанный с картинки."""

    def __init__(self, labels: PictureLabels, settings: Settings) -> None:
        self._labels = labels
        self._settings = settings

    async def read_text(self, number: int, question: Question) -> str:
        """Вопрос целиком на картинке: модель сначала просто переписывает его текстом. Дальше это обычный вопрос —
        работают размышления (со снимком они зацикливаются), конспект и поиск. '' — не вышло, останется снимок."""
        text = ""
        shot = await self._snapshot(question, question.picture.close_up_id or question.picture.block_id
                                    or question.options_box_id)
        if shot:
            try:
                text = question_only(plain_latex(await self._ask_model(shot)))[:900]
            except Exception as e:
                logging.info("Картинку вопроса прочитать не удалось: %s", str(e)[:100])
        if len(text) < 8:
            return ""
        logging.info("🔠 В%d: вопрос на картинке, прочитано: %s", number, text)
        return text

    async def take_snapshots(self, questions: list[Question]) -> list[str]:
        """Снимки вопросов с картинками (JPEG в base64). Заодно подписывает картинки поиском."""
        snapshots: list[str] = []
        if not self._settings.picture_snapshots:
            return snapshots
        for number, question in enumerate(questions, 1):
            if len(snapshots) >= _MAX_SNAPSHOTS:
                break
            if question.options_are_pictures:
                shot = await self._snapshot_options(number, question)
            elif question.picture.block_id:
                shot = await self._snapshot_question(number, question)
            else:
                continue
            if shot:
                snapshots.append(shot)
        return snapshots

    async def _snapshot_options(self, number: int, question: Question) -> str | None:
        await self._labels.label_options(number, question)
        shot = await self._snapshot(question, question.options_box_id, [option.id for option in question.options])
        if shot:
            logging.info("🖼️  В%d: варианты — картинки, прикладываю снимок с номерами.", number)
        return shot

    async def _snapshot_question(self, number: int, question: Question) -> str | None:
        await self._labels.label_question(number, question)
        shot = await self._snapshot(question, question.picture.block_id)
        if shot:
            question.picture.is_attached = True
            logging.info("🖼️  В%d: в вопросе картинка — прикладываю снимок вопроса.", number)
        return shot

    async def _snapshot(self, question: Question, block_id: str, numbered_ids: list[str] | None = None) -> str | None:
        """Снимок блока страницы; на элементах numbered_ids на время снимка появляются красные номера."""
        ids = numbered_ids or []
        try:
            await question.frame.evaluate(_BADGES_JS, [ids, bool(ids)])
            return await self._shoot(question, block_id)
        except Exception as e:
            logging.info("Снимок вопроса не получился: %s", (str(e) or repr(e)).splitlines()[0][:100])
            return None
        finally:
            try:
                await question.frame.evaluate(_BADGES_JS, [[], False])
            except Exception:
                pass

    @staticmethod
    async def _shoot(question: Question, block_id: str) -> str | None:
        block = question.frame.locator(f'[data-qa="{block_id}"]').first
        box = await block.bounding_box()
        if not box or box["height"] > 3000:
            return None
        has_small_print = question.picture.holds_question or question.picture.holds_codes or box["height"] < 400
        data = await block.screenshot(type="jpeg", quality=90 if has_small_print else 60, scale="css", timeout=6000)
        if has_small_print and box["width"] < 1000 and box["height"] < 700:
            data = await asyncio.to_thread(enlarge, data)   # мелкие индексы и минусы иначе не разобрать
        return base64.b64encode(data).decode()

    async def _ask_model(self, shot: str) -> str:
        reply = await asyncio.wait_for(ollama.AsyncClient().chat(
            model=self._settings.model, think=False, keep_alive="2m",
            options={"num_ctx": self._settings.context_tokens, "num_predict": 500, "temperature": 0},
            messages=[{"role": "user", "images": [shot], "content": _READ_TASK}]), _READ_TIMEOUT)
        return reply.message.content or ""
