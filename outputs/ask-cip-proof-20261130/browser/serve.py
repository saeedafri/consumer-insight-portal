"""Serve actual Ask React plus actual FastAPI Ask handler with offline provider/data fixtures."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import socket
import urllib.request

WORK = Path(__file__).resolve().parent
sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
os.environ["CIP_ASK_AGENT"] = "on"


def no_network(*args, **kwargs):
    raise AssertionError("Network forbidden in preview")


urllib.request.urlopen = no_network
original_connect = socket.socket.connect
original_connect_ex = socket.socket.connect_ex

def block_tcp(method):
    def guarded(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            return no_network()
        return method(sock, address)
    return guarded

socket.socket.connect = block_tcp(original_connect)
socket.socket.connect_ex = block_tcp(original_connect_ex)
from pydantic import BaseModel, ConfigDict, Field
from fastapi.testclient import TestClient
from typing import Literal

from api import ask_model, main, mcp
from shared.core import database
database.get_engine = main.get_engine = no_network
main.access.profile = lambda email: None

ask_model.LOGS = WORK
ask_model.SPEND = WORK / "spend.json"
ask_model.READINGS = WORK / "readings.json"
ask_model.ready = lambda *args, **kwargs: True
ask_model.charge = lambda *args, **kwargs: 0.0
main.ask_log.record = lambda *args, **kwargs: None
main.ask_portal.answer = lambda *args, **kwargs: None
who = {"email": "analyst@example.test", "features": ["ask", "explorer", "search"]}
main.app.dependency_overrides[main.user] = lambda: who


class FixtureIndex:
    docs = {"CSI-US/tracker/q4": {"surveys": [7], "codes": ["q4"], "family": "CSI-US"}}
    country = {7: "US"}


async def fixture_index(person):
    return FixtureIndex(), {7}


async def waves(person, family="", limit=20):
    return [{"wave_date": "2026-11-23"}]


async def question_results(person, survey_id, qcode, weighted=False):
    assert (survey_id, qcode) == (7, "q4")
    return {"survey_id": 7, "title": "Fixture tracker", "wave_date": "2026-11-23", "qcode": "q4", "question": "Where did you buy groceries?",
            "groups": [{"group": "", "base_n": 400, "bases": {"Total": 400}, "rows": [
                {"answer": "Retailer A", "Total": 60.0, "prior_week": 50.0, "prior_base":400, "last_year":40.0, "last_year_base":400, "significant_vs_prior": True}]}]}


async def search(person, query, limit=10):
    return {"results": [
        {"qcode":"q4", "question":"Where did you buy groceries?", "family":"CSI-US","study_type":"tracker","first_asked":"2026-11-23","latest_survey_id":7, "last_asked":"2026-11-23", "waves":1},
        {"qcode":"q5", "question":"Where did you buy nonfood products?", "family":"CSI-US","study_type":"tracker","first_asked":"2026-11-23","latest_survey_id":7, "last_asked":"2026-11-23", "waves":1}
    ]}


def fake_provider(path, body, *args, **kwargs):
    chat = body["messages"]
    choose = any("Which retailers?" == m.get("content") for m in chat if m["role"] == "user")
    if not any(m["role"] == "tool" for m in chat):
        tool = ("search_questions", {"query": "retailers"}) if choose else ("question_results", {"survey_id": 7, "qcode": "q4"})
        message = {"content": None, "tool_calls": [{"id": "read", "type":"function", "function": {"name":tool[0],"arguments":json.dumps(tool[1])}}]}
    elif choose:
        message = {"content": "Do you mean grocery retailers or nonfood retailers?"}
    else:
        message = {"content": "Retailer A led at [F2].\nIts previous-week share was [F3]."}
    return {"choices": [{"message": message}], "usage": {"prompt_tokens": 0, "completion_tokens": 0}}


ask_model.call = fake_provider
main.ask_index = fixture_index
mcp.list_waves = waves
mcp.CALLS.update(question_results=question_results, search_questions=search)
client = TestClient(main.app)


class Source(BaseModel):
    model_config = ConfigDict(extra="allow")
    key: str
    qcode: str
    family: str
    survey_id: int
    question: str
    id: str
    wave_date: str
    waves: int
    link: str


class Envelope(BaseModel):
    model_config = ConfigDict(extra="allow")
    mode: Literal["figures", "none", "choose"]
    answer: str
    no_source: bool
    chart: dict | None
    table: dict | None
    sources: list[Source]
    suggestions: list[dict] = Field(default_factory=list)


def normalise(found):
    if found.get("mode") == "figures":
        found["sources"] = [{**s, "id":f"S{i}","wave_date":"2026-11-23","waves":1,
                             "link":f"/w/{s['survey_id']}/questions/{s['qcode']}"} for i,s in enumerate(found["sources"],1)]
    return Envelope.model_validate(found).model_dump()


class Handler(BaseHTTPRequestHandler):
    def finish_request(self, code, content_type, value):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(value)))
        self.end_headers()
        self.wfile.write(value)

    def do_GET(self):
        if self.path == "/bundle.js":
            return self.finish_request(200,"text/javascript",(WORK/"bundle.js").read_bytes())
        if self.path.startswith("/api/"):
            value = {"questions":[]} if "history" in self.path else {"permissions":[],"features":["ask"]} if "/me" in self.path else {"suggestions":[]}
            return self.finish_request(200,"application/json",json.dumps(value).encode())
        return self.finish_request(200,"text/html",b'<!doctype html><meta charset="utf-8"><div id="root"></div><script src="/bundle.js"></script>')

    def do_POST(self):
        data = self.rfile.read(int(self.headers["Content-Length"]))
        response = client.post(self.path, content=data, headers={"Content-Type":"application/json"})
        if response.status_code == 200 and self.headers.get("X-Proof-Mode") == "normalized":
            return self.finish_request(200,"application/json",json.dumps(normalise(response.json())).encode())
        return self.finish_request(response.status_code,"application/json",response.content)


ThreadingHTTPServer(("127.0.0.1",int(sys.argv[2])),Handler).serve_forever()
