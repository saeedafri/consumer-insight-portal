"""Run the frozen replay with DB and IP sockets hard-blocked."""
import json
from pathlib import Path
import socket
import sys

from replay import run

repo, publication = map(lambda arg: Path(arg).resolve(), sys.argv[1:])
sys.path.insert(0, str(repo))
attempts = []


def forbid(*args, **kwargs):
    attempts.append("blocked")
    raise RuntimeError("Network and DB are off")


def guard(method):
    def wrapped(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            return forbid()
        return method(sock, address)
    return wrapped


socket.socket.connect = guard(socket.socket.connect)
socket.socket.connect_ex = guard(socket.socket.connect_ex)
from shared.core import access, database

database.get_engine = forbid
access.managed_features = lambda: {}
result = run(repo, publication)
result["blocked_db_or_socket_attempts"] = len(attempts)
work = Path(__file__).resolve().parent
(work / "results-guarded.json").write_text(json.dumps(result, indent=2) + "\n")
print(json.dumps({key: value for key, value in result.items() if key != "turns"}, indent=2))
