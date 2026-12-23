"""Подготовка библиотеки browser-use: заплатка и её лог.

Вызывается один раз, ПОСЛЕ всех импортов: browser-use настраивает свой лог, когда его импортируют. Настроить лог
раньше — значит помешать ему.
"""
import logging
import os
from typing import Any

from browser_use.dom.serializer.serializer import DOMTreeSerializer
from browser_use.dom.views import NodeType, SimplifiedNode


def set_up_browser_use() -> None:
    _show_single_char_text()
    os.environ["ANONYMIZED_TELEMETRY"] = "false"
    logging.basicConfig(level=logging.INFO)
    _drop_missing_console()


def _drop_missing_console() -> None:
    """У программы с окном консоли нет, а browser-use всё равно пишет в неё лог. Каждая такая запись — ошибка на
    десять строк, и все они попадали бы в лог теста."""
    named = logging.root.manager.loggerDict.values()
    for logger in [logging.root, *(logger for logger in named if isinstance(logger, logging.Logger))]:
        for handler in list(logger.handlers):
            if type(handler) is logging.StreamHandler and handler.stream is None:
                logger.removeHandler(handler)


def _is_single_visible_char(node: Any) -> bool:
    text = (node.node_value or "").strip()
    return len(text) == 1 and bool(node.snapshot_node) and bool(node.is_visible)


def _show_single_char_text() -> None:
    """browser-use выбрасывает из списка элементов текст длиной в 1 символ (len > 1, в двух местах: при построении
    дерева и при выводе). Из-за этого варианты «8», «9», «А», «Б» приходят модели без надписей, и она кликает
    наугад. Возвращаем такой текст, всё остальное — как в самой библиотеке."""
    if getattr(DOMTreeSerializer.serialize_tree, "_single_char_patch", False):
        return
    serialize_before = DOMTreeSerializer.serialize_tree
    simplify_before = DOMTreeSerializer._create_simplified_tree

    def simplify(self: DOMTreeSerializer, node: Any, depth: int = 0) -> SimplifiedNode | None:
        if node.node_type == NodeType.TEXT_NODE and _is_single_visible_char(node):
            return SimplifiedNode(original_node=node, children=[])
        return simplify_before(self, node, depth)

    def serialize(node: Any, include_attributes: list[str], depth: int = 0) -> str:
        source = getattr(node, "original_node", None)
        if (source is not None and source.node_type == NodeType.TEXT_NODE and _is_single_visible_char(source)
                and not getattr(node, "excluded_by_parent", False) and not getattr(node, "ignored_by_paint_order", False)):
            return depth * "\t" + source.node_value.strip()
        return serialize_before(node, include_attributes, depth)

    serialize._single_char_patch = True
    DOMTreeSerializer._create_simplified_tree = simplify
    DOMTreeSerializer.serialize_tree = staticmethod(serialize)
