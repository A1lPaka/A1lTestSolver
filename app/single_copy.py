"""Программа открыта только в одном экземпляре: замок и разговор двух копий между собой."""
from collections.abc import Callable
from enum import Enum

from PySide6.QtCore import QDir, QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

NAME = "A1lTestSolver"
CONNECT_MS = 3000    # прежняя копия могла сама только что запуститься
REPLY_MS = 5000
REQUEST_MS = 500      # столько прежняя ждёт саму просьбу; окно в это время стоит, поэтому недолго


class Request(Enum):
    """О чём новая копия просит прежнюю."""
    LEAVE = "leave"              # закрыться, если тест не идёт
    STOP_TEST = "stop"           # закрыться, а тест остановить
    SHOW = "show"                # показать своё окно


class Reply(Enum):
    DONE = "done"
    BUSY = "busy"                # идёт тест, закрываться без спроса нельзя
    SILENCE = ""                 # прежней копии уже нет или она зависла


class SingleCopy(QObject):
    """Замок держит тот, кто открыт. Программа упала — Windows видит, что её нет, и замок свободен."""
    leave_asked = Signal()
    show_asked = Signal()

    def __init__(self, is_busy: Callable[[], bool] = lambda: False, name: str = NAME) -> None:
        super().__init__()
        self.is_busy = is_busy
        self._name = name
        self._lock = QLockFile(QDir.temp().filePath(f"{name}.lock"))
        self._lock.setStaleLockTime(0)    # сколько бы программа ни работала, её замок не стареет
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)

    def take(self, wait_ms: int = 0) -> bool:
        """Занимает место. False — оно так и не освободилось."""
        return self._lock.tryLock(wait_ms) and self._server.listen(self._name)

    def release(self) -> None:
        """Самое последнее дело перед выходом: сразу после него может открыться новая копия."""
        self._server.close()
        self._lock.unlock()

    # --- новая копия спрашивает ---

    def ask(self, request: Request) -> Reply:
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if not socket.waitForConnected(CONNECT_MS):
            return Reply.SILENCE
        socket.write(request.value.encode())
        if not socket.waitForReadyRead(REPLY_MS):
            return Reply.SILENCE
        return Reply(bytes(socket.readAll()).decode())

    # --- прежняя отвечает ---

    def _on_connection(self) -> None:
        """Отвечает сразу, не заводя сигналов: новая копия пишет просьбу в тот же миг, как подключилась.
        Удалять соединение самим нельзя: с deleteLater программа падала. Их единицы, Qt удалит их вместе с сервером."""
        socket = self._server.nextPendingConnection()
        if not socket.bytesAvailable() and not socket.waitForReadyRead(REQUEST_MS):
            return
        text = bytes(socket.readAll()).decode(errors="replace")
        if text not in Request:
            return
        request = Request(text)
        is_refused = request is Request.LEAVE and self.is_busy()
        socket.write((Reply.BUSY if is_refused else Reply.DONE).value.encode())
        socket.waitForBytesWritten(REQUEST_MS)
        if request is Request.SHOW:
            self.show_asked.emit()
        elif not is_refused:
            self.leave_asked.emit()
