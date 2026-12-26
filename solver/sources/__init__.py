"""Источники: вкладки Chrome, конспекты, тексты произведений и поиск в интернете."""
from .ai_mode import AiMode
from .book_finder import BookFinder
from .chrome import Chrome, ChromeTab, wait_page
from .chrome_launcher import ChromeLauncher
from .image_search import ImageLabel, ImageSearch
from .library import ReferenceLibrary
from .notes_reader import Notes, NotesReader
from .pdf_reader import PdfReader
from .test_title import LiteraryWork, TestTitle
from .web_search import SearchResult, WebSearch

__all__ = [
    "AiMode", "BookFinder", "Chrome", "ChromeLauncher", "ChromeTab", "ImageLabel", "ImageSearch", "LiteraryWork", "Notes", "NotesReader",
    "PdfReader", "ReferenceLibrary", "SearchResult", "TestTitle", "WebSearch", "wait_page",
]
