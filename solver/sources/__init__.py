"""Источники: вкладки Chrome, конспекты, тексты произведений и поиск в интернете."""
from .ai_mode import AiMode
from .book_finder import BookFinder
from .chrome import Chrome, ChromeTab, wait_page
from .chrome_launcher import ChromeLauncher
from .image_search import ImageLabel, ImageSearch
from .library import ReferenceLibrary
from .notes_reader import Notes, NotesReader, NoteTrouble
from .pdf_reader import PdfReader, UnreadablePdf
from .search_results import EngineAnswer, Source, SourceKind
from .source_votes import Agreement, Verdict, VoteCounter
from .test_title import LiteraryWork, TestTitle
from .web_search import SearchFindings, WebSearch

__all__ = [
    "Agreement", "AiMode", "BookFinder", "Chrome", "ChromeLauncher", "ChromeTab", "EngineAnswer", "ImageLabel", "ImageSearch",
    "LiteraryWork", "Notes", "NotesReader", "NoteTrouble", "PdfReader", "ReferenceLibrary", "SearchFindings", "Source", "SourceKind",
    "TestTitle", "UnreadablePdf", "Verdict", "VoteCounter", "WebSearch", "wait_page",
]
